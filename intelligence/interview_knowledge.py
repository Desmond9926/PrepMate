"""专业知识面试模块：P15 出题 → P16 回答分析 → P19 历史回答关联 → P17/P18 追问策略。

- 复用 Session/Turns 服务与 P05～P10 评分成长链路（评分按专业知识量表）；
- 题库检索与资料辅助出题：bank_questions（模块=专业知识）经服务函数检索，作为 P15 依据；
  题库未导入时 sources 为空，P15 按知识点范围生成通用题（AI 生成，不编造正式题库）；
- 正常/压力模式：P17/P18 策略；随机压力事件（打断/沉默）由后端按低概率调度并传入 P18；
- 后端强制追问上限与跳过约束；学生端只返回问题与题面信息。
"""

import asyncio
import json

import app_config
import banks
import pressure
import prompts
import sessions
from errors import Conflict, ExternalServiceError, InvalidInput
from interview import _call_prompt

# 统一压力事件调度服务（四模块共用；别名保留，兼容既有调用与测试替换）
_roll_pressure_event = pressure.roll_pressure_event

# 单场专业知识面试主问题数量安全上限（防止异常模型无限切换）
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


def _profile_target(con, user_id):
    row = con.execute("SELECT * FROM profiles WHERE user_id=?", (user_id,)).fetchone()
    if not row:
        return None
    resume_profile = None
    if row["resume_profile"]:
        try:
            resume_profile = json.loads(row["resume_profile"])
        except json.JSONDecodeError:
            resume_profile = None
    return {
        "target": json.loads(row["target"]) if row["target"] else None,
        "interview_date": row["interview_date"],
        "daily_budget": row["daily_budget"],
        "resume": resume_profile,  # P20 个人画像供出题个性化
    }


def _knowledge_sources(con, user_id, query):
    """知识库检索结果作为 P15 依据（进程内检索，结果可溯源）。"""
    import knowledge

    results = knowledge.search_service(
        con, user_id, query or "", limit=app_config.KNOWLEDGE_SEARCH_LIMIT
    )
    return [
        {
            "source_id": r["source_id"],
            "kind": "knowledge_chunk",
            "filename": r["filename"],
            "locator": r["locator"],
            "text": r["text"],
        }
        for r in results
    ]


def _bank_sources(con, user_id, max_difficulty=None):
    rows = banks.find_questions(
        con, user_id, "专业知识", limit=6, max_difficulty=max_difficulty
    )
    return [
        {
            "source_id": f"bank:{r['public_id']}",
            "kind": "bank_question",
            "filename": f"题库·{r['bank_name']}",
            "locator": r["category"] or "题库",
            "text": r["question"],
            "difficulty": r["difficulty"],
            "intent": r["intent"],
        }
        for r in rows
    ]


async def _ask_main(con, session, user, turns, profile, sources, asked):
    # 知识库联合检索：优先以已问问题/画像方向为检索词（多源联合检索，结果可溯源）
    query = asked[-1] if asked else (profile or {}).get("practice_request", "")
    if not query and profile and profile.get("resume") and profile["resume"].get("profile"):
        query = str(profile["resume"]["profile"].get("direction") or "")
    knowledge_sources = _knowledge_sources(con, user["id"], query)
    sources = list(sources) + knowledge_sources
    outcome = await _call_prompt(
        "P15",
        {
            "profile": profile,
            "knowledge_scope": app_config.KNOWLEDGE_SCOPE,
            "difficulty": None,
            "sources": sources,
            "asked": asked,
            "history": [
                {"question_id": t["question_id"], "question": t["question"]}
                for t in turns
                if t["parent_id"] is None
            ],
        },
    )
    data = outcome.data
    question_id = sessions.next_question_id(con, session["id"])
    chain_id = sessions.next_chain_id(con, session["id"])
    known = {s["source_id"] for s in sources}
    form = sessions.TurnPut(
        chain_id=chain_id,
        parent_id=None,
        point_id=data.point_id,
        dimension=data.dimension,
        difficulty=data.difficulty,
        question=data.question,
        intent=data.intent,
        criteria=[],
        alternatives=None,
        source_ids=[sid for sid in data.source_ids if sid in known],
        answer_status="pending",
        prompt_version=outcome.version,
    )
    row = sessions.put_turn(con, session, user, question_id, form)
    return row, outcome.version, data.estimated_time


