"""科研项目面试核心闭环：P01 档案 → P02 追问点 → P03 首问 → P04 动态追问。

编排规则（严格按设计文档）：
- P01 在项目材料上传后调用，档案先交学生核对（项目确认后才可进入 P02）；
- P02 输出追问点，模型临时 ID 由后端替换为持久 public_id；
- P03 选择未考查的高优先级考点生成主问；模型返回的 point_id 不可信时回落到后端选定考点；
- P04 依据完整追问链决定 followup / switch / end；后端强制追问上限与跳过约束
  （达到上限或学生跳过时禁止继续追问同一考点，自动切换或结束）；
- 状态更新、ID 分配、落库全部由后端完成（模型不直接写库）；
- 学生端只返回问题本身，不返回 intent/criteria（设计文档：前端仅显示下一问）。
"""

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
import llm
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
        async with asyncio.timeout(25 if key == "P11" else 45):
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
    """项目材料的最新版本片段，供 P01/P02/P03/P04 作为依据（source_id 可溯源）。"""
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


def _point_payload(point_row) -> dict:
    return {
        "point_id": point_row["public_id"],
        "dimension": point_row["dimension"],
        "type": point_row["type"],
        "claim": point_row["claim"],
        "source_ids": json.loads(point_row["source_ids"]) if point_row["source_ids"] else [],
        "reason": point_row["reason"],
        "intent": point_row["intent"],
        "priority": point_row["priority"],
        "uncertainty": point_row["uncertainty"],
    }


def _valid_source_ids(sources, requested) -> list[str]:
    known = {s["source_id"] for s in sources}
    return [sid for sid in (requested or []) if sid in known]


async def _first_question(con, session, project, user, sources, turns):
    """P03：生成主问（首问或切换考点后的新主问）。"""
    profile = json.loads(project["profile"]) if project["profile"] else None
    if not profile:
        raise Conflict("请先建立项目档案")
    points = con.execute(
        "SELECT * FROM points WHERE project_id=? ORDER BY priority IS NULL, priority DESC, id",
        (project["id"],),
    ).fetchall()
    used_point_ids = {t["point_id"] for t in turns if t["parent_id"] is None}
    unused = [p for p in points if p["public_id"] not in used_point_ids]
    if not unused:
        raise Conflict("请先分析项目追问点（或所有考点均已考查）")
    asked = [t["question"] for t in turns if t["parent_id"] is None]
    variables = {
        "project": profile,
        "points": [_point_payload(p) for p in unused],
        "references": [],
        "mentor_sources": [],
        "asked": asked,
        "mode": session["mode"],
    }
    if turns:
        outcome = await _call_prompt("P03", variables)
    else:
        ids = [source["source_id"] for source in sources] + [p["public_id"] for p in unused]
        outcome = await _rehearsal_prompt("P03", variables, user, ids)
    data = outcome.data
    known_ids = {p["public_id"] for p in points}
    chosen_point_id = data.point_id if data.point_id in known_ids - used_point_ids else unused[0]["public_id"]
    question_id = sessions.next_question_id(con, session["id"])
    chain_id = sessions.next_chain_id(con, session["id"])
    form = sessions.TurnPut(
        chain_id=chain_id,
        parent_id=None,
        point_id=chosen_point_id,
        dimension=data.dimension,
        difficulty=data.difficulty,
        question=data.question,
        intent=data.intent,
        criteria=data.criteria,
        alternatives=data.alternatives,
        source_ids=_valid_source_ids(sources, data.source_ids),
        answer_status="pending",
        prompt_version=outcome.version,
    )
    row = sessions.put_turn(con, session, user, question_id, form)
    return row, outcome.version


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


@router.post("/sessions/{public_id}/next")
async def next_step(
    public_id: str, form: NextForm, user: dict = Depends(get_current_user)
):
    """统一编排面试下一步：按场次模块分发（科研/专业知识/英语/综合素质）。学生端只返回问题。"""
    with db.interview_step() as con:
        session = sessions.get_session(con, public_id, user)
        if session["status"] == "completed":
            raise Conflict("面试场次已结束")
        turns = con.execute(
            "SELECT * FROM session_turns WHERE session_id=? ORDER BY id",
            (session["id"],),
        ).fetchall()
        if session["module"] == "科研项目":
            return await _research_next(con, session, user, turns, form)
        if session["module"] == "专业知识":
            import interview_knowledge

            return await interview_knowledge.next_step(con, session, user, turns, form)
        if session["module"] == "英语面试":
            import interview_english

            return await interview_english.next_step(con, session, user, turns, form)
        if session["module"] == "综合素质":
            import interview_comprehensive

            return await interview_comprehensive.next_step(con, session, user, turns, form)
        raise Conflict("未知面试模块")


