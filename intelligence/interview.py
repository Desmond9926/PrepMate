import asyncio
from collections import OrderedDict
from hashlib import sha256
import json
import logging
import time
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

import app_config
import db
from fixed_questions import BANKS, next_item, research_item
import llm
import pressure
import prompts
import sessions
from auth import get_current_user
from errors import Conflict, ExternalServiceError, InvalidInput, NotFound
from projects import get_project

router = APIRouter(prefix="/v1", tags=["interview-research"])


def now():
    return datetime.now(UTC).isoformat()


async def _call_prompt(key, variables) -> prompts.Outcome:
    started = time.perf_counter()
    try:
        async with asyncio.timeout(45):
            return await prompts.call(key, variables)
    except TimeoutError:
        raise ExternalServiceError("模型生成超时，请重试。若反复超时，请在模型设置中测试连接") from None
    except prompts.PromptError as err:
        raise ExternalServiceError(str(err)) from None
    finally:
        elapsed = time.perf_counter() - started
        if elapsed >= 1:
            logging.getLogger(__name__).warning("面试模型 %s 耗时 %.2fs", key, elapsed)


# Keep a small, process-local cache for rehearsals of the same project.
_rehearsal_results = OrderedDict()
_REHEARSAL_LIMIT = 24
_REHEARSAL_TTL = 3600


def _replace_ids(value, mapping):
    if isinstance(value, str):
        return mapping.get(value, value)
    if isinstance(value, list):
        return [_replace_ids(item, mapping) for item in value]
    if isinstance(value, dict):
        return {key: _replace_ids(item, mapping) for key, item in value.items()}
    return value


async def _rehearsal_prompt(key, variables, user, identifiers):
    config = llm.settings()
    if config is None:
        return await _call_prompt(key, variables)
    spec = prompts.get(key)
    aliases = {identifier: f"rehearsal-id-{i}" for i, identifier in enumerate(dict.fromkeys(identifiers))}
    normalized = _replace_ids(variables, aliases)
    config_fingerprint = sha256(json.dumps(
        [config.endpoint, config.model, config.temperature, config.key], ensure_ascii=False,
    ).encode()).hexdigest()
    fingerprint = sha256(json.dumps(
        [str(app_config.db_path()), user["id"], key, spec.version, config_fingerprint, normalized],
        ensure_ascii=False, sort_keys=True,
    ).encode()).hexdigest()
    cached = _rehearsal_results.pop(fingerprint, None)
    if cached and time.monotonic() - cached[0] < _REHEARSAL_TTL:
        _rehearsal_results[fingerprint] = cached
        restored = _replace_ids(cached[1], {alias: real for real, alias in aliases.items()})
        logging.getLogger(__name__).info("科研面试 %s 复用已校验结果", key)
        return prompts.Outcome(data=spec.output_model.model_validate(restored), version=cached[2])
    outcome = await _call_prompt(key, variables)
    if not outcome.retried:
        payload = _replace_ids(outcome.data.model_dump(mode="json"), aliases)
        _rehearsal_results[fingerprint] = (time.monotonic(), payload, outcome.version)
        while len(_rehearsal_results) > _REHEARSAL_LIMIT:
            _rehearsal_results.popitem(last=False)
    return outcome


def _project_sources(con, project_id) -> list[dict]:
    """项目材料的最新版本片段，供 P01/P02/P04 作为依据（source_id 可溯源）。"""
    rows = con.execute(
        "SELECT m.* FROM project_materials m "
        "JOIN (SELECT document_id, max(version) AS mv FROM project_materials "
        "      WHERE project_id=? GROUP BY document_id) latest "
        "ON latest.document_id=m.document_id AND latest.mv=m.version",
        (project_id,),
    ).fetchall()
    sources = []
    for row in rows:
        for i, block in enumerate(json.loads(row["blocks"])):
            sources.append(
                {
                    "source_id": f"{row['id']}:{i}",
                    "document_id": row["document_id"],
                    "version": row["version"],
                    "kind": row["kind"],
                    "filename": row["filename"],
                    "locator": block["locator"],
                    "text": block["text"],
                    "url": row["url"],
                }
            )
    return sources


def _valid_source_ids(sources, requested) -> list[str]:
    known = {s["source_id"] for s in sources}
    return [sid for sid in (requested or []) if sid in known]


def chain_payload(turns, reference=""):
    chain = [
        {
            "question_id": t["question_id"],
            "question": t["question"],
            "answer": t["answer"],
            "answer_status": t["answer_status"],
            "hint_used": bool(t["hint_used"]),
        }
        for t in turns
    ]
    if reference and chain:
        chain[0]["reference_material"] = reference
    return chain


