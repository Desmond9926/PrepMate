"""个人能力成长中心：P05 评分 → P06 诊断 → P07 历史 → P08 训练任务 → P09 独立复测 → P10 闭环调度。

规则（严格按设计文档）：
- 评分由程序按量表计算（模型只输出维度等级），分数=25×Σ(w×维度均值)/Σw，覆盖率=Σ有效权重/Σ全部权重；
- 同维度多条追问链取等级均值；证据不足 level=null 不记零分；
- P06 不得凭本次训练宣布"已改善"：后端把模型返回的"已改善"钳制为"待复测"，
  只有 P09 evaluate 独立达标才允许置为"已改善"；
- P09 generate 阶段 verdict 必须为 null（后端强制校验），criteria 冻结保存，evaluate 用冻结标准；
- P08 每天总时长不得超过预算（后端校验）；P10 只产出建议与文案，状态更新由后端执行；
- 所有接口 JWT + user_id 归属校验。
"""

import json
import uuid
from datetime import UTC, datetime, date

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field

import db
import prompts
import rubrics
import sessions
from auth import get_current_user
from errors import Conflict, ExternalServiceError, InvalidInput, NotFound
from projects import get_project

router = APIRouter(prefix="/v1", tags=["growth"])

MODULE_TO_RUBRIC = {
    "专业知识": "专业知识",
    "科研项目": "科研项目",
    "英语面试": "英语面试",
    "综合素质": "综合素质",
}


def now():
    return datetime.now(UTC).isoformat()


def _alloc(prefix):
    return prefix + uuid.uuid4().hex[:8]


async def _call_prompt(key, variables) -> prompts.Outcome:
    try:
        return await prompts.call(key, variables)
    except prompts.PromptError as err:
        raise ExternalServiceError(str(err)) from None


def _chains_from_turns(turns):
    """按追问链分组（保持场次顺序），供 P05/P06 使用。"""
    chains = {}
    for t in turns:
        chains.setdefault(t["chain_id"], []).append(t)
    return list(chains.values())


def _turn_payload(t):
    analysis = None
    if t["analysis"]:
        try:
            analysis = json.loads(t["analysis"])
        except json.JSONDecodeError:
            analysis = None
    return {
        "chain_id": t["chain_id"],
        "question_id": t["question_id"],
        "point_id": t["point_id"],
        "question": t["question"],
        "answer": t["answer"],
        "answer_status": t["answer_status"],
        "hint_used": bool(t["hint_used"]),
        "analysis": analysis,  # P04 暂时判断接入评分与诊断
    }


def _weakness_payload(w):
    return {
        "weakness_id": w["public_id"],
        "project_id": w["project_id"],
        "point_id": w["point_id"],
        "category": w["category"],
        "status": w["status"],
        "question_ids": json.loads(w["question_ids"]) if w["question_ids"] else [],
        "quote": w["quote"] or "",
        "reason": w["reason"] or "",
        "priority": w["priority"],
        "task": w["task"] or "",
        "pass_criteria": json.loads(w["pass_criteria"]) if w["pass_criteria"] else [],
    }


# ---------------------------------------------------------------- P05 评分

