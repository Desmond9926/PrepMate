"""英语面试模块：P11 问题生成 → P12 回答分析与动态追问。

- 复用 Session/Turns 与 P05～P10 评分成长链路（英语量表，纯文本不评流利度/发音）；
- P12 的 language_feedback 是扩展字段，不替代 P05 统一评分；无音频证据时不推断发音/流利度；
- 反馈要求（P12 原文）：返回已表达正确、尚未覆盖、语言问题与改进表达；
- 英语题库经既有 /v1/banks 导入机制预留（70 道待导入），本模块以 bank_questions 检索结果作为 P11 依据，
  不编造正式题库；题库为空时 P11 按通用专业问题出题（原文允许）。
"""

import json

import app_config
import banks
import pressure
import prompts
import sessions
from errors import Conflict, ExternalServiceError
from interview import _call_prompt

MAIN_QUESTION_CAP = 20


def _chain_payload(turns):
    return [
        {
            "question_id": t["question_id"],
            "question": t["question"],
            "answer": t["answer"],
            "answer_status": t["answer_status"],
            "hint_used": bool(t["hint_used"]),
        }
        for t in turns
    ]


def _context(con, user_id, asked=()):
    """P11 输入：target/profile/projects/sources/asked。"""
    profile = con.execute("SELECT * FROM profiles WHERE user_id=?", (user_id,)).fetchone()
    target = json.loads(profile["target"]) if profile and profile["target"] else None
    resume_profile = None
    if profile and profile["resume_profile"]:
        try:
            resume_profile = json.loads(profile["resume_profile"])
        except json.JSONDecodeError:
            resume_profile = None
    profile_payload = None
    if profile:
        profile_payload = {
            "target": target,
            "interview_date": profile["interview_date"],
            "daily_budget": profile["daily_budget"],
            "resume": resume_profile,  # P20 个人画像供出题个性化
        }
    projects = [
        {
            "public_id": p["public_id"],
            "name": p["name"],
            "profile": json.loads(p["profile"]) if p["profile"] else None,
        }
        for p in con.execute(
            "SELECT * FROM projects WHERE user_id=? AND status='confirmed'", (user_id,)
        ).fetchall()
    ]
    bank_rows = banks.find_questions(con, user_id, "英语面试", limit=6, asked=asked)
    sources = [
        {
            "source_id": f"bank:{r['public_id']}",
            "kind": "bank_question",
            "filename": f"题库·{r['bank_name']}",
            "locator": r["category"] or "题库",
            "text": r["question"],
            "difficulty": r["difficulty"],
        }
        for r in bank_rows
    ]
    return target, profile_payload, projects, sources


async def _ask_main(con, session, user, turns, asked, focus):
    target, profile_payload, projects, sources = _context(con, user["id"], asked)
    if focus:
        profile_payload = {**(profile_payload or {}), "practice_request": focus}
    outcome = await _call_prompt(
        "P11",
        {
            "target": target,
            "profile": profile_payload,
            "projects": projects,
            "sources": sources,
            "asked": asked,
            "mode": session["mode"],
            "difficulty": None,
            "seconds_left": None,
        },
    )
    data = outcome.data
    question_id = sessions.next_question_id(con, session["id"])
    chain_id = sessions.next_chain_id(con, session["id"])
    known = {s["source_id"] for s in sources}
    form = sessions.TurnPut(
        chain_id=chain_id,
        parent_id=None,
        point_id=data.point_key,  # point_key 作为稳定考点 ID（后端映射）
        dimension=data.dimension,
        difficulty=data.difficulty,
        question=data.question,
        intent=data.intent,
        criteria=data.criteria,
        alternatives=data.alternatives,
        source_ids=[sid for sid in data.source_ids if sid in known],
        answer_status="pending",
        support_zh=data.support_zh,
        prompt_version=outcome.version,
    )
    row = sessions.put_turn(con, session, user, question_id, form)
    return row, outcome.version