def _next_main(con, session, user, turns):
    direction = sessions.direction(session)
    used = {t["point_id"] for t in turns if t["parent_id"] is None}
    item = next_item(direction, used)
    if item is None:
        return {"action": "end", "reason": "本场面试已完成", "module": direction}
    source_ids = []
    if session["module"] == "科研项目":
        project = con.execute(
            "SELECT status FROM projects WHERE id=? AND user_id=?",
            (session["project_id"], user["id"]),
        ).fetchone()
        if not project or project["status"] != "confirmed":
            raise Conflict("请先核对项目档案并确认项目")
        source_ids, excerpt = sessions.research_sources(con, session["project_id"], user["id"])
        item = research_item(item, excerpt)
    question_id = sessions.next_question_id(con, session["id"])
    turn = sessions.TurnPut(
        chain_id=sessions.next_chain_id(con, session["id"]),
        point_id=item.point_id,
        dimension=item.dimension,
        difficulty=item.difficulty,
        question=item.question,
        intent=item.dimension,
        criteria=list(item.criteria),
        source_ids=source_ids,
        support_zh=item.support_zh,
        question_type=item.question_type,
        prompt_version="fixed-v1",
    )
    sessions.put_turn(con, session, user, question_id, turn)
    result = {
        "action": "switch" if turns else "first_question",
        "question_id": question_id,
        "chain_id": turn.chain_id,
        "question": turn.question,
        "difficulty": turn.difficulty,
        "module": direction,
        "mode": session["mode"],
        "prompt_version": turn.prompt_version,
    }
    if item.support_zh:
        result["support_zh"] = item.support_zh
    if item.question_type:
        result["question_type"] = item.question_type
    if direction == "专业知识":
        result["estimated_time"] = 90
    return result


class NextForm(BaseModel):
    skip: bool = False
    focus: str = Field("", max_length=18100)


@router.post("/projects/{public_id}/profile")
async def build_profile(public_id: str, user: dict = Depends(get_current_user)):
    """P01：建立项目档案（上传材料后调用，档案交学生核对）。"""
    with db.connect() as con:
        project = get_project(con, public_id, user)
        sources = _project_sources(con, project["id"])
        confirmed_facts = (
            json.loads(project["confirmed_facts"]) if project["confirmed_facts"] else []
        )
        old_profile = json.loads(project["profile"]) if project["profile"] else None
        if not sources:
            raise InvalidInput("请先上传项目材料，再建立项目档案")
        outcome = await _rehearsal_prompt(
            "P01",
            {
                "sources": sources,
                "confirmed_facts": confirmed_facts,
                "old_profile": old_profile,
            }, user, [s[field] for s in sources for field in ("source_id", "document_id")],
        )
        profile = outcome.data.model_dump(mode="json")
        con.execute(
            "UPDATE projects SET profile=?, updated_at=? WHERE id=?",
            (json.dumps(profile, ensure_ascii=False), now(), project["id"]),
        )
        confirm_questions = [
            q for p in profile.get("projects", []) for q in (p.get("confirm_questions") or [])
        ]
    return {
        "project_id": public_id,
        "profile": profile,
        "confirm_questions": confirm_questions,
        "prompt_version": outcome.version,
    }


@router.post("/projects/{public_id}/points")
async def build_points(public_id: str, user: dict = Depends(get_current_user)):
    """P02：挖掘追问点（需项目已确认；重新生成会替换本项目旧追问点——派生产物可再生成）。"""
    with db.connect() as con:
        project = get_project(con, public_id, user)
        if project["status"] != "confirmed":
            raise Conflict("请先核对项目档案并确认项目")
        profile = json.loads(project["profile"]) if project["profile"] else None
        if not profile:
            raise Conflict("请先建立项目档案")
        sources = _project_sources(con, project["id"])
        weaknesses = [
            dict(w)
            for w in con.execute(
                "SELECT * FROM weaknesses WHERE project_id=?", (project["id"],)
            ).fetchall()
        ]
        target_row = con.execute(
            "SELECT target FROM profiles WHERE user_id=?", (user["id"],)
        ).fetchone()
        target = json.loads(target_row["target"]) if target_row and target_row["target"] else None
        outcome = await _rehearsal_prompt(
            "P02",
            {
                "project": profile,
                "sources": sources,
                "weaknesses": weaknesses,
                "target": target,
                "limit": app_config.POINTS_LIMIT,
            }, user, [s[field] for s in sources for field in ("source_id", "document_id")],
        )
        con.execute("DELETE FROM points WHERE project_id=?", (project["id"],))
        created = []
        for point in outcome.data.points:
            public_id = "K" + uuid.uuid4().hex[:8]
            con.execute(
                "INSERT INTO points(public_id, user_id, project_id, dimension, type, claim, "
                "source_ids, reason, intent, priority, uncertainty, prompt_version, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    public_id,
                    user["id"],
                    project["id"],
                    point.dimension,
                    point.type,
                    point.claim,
                    json.dumps(point.source_ids, ensure_ascii=False),
                    point.reason,
                    point.intent,
                    point.priority,
                    point.uncertainty,
                    outcome.version,
                    now(),
                ),
            )
            created.append(
                {
                    "point_id": public_id,
                    "dimension": point.dimension,
                    "type": point.type,
                    "claim": point.claim,
                    "priority": point.priority,
                }
            )
    return {"points": created, "prompt_version": outcome.version}