async def _score_session(con, session, user) -> dict:
    turns = con.execute(
        "SELECT * FROM session_turns WHERE session_id=? ORDER BY id", (session["id"],)
    ).fetchall()
    chains = [_turn_payload(t) for t in turns if t["answer_status"] == "answered" and (t["answer"] or "").strip()]
    if not chains:
        raise Conflict("没有有效作答，无法评分")
    sources = []
    if session["project_id"] is not None:
        sources = _project_sources(con, session["project_id"])
    rubric_key = MODULE_TO_RUBRIC[session["module"]]
    rubric = rubrics.RUBRICS[rubric_key]
    audio_evidence = [
        json.loads(t["audio_evidence"])
        for t in turns
        if t["audio_evidence"]
    ] or None
    outcome = await _call_prompt(
        "P05",
        {
            "module": rubric_key,
            "rubric": rubric,
            "chains": chains,
            "sources": sources,
            "audio_evidence": audio_evidence,
        },
    )
    data = outcome.data
    # 同链同维度仅一条（设计文档要求），重复则视为模型输出异常
    seen = set()
    for item in data.items:
        if item.dimension not in rubric or not any(t["chain_id"] == item.chain_id for t in chains):
            raise ExternalServiceError("评分维度或追问链与本场面试不一致")
        if item.dimension in rubrics.AUDIO_ONLY_DIMENSIONS and not any(
            t["chain_id"] == item.chain_id and t["audio_evidence"]
            and (json.loads(t["audio_evidence"]).get("fluency_available")
                 if item.dimension == "流利度" else json.loads(t["audio_evidence"]).get("pronunciation"))
            for t in turns
        ):
            item.level = None
            item.null_reason = "缺少该维度的语音分析证据"
            item.reason = item.null_reason
            item.met, item.missing, item.quotes = [], [], []
        key = (item.chain_id, item.dimension)
        if key in seen:
            raise ExternalServiceError("评分结果同一追问链同一维度重复，转人工核对")
        seen.add(key)
    con.execute("DELETE FROM scores WHERE session_id=?", (session["id"],))
    for item in data.items:
        con.execute(
            "INSERT INTO scores(session_id, chain_id, dimension, level, quotes, met, missing, "
            "hint_used, reason, null_reason, rubric_version, prompt_version, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                session["id"],
                item.chain_id,
                item.dimension,
                item.level,
                json.dumps([q.model_dump(mode="json") for q in item.quotes], ensure_ascii=False),
                json.dumps(item.met, ensure_ascii=False),
                json.dumps(item.missing, ensure_ascii=False),
                1 if item.hint_used else 0,
                item.reason,
                item.null_reason,
                "v1",
                outcome.version,
                now(),
            ),
        )
    # 程序侧汇总：同维度不同链取均值
    dim_levels = {}
    for item in data.items:
        if item.level is None:
            continue
        dim_levels.setdefault(item.dimension, []).append(item.level)
    levels = {dim: sum(v) / len(v) for dim, v in dim_levels.items()}
    result = rubrics.score(rubric_key, levels, audio_evidence=audio_evidence)
    return {
        "items": data.model_dump(mode="json")["items"],
        "unassessed": [d for d in rubric if d not in result["effective"]],
        "next_step": data.next_step,
        "dimensions": {d: round(v * 25, 1) for d, v in result["effective"].items()},
        "score": result["score"],
        "coverage": result["coverage"],
        "prompt_version": outcome.version,
    }


# ---------------------------------------------------------------- P06 诊断

async def _diagnose(con, session, project, user, score_items) -> dict:
    turns = con.execute(
        "SELECT * FROM session_turns WHERE session_id=? ORDER BY id", (session["id"],)
    ).fetchall()
    chain_payloads = [_turn_payload(t) for t in turns]
    # 考点 ID 必须取自后端持久化记录：缺失时不交给模型猜测，明确转人工核对
    if any(t["point_id"] is None for t in chain_payloads):
        raise ExternalServiceError("问答记录缺少考点 ID，无法诊断，转人工核对")
    profile = json.loads(project["profile"]) if project["profile"] else None
    outcome = await _call_prompt(
        "P06",
        {
            "profile": profile,
            "items": score_items,
            "chains": chain_payloads,
            "previous_issues": [
                _weakness_payload(w)
                for w in con.execute(
                    "SELECT * FROM weaknesses WHERE project_id=?", (project["id"],)
                ).fetchall()
            ],
        },
    )
    data = outcome.data
    created, updated = [], []
    for issue in data.issues:
        # 后端钳制：P06 不得凭本次训练宣布"已改善"
        status = issue.status if issue.status != "已改善" else "待复测"
        existing = None
        if issue.weakness_id:
            existing = con.execute(
                "SELECT * FROM weaknesses WHERE public_id=? AND project_id=? AND user_id=?",
                (issue.weakness_id, project["id"], user["id"]),
            ).fetchone()
        if existing is None:
            existing = con.execute(
                "SELECT * FROM weaknesses WHERE project_id=? AND point_id=? AND category=?",
                (project["id"], issue.point_id, issue.category),
            ).fetchone()
        payload = (
            issue.question_ids,
            issue.quote,
            issue.reason,
            issue.priority,
            issue.task,
            issue.pass_criteria,
        )
        if existing:
            con.execute(
                "UPDATE weaknesses SET status=?, question_ids=?, quote=?, reason=?, priority=?, "
                "task=?, pass_criteria=?, prompt_version=?, updated_at=? WHERE id=?",
                (
                    status,
                    json.dumps(payload[0], ensure_ascii=False),
                    payload[1],
                    payload[2],
                    payload[3],
                    payload[4],
                    json.dumps(payload[5], ensure_ascii=False),
                    outcome.version,
                    now(),
                    existing["id"],
                ),
            )
            updated.append(existing["public_id"])
        else:
            public_id = _alloc("W")
            con.execute(
                "INSERT INTO weaknesses(public_id, user_id, project_id, point_id, category, status, "
                "question_ids, quote, reason, priority, task, pass_criteria, next_action, "
                "prompt_version, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    public_id,
                    user["id"],
                    project["id"],
                    issue.point_id,
                    issue.category,
                    status,
                    json.dumps(payload[0], ensure_ascii=False),
                    payload[1],
                    payload[2],
                    payload[3],
                    payload[4],
                    json.dumps(payload[5], ensure_ascii=False),
                    None,
                    outcome.version,
                    now(),
                    now(),
                ),
            )
            created.append(public_id)
    weaknesses = [
        _weakness_payload(w)
        for w in con.execute(
            "SELECT * FROM weaknesses WHERE project_id=? ORDER BY id", (project["id"],)
        ).fetchall()
    ]
    return {
        "weaknesses": weaknesses,
        "clarified_points": list(data.clarified_points),
        "created": created,
        "updated": updated,
        "prompt_version": outcome.version,
    }


