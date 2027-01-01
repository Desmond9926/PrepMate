"""成长中心只读视图与单进程 SQLite 报告队列。"""

import asyncio
import json
import logging
from contextlib import asynccontextmanager, suppress

from fastapi import APIRouter, Depends

import account_settings
import db
import growth
import interview_chat
import llm
import rubrics
import sessions
from fixed_questions import canonical_direction
from auth import get_current_user
from errors import Conflict, NotFound

router = APIRouter(prefix="/v1/growth", tags=["growth"])
log = logging.getLogger(__name__)
ENABLE_WORKER = True


def recover():
    # 单进程本地服务重启后仅恢复未完成任务，绝不批量补跑历史场次。
    with db.connect() as con:
        con.execute(
            "UPDATE sessions SET report_status='queued' WHERE report_status='running' AND report_json IS NULL"
        )


async def process_one():
    with db.connect() as con:
        row = con.execute("""
            SELECT s.id, s.public_id, s.user_id, u.role,
                   EXISTS (SELECT 1 FROM session_turns t WHERE t.session_id=s.id
                           AND t.answer_status='answered' AND trim(t.answer)<>'') AS answered
            FROM sessions s JOIN users u ON u.id=s.user_id
            WHERE s.status='completed' AND s.report_status='queued' AND s.report_json IS NULL
            ORDER BY s.completed_at, s.id LIMIT 1
        """).fetchone()
    if not row:
        return False

    # 队列在服务启动时创建，不会继承提交报告请求时的账号上下文。
    user = {"id": row["user_id"], "role": row["role"]}
    with account_settings.use_account(user):
        if not row["answered"] or not llm.configured():
            with db.connect() as con:
                con.execute(
                    "UPDATE sessions SET report_status=? WHERE id=? AND report_status='queued'",
                    ("unconfigured" if row["answered"] else "insufficient", row["id"]),
                )
            return True
        try:
            await growth.generate_report(row["public_id"], user)
        except Exception as exc:
            log.warning("面试报告未完成：%s", type(exc).__name__)
    return True


async def _run():
    while True:
        try:
            if await process_one():
                await asyncio.sleep(0.1)
                continue
        except Exception as exc:
            log.warning("报告队列暂时不可用：%s", type(exc).__name__)
        await asyncio.sleep(0.5)


@asynccontextmanager
async def worker():
    if not ENABLE_WORKER:
        yield
        return
    recover()
    task = asyncio.create_task(_run())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


SUMMARY = """SELECT s.id,s.public_id,s.module,s.question_bank,s.mode,s.completed_at,s.report_status,
    s.rubric_version,p.name AS project,s.report_json,
    count(t.id) AS total,count(t.parent_id) AS followups,
    sum(CASE WHEN t.answer_status='answered' AND trim(t.answer)<>'' THEN 1 ELSE 0 END) AS answered,
    max(CASE WHEN t.audio_evidence IS NOT NULL THEN 1 ELSE 0 END) AS audio
    FROM sessions s LEFT JOIN projects p ON p.id=s.project_id AND p.user_id=s.user_id
    LEFT JOIN session_turns t ON t.session_id=s.id WHERE s.status='completed' AND s.user_id=? """


def _summary(row):
    data = dict(row)
    report = json.loads(data.pop("report_json") or "{}")
    data.pop("id")
    data.pop("audio")
    data["module"] = sessions.direction(row)
    data.pop("question_bank")
    data["score"] = report.get("score")
    data["coverage"] = report.get("coverage")
    data["report_status"] = (
        "ready"
        if report
        else (
            "insufficient"
            if not data["answered"]
            else data["report_status"] or "pending"
        )
    )
    return data


def _owned(con, public_id, user):
    row = con.execute(
        SUMMARY + " AND s.public_id=? GROUP BY s.id", (user["id"], public_id)
    ).fetchone()
    if not row:
        raise NotFound("未找到已完成的面试")
    return row


@router.get("/overview")
def overview(user: dict = Depends(get_current_user)):
    with db.connect() as con:
        rows = con.execute(
            SUMMARY + " GROUP BY s.id ORDER BY s.completed_at DESC,s.id DESC",
            (user["id"],),
        )
        return {
            "sessions": [_summary(r) for r in rows],
            "configured": llm.configured(),
            "rubrics": {canonical_direction(k): v for k, v in rubrics.RUBRICS.items()
                        if canonical_direction(k) in sessions.MODULES},
        }


@router.post("/reports/{public_id}/generate")
def enqueue(public_id: str, user: dict = Depends(get_current_user)):
    with db.connect() as con:
        con.execute("BEGIN IMMEDIATE")
        row = _owned(con, public_id, user)
        state = _summary(row)["report_status"]
        if state in ("queued", "running", "ready"):
            return {"status": state}
        if not row["answered"]:
            raise Conflict("没有有效作答，无法生成报告")
        if not llm.configured():
            raise Conflict("请先配置文本模型")
        con.execute(
            "UPDATE sessions SET report_status='queued' WHERE id=?", (row["id"],)
        )
    return {"status": "queued"}


@router.get("/reports/{public_id}")
def detail(public_id: str, user: dict = Depends(get_current_user)):
    with db.connect() as con:
        row = _owned(con, public_id, user)
        report = json.loads(row["report_json"] or "{}")
        turns = []
        for t in con.execute(
            "SELECT question_id,chain_id,parent_id,question,answer,answer_status,analysis,audio_evidence FROM session_turns WHERE session_id=? ORDER BY id",
            (row["id"],),
        ):
            turn = dict(t)
            analysis = turn.pop("analysis")
            audio = json.loads(turn.pop("audio_evidence") or "{}")
            if audio.get("audio_record_id") and audio.get("duration_s") and "pauses" in audio:
                from speech_analysis import review
                english = row["module"] in ("英语", "english")
                turn["voice"] = dict(id=audio["audio_record_id"], duration=audio["duration_s"],
                                     english=english, tips=review(audio, t["answer"] or "", english))
                turn["practice_phrase"] = (json.loads(analysis or "{}").get("suggested_revision")
                                           if english else None)
            turn["feedback"] = (
                interview_chat.feedback(analysis)
                if analysis and t["answer_status"] == "answered"
                else ""
            )
            turns.append(turn)
        items = report.get("items", [])
        if not report and row["report_status"] == "needs_review":
            for score in con.execute(
                "SELECT chain_id,dimension,level,quotes,met,missing,reason,null_reason FROM scores WHERE session_id=?",
                (row["id"],),
            ):
                item = dict(score)
                for k in ("quotes", "met", "missing"):
                    item[k] = json.loads(item[k] or "[]")
                items.append(item)
    levels = {}
    for item in items:
        if item.get("level") is not None:
            levels.setdefault(item["dimension"], []).append(item["level"])
    valid = rubrics.effective_levels(
        row["module"],
        {k: sum(v) / len(v) for k, v in levels.items()},
        audio_evidence=True if row["audio"] else None,
    )
    return {
        **_summary(row),
        "turns": turns,
        "items": items,
        "dimensions": {k: round(v * 25, 1) for k, v in valid.items()},
        "weaknesses": report.get("weaknesses", []),
        "next_step": (report.get("history") or {}).get("next_step", ""),
    }
