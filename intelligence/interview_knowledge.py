"""专业知识：P16 分析、P19 历史关联、P17/P18 动态追问。主问题由 interview 统一调度。"""

import asyncio
import json

import app_config
import pressure
import sessions
from errors import ExternalServiceError
from interview import _call_prompt, chain_payload

# 统一压力事件调度服务（四模块共用；别名保留，兼容既有调用与测试替换）
_roll_pressure_event = pressure.roll_pressure_event


async def next_step(con, session, user, turns, form) -> dict:
    last = turns[-1]
    seconds = sessions.seconds_left(session)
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
    chain = chain_payload(chain_turns, form.focus)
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
            "chain": chain,
            "used": used,
            "max_followups": max_followups,
            "seconds_left": seconds,
            "skip": skip,
            "history_association": p19.data.model_dump(mode="json"),
            "pressure_event": pressure_event,
        },
    )
    data = strategy.data
    if data.action == "followup" and not skip and used < max_followups:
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
    return {"action": "switch"}