# ---------------------------------------------------------------- 报告（P05+P06+P07）

async def _history_for_project(con, project_id, exclude_session_id=None):
    sessions_rows = con.execute(
        "SELECT s.public_id, s.module, s.mode, s.report_json, s.completed_at "
        "FROM sessions s WHERE s.project_id=? AND s.status='completed' AND s.report_json IS NOT NULL "
        "ORDER BY s.completed_at",
        (project_id,),
    ).fetchall()
    history = []
    for s in sessions_rows:
        if exclude_session_id and s["public_id"] == exclude_session_id:
            continue
        report = json.loads(s["report_json"])
        history.append(
            {
                "session_id": s["public_id"],
                "module": s["module"],
                "mode": s["mode"],
                "completed_at": s["completed_at"],
                "score": report.get("score"),
                "coverage": report.get("coverage"),
            }
        )
    return history


async def _build_report(public_id: str, user: dict) -> dict:
    """生成场次报告：P05 评分 → P06 诊断 → P07 历史对比，快照存 sessions.report_json。"""
    with db.connect() as con:
        session = sessions.get_session(con, public_id, user)
        if session["status"] != "completed":
            raise Conflict("面试场次尚未结束，请先完成面试")
        project = con.execute(
            "SELECT * FROM projects WHERE id=?", (session["project_id"],)
        ).fetchone() if session["project_id"] else None
        scoring = await _score_session(con, session, user)
        # 不能在等待外部模型时占用 SQLite 写锁。
        con.commit()
        if not project:
            report = {
                **scoring, "session_id": public_id, "module": sessions.direction(session),
                "mode": session["mode"], "status": "ready", "created_at": now(),
                "history": {"next_step": scoring["next_step"]}, "weaknesses": [],
                "prompt_versions": {"P05": scoring["prompt_version"]},
            }
            con.execute("UPDATE sessions SET report_json=?, report_status='ready' WHERE id=?",
                        (json.dumps(report, ensure_ascii=False), session["id"]))
            return report
        # P06
        try:
            diagnosis = await _diagnose(con, session, project, user, scoring["items"])
        except ExternalServiceError as err:
            con.execute(
                "UPDATE sessions SET report_status='needs_review' WHERE id=?", (session["id"],)
            )
            con.commit()  # 异常路径下连接事务默认回滚，先提交评分与状态
            raise ExternalServiceError(f"评分已生成，但薄弱点诊断失败：{err.detail}") from err
        con.commit()
        # P07
        history = await _history_for_project(con, project["id"], exclude_session_id=public_id)
        retests = [
            {
                "retest_id": r["public_id"],
                "task_id": r["task_id"],
                "weakness_id": r["weakness_public_id"],
                "verdict": r["verdict"],
                "question": r["question"],
                "hint_used": bool(r["hint_used"]),
            }
            for r in con.execute(
                "SELECT r.*, w.public_id AS weakness_public_id FROM retests r "
                "JOIN weaknesses w ON w.id=r.weakness_id "
                "WHERE w.project_id=?", (project["id"],)
            ).fetchall()
        ]
        p07 = None
        try:
            outcome = await _call_prompt(
                "P07",
                {
                    "history": history,
                    "current": {
                        "session_id": public_id,
                        "score": scoring["score"],
                        "coverage": scoring["coverage"],
                        "weaknesses": diagnosis["weaknesses"],
                    },
                    "retests": retests,
                },
            )
            p07 = outcome.data.model_dump(mode="json")
        except ExternalServiceError as err:
            con.execute(
                "UPDATE sessions SET report_status='needs_review' WHERE id=?", (session["id"],)
            )
            con.commit()  # 异常路径下连接事务默认回滚，先提交评分与状态
            raise ExternalServiceError(f"评分与诊断已生成，但历史对比失败：{err.detail}") from err
        report = {
            "session_id": public_id,
            "module": session["module"],
            "mode": session["mode"],
            "status": "ready",
            "score": scoring["score"],
            "coverage": scoring["coverage"],
            "items": scoring["items"],
            "dimensions": scoring["dimensions"],
            "unassessed": scoring["unassessed"],
            "weaknesses": diagnosis["weaknesses"],
            "clarified_points": diagnosis["clarified_points"],
            "history": p07,
            "prompt_versions": {
                "P05": scoring["prompt_version"],
                "P06": diagnosis["prompt_version"],
                "P07": p07 and "v1",
            },
            "created_at": now(),
        }
        con.execute(
            "UPDATE sessions SET report_json=?, report_status='ready' WHERE id=?",
            (json.dumps(report, ensure_ascii=False), session["id"]),
        )
    return report


