"""综合素质面试模块：P13 问题生成（行为型/情境型）→ P14 回答分析与动态追问（STAR+反思）。

- 复用 Session/Turns 与 P05～P10 评分成长链路（综合素质量表）；
- 行为题结合学生真实经历，情境题必须明确是假设场景（P13 原文）；
- 正式综合素质题库尚未补充：本模块先支持 AI 动态生成（设计文档允许），不编造正式题库；
- P14 不直接生成总分（评分交给 P05）；behavior_evidence 随本轮落库。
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


def _context(con, user_id):
    """P13 输入：profile/confirmed_facts/target/sources/asked。"""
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
    projects = con.execute(
        "SELECT * FROM projects WHERE user_id=? AND status='confirmed'", (user_id,)
    ).fetchall()
    confirmed_facts = [
        json.loads(p["confirmed_facts"]) if p["confirmed_facts"] else []
        for p in projects
    ]
    sources = [
        {
            "source_id": f"project:{p['public_id']}",
            "kind": "project_profile",
            "filename": p["name"],
            "locator": "项目档案",
            "text": json.dumps(json.loads(p["profile"]), ensure_ascii=False) if p["profile"] else p["name"],
        }
        for p in projects
    ]
    return target, profile_payload, confirmed_facts, sources


async def _ask_main(con, session, user, turns, asked, focus):
    target, profile_payload, confirmed_facts, sources = _context(con, user["id"])
    for row in banks.find_questions(con, user["id"], "综合素质", limit=6, asked=asked):
        sources.append({
            "source_id": f"bank:{row['public_id']}",
            "kind": "bank_question",
            "filename": row["bank_name"],
            "locator": row["point_key"],
            "text": row["question"] + "\n追问方向：" + (row["expected_knowledge"] or ""),
        })
    if focus:
        profile_payload = {**(profile_payload or {}), "practice_request": focus}
    outcome = await _call_prompt(
        "P13",
        {
            "profile": profile_payload,
            "confirmed_facts": confirmed_facts,
            "target": target,
            "sources": sources,
            "asked": asked,
            "mode": session["mode"],
            "difficulty": None,
        },
    )
    data = outcome.data
    question_id = sessions.next_question_id(con, session["id"])
    chain_id = sessions.next_chain_id(con, session["id"])
    known = {s["source_id"] for s in sources}
    form = sessions.TurnPut(
        chain_id=chain_id,
        parent_id=None,
        point_id=data.point_key,
        dimension=data.dimension,
        difficulty=data.difficulty,
        question=data.question,
        intent=data.intent,
        criteria=data.criteria,
        alternatives=data.alternatives,
        source_ids=[sid for sid in data.source_ids if sid in known],
        answer_status="pending",
        question_type=data.question_type,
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
            "question_type": row["question_type"],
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
    max_followups = app_config.followup_limit("综合素质", session["mode"])
    used = last["followup_depth"]
    skip = form.skip or last["answer_status"] == "skipped"
    # 压力模式：统一调度器触发随机压力事件（正常模式不触发）
    pressure_event = (
        pressure.roll_pressure_event(con, session, last["chain_id"])
        if session["mode"] == "压力"
        else None
    )
    target, profile_payload, confirmed_facts, sources = _context(con, user["id"])
    outcome = await _call_prompt(
        "P14",
        {
            "question": main["question"],
            "question_type": main["question_type"] or "behavioral",
            "dimension": main["dimension"],
            "criteria": json.loads(main["criteria"]) if main["criteria"] else [],
            "chain": _chain_payload(chain_turns),
            "sources": sources,
            "answer": last["answer"],
            "mode": session["mode"],
            "seconds_left": seconds,
            "hint_used": bool(last["hint_used"]),
            "skip": skip,
            "pressure_event": pressure_event,
        },
    )
    data = outcome.data
    # P14 判断（含 behavior_evidence）随本轮落库（供 P05 评分与 P06 诊断引用）
    con.defer(
        "UPDATE session_turns SET analysis=? WHERE id=?",
        (json.dumps(data.model_dump(mode="json"), ensure_ascii=False), last["id"]),
    )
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
            question_type=main["question_type"],
            challenge_reason=pressure_event,
            prompt_version=outcome.version,
        )
        row = sessions.put_turn(con, session, user, question_id, form_turn)
        return {
            "action": "followup",
            "question_id": row["question_id"],
            "chain_id": row["chain_id"],
            "question": row["question"],
            "module": session["module"],
            "mode": session["mode"],
            "challenge_reason": pressure_event,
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
            "question_type": row["question_type"],
            "module": session["module"],
            "mode": session["mode"],
            "prompt_version": version,
        }
    return {"action": "end", "reason": data.reason, "module": session["module"]}