async def next_step(con, session, user, turns, form) -> dict:
    profile = _profile_target(con, user["id"])
    if form.focus:
        profile = {**(profile or {}), "practice_request": form.focus}
    sources = _bank_sources(con, user["id"])

    if not turns:
        asked: list[str] = []
        row, version, estimated_time = await _ask_main(
            con, session, user, [], profile, sources, asked
        )
        return {
            "action": "first_question",
            "question_id": row["question_id"],
            "chain_id": row["chain_id"],
            "question": row["question"],
            "difficulty": row["difficulty"],
            "estimated_time": estimated_time,
            "module": session["module"],
            "mode": session["mode"],
            "prompt_version": version,
        }

    last = turns[-1]
    seconds = sessions.seconds_left(session)
    if seconds <= 0:
        # 任务书/原始 Prompt：达到时间预算直接结束
        return {"action": "end", "reason": "时间耗尽", "end_reason": "时间耗尽", "module": session["module"]}
    if last["answer_status"] == "pending":
        raise Conflict("请先提交上一题的回答")
    chain_turns = [t for t in turns if t["chain_id"] == last["chain_id"]]
    main = next(t for t in chain_turns if t["parent_id"] is None)
    max_followups = app_config.followup_limit("专业知识", session["mode"])
    used = last["followup_depth"]
    skip = form.skip or last["answer_status"] == "skipped"

    # P16 与 P19 只依赖已保存的回答，策略请求需等待两者。
    history = [
        {"question_id": t["question_id"], "question": t["question"], "answer": t["answer"]}
        for t in turns
        if t["id"] != last["id"]
    ]
    chain = _chain_payload(chain_turns)
    tasks = [
        asyncio.create_task(_call_prompt("P16", {
            "question": main["question"],
            "criteria": json.loads(main["criteria"]) if main["criteria"] else [],
            "chain": chain,
            "answer": last["answer"],
            "hint_used": bool(last["hint_used"]),
        })),
        asyncio.create_task(_call_prompt("P19", {"current_chain": chain, "history": history})),
    ]
    try:
        p16, p19 = await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    # P16/P19 判断随本轮落库（供 P05 评分与 P06 诊断引用）
    con.defer(
        "UPDATE session_turns SET analysis=? WHERE id=?",
        (
            json.dumps(
                {
                    "quality": p16.data.quality,
                    "covered": p16.data.covered,
                    "errors": p16.data.errors,
                    "weak_points": p16.data.weak_points,
                    "followup_direction": p16.data.followup_direction,
                    "history_findings": p19.data.model_dump(mode="json")["findings"],
                },
                ensure_ascii=False,
            ),
            last["id"],
        ),
    )
    # P17/P18 追问策略（压力事件由后端调度并传入）
    pressure_event = (
        _roll_pressure_event(con, session, last["chain_id"])
        if session["mode"] == "压力"
        else None
    )
    key = "P18" if session["mode"] == "压力" else "P17"
    strategy = await _call_prompt(
        key,
        {
            "analysis": p16.data.model_dump(mode="json"),
            "question": main["question"],
            "chain": _chain_payload(chain_turns),
            "used": used,
            "max_followups": max_followups,
            "seconds_left": seconds,
            "skip": skip,
            "history_association": p19.data.model_dump(mode="json"),
            "pressure_event": pressure_event,
        },
    )
    data = strategy.data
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
            prompt_version=strategy.version,
        )
        row = sessions.put_turn(con, session, user, question_id, form_turn)
        return {
            "action": "followup",
            "question_id": row["question_id"],
            "chain_id": row["chain_id"],
            "question": row["question"],
            "module": session["module"],
            "mode": session["mode"],
            "challenge_reason": pressure_event or getattr(data, "challenge_reason", None),
            "prompt_version": strategy.version,
        }
    if data.action == "switch":
        asked = [t["question"] for t in turns if t["parent_id"] is None]
        row, version, estimated_time = await _ask_main(
            con, session, user, turns, profile, sources, asked
        )
        return {
            "action": "switch",
            "question_id": row["question_id"],
            "chain_id": row["chain_id"],
            "question": row["question"],
            "difficulty": row["difficulty"],
            "estimated_time": estimated_time,
            "module": session["module"],
            "mode": session["mode"],
            "prompt_version": version,
        }
    return {
        "action": "end",
        "reason": data.reason,
        "end_reason": data.end_reason or data.reason,
        "module": session["module"],
    }