async def generate_report(public_id: str, user: dict) -> dict:
    """正式报告按场次缓存。后台和显式请求共用同一原子领取入口。"""
    with db.connect() as con:
        con.execute("BEGIN IMMEDIATE")
        row = sessions.get_session(con, public_id, user)
        if row["report_json"]:
            return {**json.loads(row["report_json"]), "module": sessions.direction(row)}
        if row["status"] != "completed" or row["report_status"] == "running":
            raise Conflict("面试尚未结束或报告正在生成")
        con.execute("UPDATE sessions SET report_status='running' WHERE id=?", (row["id"],))
    try:
        return await _build_report(public_id, {"id": row["user_id"], "role": "user"})
    except Exception:
        with db.connect() as con:
            con.execute("UPDATE sessions SET report_status='failed' WHERE id=? AND report_status='running'", (row["id"],))
        raise


@router.post("/sessions/{public_id}/report")
async def create_report(public_id: str, user: dict = Depends(get_current_user)):
    return await generate_report(public_id, user)


@router.get("/sessions/{public_id}/report")
def get_report(public_id: str, user: dict = Depends(get_current_user)):
    with db.connect() as con:
        session = sessions.get_session(con, public_id, user)
        if not session["report_json"]:
            raise NotFound("报告尚未生成，请先完成面试并生成报告")
        report = json.loads(session["report_json"])
        report["module"] = sessions.direction(session)
        report["status"] = session["report_status"] or report.get("status", "ready")
    return report


# ---------------------------------------------------------------- P08 训练任务

class GenerateTasksForm(BaseModel):
    project_id: str