async def _research_next(con, session, user, turns, form):
    """P04 基于已保存的回答和本题对应的项目材料生成追问。"""
    last = turns[-1]
    chain = [t for t in turns if t["chain_id"] == last["chain_id"]]
    main = chain[0]
    limit = app_config.followup_limit("科研项目", session["mode"])
    used = last["followup_depth"]
    if session["project_id"] is None:
        raise Conflict("本场面试关联的项目已不存在")
    linked = set(json.loads(main["source_ids"] or "[]"))
    sources = [
        source for source in _project_sources(con, session["project_id"])
        if source["source_id"] in linked
    ]
    event = (
        pressure.roll_pressure_event(con, session, last["chain_id"])
        if session["mode"] == "压力" else None
    )
    criteria = json.loads(main["criteria"] or "[]")
    outcome = await _call_prompt("P04", {
        "point": {"point_id": main["point_id"], "dimension": main["dimension"],
                  "criteria": criteria},
        "chain": chain_payload(chain),
        "sources": sources,
        "used": used,
        "max_followups": limit,
        "seconds_left": sessions.seconds_left(session),
        "mode": session["mode"],
        "skip": form.skip,
        "pressure_event": event,
    })
    data = outcome.data
    con.defer(
        "UPDATE session_turns SET analysis=? WHERE id=?",
        (data.model_dump_json(), last["id"]),
    )
    if data.action != "followup" or used >= limit:
        return {"action": "switch"}
    question = (data.next_question or "").strip()
    if not question or len(question) > 4000:
        raise ExternalServiceError("模型未返回有效的科研追问")
    question_id = sessions.next_question_id(con, session["id"])
    turn = sessions.TurnPut(
        chain_id=main["chain_id"], parent_id=last["question_id"],
        point_id=main["point_id"], dimension=main["dimension"],
        difficulty=main["difficulty"], question=question,
        intent=data.reason[:500], criteria=criteria,
        source_ids=_valid_source_ids(sources, data.evidence_ids),
        challenge_reason=event, prompt_version=outcome.version,
    )
    sessions.put_turn(con, session, user, question_id, turn)
    return {
        "action": "followup", "question_id": question_id,
        "chain_id": turn.chain_id, "question": question,
        "mode": session["mode"], "challenge_reason": event,
        "prompt_version": outcome.version,
    }


@router.post("/sessions/{public_id}/next")
async def next_step(
    public_id: str, form: NextForm, user: dict = Depends(get_current_user)
):
    """统一编排面试下一步：按场次模块分发（科研/专业知识/英语/专业素养）。学生端只返回问题。"""
    with db.interview_step() as con:
        session = sessions.get_session(con, public_id, user)
        if session["status"] == "completed":
            raise Conflict("面试场次已结束")
        turns = con.execute(
            "SELECT * FROM session_turns WHERE session_id=? ORDER BY id",
            (session["id"],),
        ).fetchall()
        if not turns:
            return _next_main(con, session, user, turns)
        if sessions.seconds_left(session) <= 0:
            return {"action": "end", "reason": "时间耗尽", "end_reason": "时间耗尽",
                    "module": sessions.direction(session)}
        if turns[-1]["answer_status"] == "pending":
            raise Conflict("请先提交上一题的回答")
        if form.skip or turns[-1]["answer_status"] == "skipped" or not llm.configured():
            return _next_main(con, session, user, turns)

        import interview_comprehensive
        import interview_english
        import interview_knowledge

        if session["module"] == "科研项目":
            analyze = _research_next
        else:
            analyze = {
                "专业知识": interview_knowledge.next_step,
                "英语面试": interview_english.next_step,
                "综合素质": interview_comprehensive.next_step,
            }[session["module"]]
        step = await analyze(con, session, user, turns, form)
        if step["action"] == "followup":
            step["module"] = sessions.direction(session)
            return step
        result = _next_main(con, session, user, turns)
        if "feedback" in step:
            result["feedback"] = step["feedback"]
        return result
