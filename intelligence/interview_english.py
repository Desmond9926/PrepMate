"""英语面试：P12 分析与追问；无音频证据时不评价发音和流利度。主问题由 interview 统一调度。"""

import json

import app_config
import pressure
import sessions
from errors import ExternalServiceError
from interview import _call_prompt, chain_payload


async def next_step(con, session, user, turns, form) -> dict:
    last = turns[-1]
    seconds = sessions.seconds_left(session)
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
            "chain": chain_payload(chain_turns, form.focus),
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
    return {"action": "switch", "feedback": feedback}