@router.post("/training/tasks")
async def generate_tasks(form: GenerateTasksForm, user: dict = Depends(get_current_user)):
    with db.connect() as con:
        project = get_project(con, form.project_id, user)
        weaknesses = con.execute(
            "SELECT * FROM weaknesses WHERE project_id=? AND status IN ('待确认','已确认','待复测') "
            "ORDER BY (priority='高') DESC, id",
            (project["id"],),
        ).fetchall()
        if not weaknesses:
            raise Conflict("暂无可安排的薄弱点，请先生成诊断报告")
        profile = con.execute(
            "SELECT * FROM profiles WHERE user_id=?", (user["id"],)
        ).fetchone()
        if not profile or not profile["daily_budget"]:
            raise InvalidInput("请先在个人档案中填写每日可用分钟数")
        days = None
        if profile["interview_date"]:
            try:
                target_date = date.fromisoformat(profile["interview_date"])
                days = max((target_date - date.today()).days, 0)
            except ValueError:
                days = None
        resources = _project_sources(con, project["id"])
        completed = [
            dict(t)
            for t in con.execute(
                "SELECT * FROM training_tasks WHERE user_id=? AND status='done'",
                (user["id"],),
            ).fetchall()
        ]
        outcome = await _call_prompt(
            "P08",
            {
                "issues": [_weakness_payload(w) for w in weaknesses],
                "target": json.loads(profile["target"]) if profile["target"] else None,
                "daily_budget": profile["daily_budget"],
                "days": days,
                "resources": resources,
                "completed": completed,
            },
        )
        data = outcome.data
        # 后端校验：每天总时长不得超过预算
        day_sums = {}
        for task in data.tasks:
            day_sums[task.day] = day_sums.get(task.day, 0) + task.minutes
        for day, total in day_sums.items():
            if total > profile["daily_budget"]:
                raise ExternalServiceError(
                    f"训练任务第 {day} 天总时长 {total} 分钟超过预算 {profile['daily_budget']} 分钟，转人工核对"
                )
        known_weakness_ids = {w["public_id"] for w in weaknesses}
        # 重新生成时替换未完成的任务（保留已完成的历史训练记录）
        con.execute(
            "DELETE FROM training_tasks WHERE user_id=? AND status IN ('todo','backlog')",
            (user["id"],),
        )
        created = []
        for task in data.tasks:
            if task.weakness_id not in known_weakness_ids:
                raise ExternalServiceError("训练任务引用了未知薄弱点，转人工核对")
            public_id = _alloc("T")
            con.execute(
                "INSERT INTO training_tasks(public_id, user_id, weakness_id, module, day, minutes, "
                "action, deliverable, resource_ids, pass_criteria, retest_method, status, "
                "prompt_version, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,'todo',?,?)",
                (
                    public_id,
                    user["id"],
                    next(w["id"] for w in weaknesses if w["public_id"] == task.weakness_id),
                    task.module,
                    task.day,
                    task.minutes,
                    task.action,
                    task.deliverable,
                    json.dumps(task.resource_ids, ensure_ascii=False),
                    json.dumps(task.pass_criteria, ensure_ascii=False),
                    task.retest_method,
                    outcome.version,
                    now(),
                ),
            )
            created.append(public_id)
    return {
        "tasks": [
            {
                "task_id": pid,
                "day": t.day,
                "weakness_id": t.weakness_id,
                "module": t.module,
                "minutes": t.minutes,
                "action": t.action,
                "deliverable": t.deliverable,
                "pass_criteria": t.pass_criteria,
                "retest_method": t.retest_method,
            }
            for pid, t in zip(created, data.tasks)
        ],
        "backlog": list(data.backlog),
        "prompt_version": outcome.version,
    }


@router.get("/training/tasks")
def list_tasks(user: dict = Depends(get_current_user)):
    with db.connect() as con:
        rows = con.execute(
            "SELECT t.*, w.public_id AS weakness_public_id FROM training_tasks t "
            "JOIN weaknesses w ON w.id=t.weakness_id WHERE t.user_id=? ORDER BY t.id DESC LIMIT 200",
            (user["id"],),
        ).fetchall()
    return [_task_view(r) for r in rows]


def _task_view(t):
    return {
        "task_id": t["public_id"],
        "weakness_id": t["weakness_public_id"],
        "module": t["module"],
        "day": t["day"],
        "minutes": t["minutes"],
        "action": t["action"],
        "deliverable": t["deliverable"],
        "resource_ids": json.loads(t["resource_ids"]) if t["resource_ids"] else [],
        "pass_criteria": json.loads(t["pass_criteria"]) if t["pass_criteria"] else [],
        "retest_method": t["retest_method"],
        "status": t["status"],
        "created_at": t["created_at"],
        "completed_at": t["completed_at"],
    }


class TaskUpdate(BaseModel):
    status: str = Field(min_length=1, max_length=20)


@router.get("/training/tasks/{task_id}")
def task_detail(task_id: str, user: dict = Depends(get_current_user)):
    with db.connect() as con:
        row = con.execute(
            "SELECT t.*, w.public_id AS weakness_public_id FROM training_tasks t "
            "JOIN weaknesses w ON w.id=t.weakness_id WHERE t.public_id=? AND t.user_id=?",
            (task_id, user["id"]),
        ).fetchone()
    if not row:
        raise NotFound("任务不存在")
    return _task_view(row)