async def _research_next(con, session, user, turns, form: NextForm):
    if session["project_id"] is None:
        raise Conflict("该场次没有关联项目")
    project = con.execute(
        "SELECT * FROM projects WHERE id=?", (session["project_id"],)
    ).fetchone()
    if not project:
        raise NotFound("关联项目不存在")
    sources = _project_sources(con, session["project_id"])

    if not turns:
        if project["status"] != "confirmed":
            raise Conflict("请先核对项目档案并确认项目")
        row, version = await _first_question(con, session, project, user, sources, [])
        return {
            "action": "first_question",
            "question_id": row["question_id"],
            "chain_id": row["chain_id"],
            "question": row["question"],
            "module": session["module"],
            "mode": session["mode"],
            "prompt_version": version,
        }

    last = turns[-1]
    seconds = sessions.seconds_left(session)
    if seconds <= 0:
        # 任务书/原始 Prompt：时间耗尽直接结束
        return {"action": "end", "reason": "时间耗尽", "end_reason": "时间耗尽", "module": session["module"]}
    if last["answer_status"] == "pending":
        raise Conflict("请先提交上一题的回答")
    chain_turns = [t for t in turns if t["chain_id"] == last["chain_id"]]
    main = next(t for t in chain_turns if t["parent_id"] is None)
    max_followups = app_config.followup_limit("科研项目", session["mode"])
    used = last["followup_depth"]
    skip = form.skip or last["answer_status"] == "skipped"
    # 压力模式：统一调度器触发随机压力事件（正常模式不触发）
    import pressure

    pressure_event = (
        pressure.roll_pressure_event(con, session, last["chain_id"])
        if session["mode"] == "压力"
        else None
    )
    # Prefer passages linked to this question, with a fallback for legacy rows.
    source_ids = set(json.loads(main["source_ids"] or "[]"))
    linked = [source for source in sources if source["source_id"] in source_ids]
    # Other passages can establish whether a statement is grounded, so include
    # them whenever the linked set cannot be resolved in the current version.
    scoped_sources = linked if linked and len(linked) == len(source_ids) else sources
    outcome = await _call_prompt(
        "P04",
        {
            "point": {
                "point_id": main["point_id"],
                "dimension": main["dimension"],
                "criteria": json.loads(main["criteria"]) if main["criteria"] else [],
            },
            "chain": [
                {
                    "question_id": t["question_id"],
                    "question": t["question"],
                    "answer": t["answer"],
                    "answer_status": t["answer_status"],
                    "hint_used": bool(t["hint_used"]),
                }
                for t in chain_turns
            ],
            "sources": scoped_sources,
            "used": used,
            "max_followups": max_followups,
            "seconds_left": seconds,
            "mode": session["mode"],
            "skip": skip,
            "pressure_event": pressure_event,
        },
    )
    data = outcome.data
    # P04 的暂时判断随本轮问答落库（供 P05 评分与 P06 诊断流程引用，不直接更新长期能力）
    con.defer(
        "UPDATE session_turns SET analysis=? WHERE id=?",
        (json.dumps(data.model_dump(mode="json"), ensure_ascii=False), last["id"]),
    )
    # 后端强制：跳过或达到追问上限时禁止继续追问同一考点（设计文档硬约束）
    if data.action == "switch" or (data.action == "followup" and (skip or used >= max_followups)):
        has_unused = con.execute(
            "SELECT 1 FROM points p WHERE p.project_id=? AND p.public_id NOT IN "
            "(SELECT point_id FROM session_turns WHERE session_id=? AND parent_id IS NULL)",
            (project["id"], session["id"]),
        ).fetchone()
        data.action = "switch" if has_unused else "end"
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
            source_ids=_valid_source_ids(sources, data.evidence_ids),
            answer_status="pending",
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
        row, version = await _first_question(con, session, project, user, sources, turns)
        return {
            "action": "switch",
            "question_id": row["question_id"],
            "chain_id": row["chain_id"],
            "question": row["question"],
            "module": session["module"],
            "mode": session["mode"],
            "prompt_version": version,
        }
    return {"action": "end", "reason": data.reason, "module": session["module"]}