async def next_step(con, session, user, turns, form) -> dict:
    if not turns:
        row, version = await _ask_main(con, session, user, [], [], form.focus)
        return {
            "action": "first_question",
            "question_id": row["question_id"],
            "chain_id": row["chain_id"],
            "question": row["question"],
            "support_zh": row["support_zh"],
            "difficulty": row["difficulty"],
            "module": session["module"],
            "mode": session["mode"],
            "prompt_version": version,
        }

    last = turns[-1]
    seconds = sessions.seconds_left(session)
    if seconds <= 0:
        # 时间预算耗尽：直接结束
        return {"action": "end", "reason": "时间耗尽", "end_reason": "时间耗尽", "module": session["module"]}
    if last["answer_status"] == "pending":
        raise Conflict("请先提交上一题的回答")
    chain_turns = [t for t in turns if t["chain_id"] == last["chain_id"]]
    main = next(t for t in chain_turns if t["parent_id"] is None)
    max_followups = app_config.followup_limit("英语面试", session["mode"])
    used = last["followup_depth"]
    skip = form.skip or last["answer_status"] == "skipped"
    # 压力模式：统一调度器触发随机压力事件（正常模式不触发）
    pressure_event = (
        pressure.roll_pressure_event(con, session, last["chain_id"])
        if session["mode"] == "压力"
        else None
    )
    live_evidence = json.loads(last["audio_evidence"] or "{}")
    if live_evidence.get("audio_record_id"):
        live_evidence = {"audio_record_id": live_evidence["audio_record_id"]}  # 语音节奏只供结束后的复盘
    outcome = await _call_prompt(
        "P12",
        {
            "question": main["question"],
            "criteria": json.loads(main["criteria"]) if main["criteria"] else [],
            "chain": _chain_payload(chain_turns),
            "transcript_original": last["transcript_original"],
            "answer": last["answer"],
            "audio_evidence": live_evidence or None,
            "hint_used": bool(last["hint_used"]),
            "seconds_left": seconds,
            "mode": session["mode"],
            "skip": skip,
            "pressure_event": pressure_event,
        },
    )
    data = outcome.data
    evidence = live_evidence
    if not evidence.get("pronunciation"):
        data.language_feedback.pronunciation = None
    if not (evidence.get("fluency_available") or evidence.get("fluency_score") is not None):
        data.language_feedback.fluency = None
    # P12 判断随本轮落库（供 P05 评分与 P06 诊断引用）
    con.defer(
        "UPDATE session_turns SET analysis=? WHERE id=?",
        (json.dumps(data.model_dump(mode="json"), ensure_ascii=False), last["id"]),
    )
    feedback = {
        "covered": data.covered,
        "missing": data.missing,
        "errors": data.errors,
        "language_feedback": data.language_feedback.model_dump(mode="json"),
        "suggested_revision": data.suggested_revision,
    }
    # 后端强制：跳过或达到追问上限时禁止继续追问同一考点
    if data.action == "followup" and (skip or used >= max_followups):
        main_count = sum(1 for t in turns if t["parent_id"] is None)
        data.action = "switch" if main_count < MAIN_QUESTION_CAP else "end"
    if data.action == "followup":
        if not data.next_question:
            raise ExternalServiceError("模型未返回追问内容，转人工核对")
        question_id = sessions.next_question_id(con, session["id"])
        form_turn = sessions.TurnPut(
            chain_id=last["chain_id"],
            parent_id=last["question_id"],
            point_id=main["point_id"],
            dimension=main["dimension"],
            difficulty=main["difficulty"],
            question=data.next_question,
            intent=data.reason,
            criteria=json.loads(main["criteria"]) if main["criteria"] else [],
            alternatives=None,
            source_ids=[],
            answer_status="pending",
            support_zh=None,
            challenge_reason=pressure_event,
            prompt_version=outcome.version,
        )
        row = sessions.put_turn(con, session, user, question_id, form_turn)
        return {
            "action": "followup",
            "question_id": row["question_id"],
            "chain_id": row["chain_id"],
            "question": row["question"],
            "feedback": feedback,
            "challenge_reason": pressure_event,
            "module": session["module"],
            "mode": session["mode"],
            "prompt_version": outcome.version,
        }
    if data.action == "switch":
        asked = [t["question"] for t in turns]
        row, version = await _ask_main(con, session, user, turns, asked, form.focus)
        return {
            "action": "switch",
            "question_id": row["question_id"],
            "chain_id": row["chain_id"],
            "question": row["question"],
            "support_zh": row["support_zh"],
            "feedback": feedback,
            "module": session["module"],
            "mode": session["mode"],
            "prompt_version": version,
        }
    return {
        "action": "end",
        "reason": data.reason,
        "feedback": feedback,
        "module": session["module"],
    }