@router.put("/training/tasks/{task_id}")
def update_task(task_id: str, form: TaskUpdate, user: dict = Depends(get_current_user)):
    if form.status not in ("todo", "done", "backlog"):
        raise InvalidInput("status 只能是 todo、done 或 backlog")
    with db.connect() as con:
        row = con.execute(
            "SELECT * FROM training_tasks WHERE public_id=? AND user_id=?",
            (task_id, user["id"]),
        ).fetchone()
        if not row:
            raise NotFound("任务不存在")
        con.execute(
            "UPDATE training_tasks SET status=?, completed_at=? WHERE id=?",
            (form.status, now() if form.status == "done" else None, row["id"]),
        )
        updated = con.execute(
            "SELECT t.*, w.public_id AS weakness_public_id FROM training_tasks t "
            "JOIN weaknesses w ON w.id=t.weakness_id WHERE t.id=?", (row["id"],)
        ).fetchone()
    return _task_view(updated)


# ---------------------------------------------------------------- P09 独立复测

class RetestForm(BaseModel):
    phase: str = Field(min_length=1, max_length=20)
    answer: str | None = Field(None, max_length=20000)
    hint_used: bool = False


@router.post("/training/tasks/{task_id}/retests")
async def create_retest(task_id: str, response: Response, form: RetestForm, user: dict = Depends(get_current_user)):
    if form.phase not in ("generate", "evaluate"):
        raise InvalidInput("phase 只能是 generate 或 evaluate")
    with db.connect() as con:
        task = con.execute(
            "SELECT t.*, w.public_id AS weakness_public_id, w.project_id, w.status AS weakness_status "
            "FROM training_tasks t JOIN weaknesses w ON w.id=t.weakness_id "
            "WHERE t.public_id=? AND t.user_id=?",
            (task_id, user["id"]),
        ).fetchone()
        if not task:
            raise NotFound("任务不存在")
        weakness = con.execute(
            "SELECT * FROM weaknesses WHERE id=?", (task["weakness_id"],)
        ).fetchone()
        project = con.execute(
            "SELECT * FROM projects WHERE id=?", (task["project_id"],)
        ).fetchone()
        sources = _project_sources(con, task["project_id"])
        previous_qa = {
            "question_ids": json.loads(weakness["question_ids"]) if weakness["question_ids"] else [],
            "quote": weakness["quote"] or "",
        }
        if form.phase == "generate":
            if con.execute(
                "SELECT 1 FROM retests WHERE task_id=? AND phase='evaluate'",
                (task["id"],),
            ).fetchone():
                raise Conflict("该任务已完成复测，请完成训练后由 P10 安排新一轮复测")
            existing = con.execute(
                "SELECT * FROM retests WHERE task_id=? AND phase='generate'",
                (task["id"],),
            ).fetchone()
            if existing:
                return {
                    "retest_id": existing["public_id"],
                    "phase": "generate",
                    "question": existing["question"],
                    "equivalence": existing["equivalence"],
                    "verdict": None,
                    "note": "已存在生成好的复测题（验收标准已冻结），请直接作答并提交 evaluate",
                }
            outcome = await _call_prompt(
                "P09",
                {
                    "phase": "generate",
                    "issue": _weakness_payload(weakness),
                    "old_sources": sources,
                    "new_sources": sources,
                    "previous_qa": previous_qa,
                    "test": {},
                    "answer": None,
                    "hint_used": False,
                },
            )
            data = outcome.data
            if data.verdict is not None:
                raise ExternalServiceError("generate 阶段 verdict 必须为 null，转人工核对")
            public_id = _alloc("V")
            con.execute(
                "INSERT INTO retests(public_id, user_id, task_id, weakness_id, phase, question, "
                "criteria, equivalence, answer, hint_used, verdict, quotes, remaining, next_action, "
                "material_changes, material_status, old_sources, prompt_version, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    public_id,
                    user["id"],
                    task["id"],
                    task["weakness_id"],
                    "generate",
                    data.test.question,
                    json.dumps(data.test.criteria, ensure_ascii=False),
                    data.test.equivalence,
                    None,
                    0,
                    None,
                    None,
                    None,
                    None,
                    json.dumps(data.material_changes, ensure_ascii=False),
                    data.material_status,
                    json.dumps(sources, ensure_ascii=False),
                    outcome.version,
                    now(),
                    now(),
                ),
            )
            response.status_code = 201
            return {
                "retest_id": public_id,
                "phase": "generate",
                "question": data.test.question,
                "equivalence": data.test.equivalence,
                "verdict": None,
                "material_status": data.material_status,
                "note": "验收标准已冻结保存，仅服务端可见",
            }
        # evaluate
        existing = con.execute(
            "SELECT * FROM retests WHERE task_id=? AND phase='generate' ORDER BY id DESC LIMIT 1",
            (task["id"],),
        ).fetchone()
        if not existing:
            raise Conflict("请先生成复测题（phase=generate）")
        frozen_test = {
            "question": existing["question"],
            "criteria": json.loads(existing["criteria"]) if existing["criteria"] else [],
            "equivalence": existing["equivalence"] or "",
        }
        old_sources = json.loads(existing["old_sources"]) if existing["old_sources"] else []
        outcome = await _call_prompt(
            "P09",
            {
                "phase": "evaluate",
                "issue": _weakness_payload(weakness),
                "old_sources": old_sources,
                "new_sources": sources,
                "previous_qa": previous_qa,
                "test": frozen_test,
                "answer": form.answer,
                "hint_used": form.hint_used,
            },
        )
        data = outcome.data
        ts = now()
        con.execute(
            "UPDATE retests SET phase='evaluate', answer=?, hint_used=?, verdict=?, quotes=?, "
            "remaining=?, next_action=?, material_changes=?, material_status=?, updated_at=? WHERE id=?",
            (
                form.answer,
                1 if form.hint_used else 0,
                data.verdict,
                json.dumps(data.quotes, ensure_ascii=False),
                json.dumps(data.remaining, ensure_ascii=False),
                data.next_action,
                json.dumps(data.material_changes, ensure_ascii=False),
                data.material_status,
                ts,
                existing["id"],
            ),
        )
        # 状态更新由后端执行：独立达标才允许"已改善"，其余回到"待复测"
        new_status = "已改善" if data.verdict == "独立达标" else "待复测"
        con.execute(
            "UPDATE weaknesses SET status=?, updated_at=? WHERE id=?",
            (new_status, ts, task["weakness_id"]),
        )
        return {
            "retest_id": existing["public_id"],
            "phase": "evaluate",
            "verdict": data.verdict,
            "weakness_status": new_status,
            "material_status": data.material_status,
            "next_action": data.next_action,
        }


# ---------------------------------------------------------------- P10 闭环调度

class CycleForm(BaseModel):
    project_id: str


@router.post("/growth/cycle")
async def run_cycle(form: CycleForm, user: dict = Depends(get_current_user)):
    with db.connect() as con:
        project = get_project(con, form.project_id, user)
        weaknesses = con.execute(
            "SELECT * FROM weaknesses WHERE project_id=? AND status != '已改善' ORDER BY id",
            (project["id"],),
        ).fetchall()
        if not weaknesses:
            raise Conflict("没有待处理的薄弱点")
        last_session = con.execute(
            "SELECT * FROM sessions WHERE project_id=? AND status='completed' "
            "ORDER BY completed_at DESC LIMIT 1",
            (project["id"],),
        ).fetchone()
        report = json.loads(last_session["report_json"]) if last_session and last_session["report_json"] else None
        profile = con.execute(
            "SELECT * FROM profiles WHERE user_id=?", (user["id"],)
        ).fetchone()
        results = []
        for w in weaknesses:
            tasks = [
                dict(t)
                for t in con.execute(
                    "SELECT * FROM training_tasks WHERE weakness_id=? ORDER BY id", (w["id"],)
                ).fetchall()
            ]
            retests = [
                dict(r)
                for r in con.execute(
                    "SELECT * FROM retests WHERE weakness_id=? ORDER BY id DESC LIMIT 1",
                    (w["id"],),
                ).fetchall()
            ]
            outcome = await _call_prompt(
                "P10",
                {
                    "report": report,
                    "issues": [_weakness_payload(w)],
                    "tasks": tasks,
                    "material_changes": (
                        json.loads(retests[0]["material_changes"])
                        if retests and retests[0]["material_changes"]
                        else None
                    ),
                    "retest_result": retests[0]["verdict"] if retests else None,
                    "current_status": {"weakness_id": w["public_id"], "status": w["status"]},
                    "user_goal": json.loads(profile["target"]) if profile and profile["target"] else None,
                },
            )
            data = outcome.data
            # 后端记录建议（状态更新与接口调用由后端按 P09/P08 流程执行）
            con.execute(
                "UPDATE weaknesses SET next_action=?, updated_at=? WHERE id=?",
                (data.next_action, now(), w["id"]),
            )
            results.append(
                {
                    "weakness_id": w["public_id"],
                    "next_action": data.next_action,
                    "module": data.module,
                    "material_status": data.material_status,
                    "user_message": data.user_message,
                    "required_deliverables": data.required_deliverables,
                    "call_module": data.call_module,
                    "ability_status_unchanged": data.ability_status_unchanged,
                    "reason": data.reason,
                }
            )
    return {"cycle": results}


# ---------------------------------------------------------------- P07 历史查询

@router.get("/growth/history")
def growth_history(
    project_id: str | None = None, user: dict = Depends(get_current_user)
):
    """查询历史评分、薄弱点与训练记录（P07 数据来源）。"""
    with db.connect() as con:
        if project_id:
            project = get_project(con, project_id, user)
            project_row_id = project["id"]
            project_ids = [project_row_id]
        else:
            project_ids = [
                r["id"]
                for r in con.execute(
                    "SELECT id FROM projects WHERE user_id=?", (user["id"],)
                ).fetchall()
            ]
        if not project_ids:
            sessions_rows = []
        else:
            placeholders = ",".join("?" for _ in project_ids)
            sessions_rows = con.execute(
                f"SELECT s.public_id, s.module, s.mode, s.status, s.completed_at, s.report_status, "
                f"s.report_json FROM sessions s WHERE s.project_id IN ({placeholders}) "
                f"ORDER BY s.completed_at DESC",
                project_ids,
            ).fetchall()
        history_sessions = []
        for s in sessions_rows:
            report = json.loads(s["report_json"]) if s["report_json"] else None
            history_sessions.append(
                {
                    "session_id": s["public_id"],
                    "module": s["module"],
                    "mode": s["mode"],
                    "status": s["status"],
                    "completed_at": s["completed_at"],
                    "score": report.get("score") if report else None,
                    "coverage": report.get("coverage") if report else None,
                }
            )
        weaknesses = [
            _weakness_payload(w)
            for w in con.execute(
                f"SELECT * FROM weaknesses WHERE project_id IN ({placeholders}) ORDER BY updated_at DESC",
                project_ids,
            ).fetchall()
        ] if project_ids else []
        tasks = [
            {
                "task_id": t["public_id"],
                "weakness_id": t["weakness_public_id"],
                "module": t["module"],
                "day": t["day"],
                "minutes": t["minutes"],
                "action": t["action"],
                "deliverable": t["deliverable"],
                "status": t["status"],
                "created_at": t["created_at"],
                "completed_at": t["completed_at"],
            }
            for t in con.execute(
                f"SELECT t.*, w.public_id AS weakness_public_id FROM training_tasks t "
                f"JOIN weaknesses w ON w.id=t.weakness_id WHERE t.user_id=? ORDER BY t.id DESC",
                (user["id"],),
            ).fetchall()
        ]
        retests = [
            {
                "retest_id": r["public_id"],
                "task_id": r["task_id"],
                "weakness_id": r["weakness_public_id"],
                "phase": r["phase"],
                "question": r["question"],
                "verdict": r["verdict"],
                "hint_used": bool(r["hint_used"]),
                "material_status": r["material_status"],
                "created_at": r["created_at"],
            }
            for r in con.execute(
                f"SELECT r.*, w.public_id AS weakness_public_id FROM retests r "
                f"JOIN weaknesses w ON w.id=r.weakness_id WHERE r.user_id=? ORDER BY r.id DESC",
                (user["id"],),
            ).fetchall()
        ]
    return {
        "sessions": history_sessions,
        "weaknesses": weaknesses,
        "tasks": tasks,
        "retests": retests,
    }


def _project_sources(con, project_id):
    from interview import _project_sources as sources_of

    return sources_of(con, project_id)
