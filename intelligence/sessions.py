"""公共 Session/Turns 服务：面试场次创建/查询、主问与追问保存、回答更新、结束校验。

追问链规则（服务端强制）：
- 主问 parent_id=null，且必须使用该场次中尚未出现的新 chain_id；
- 追问 parent_id=同场次同链上一题的 question_id，chain_id 必须与父题一致；
- followup_depth 由服务端按链计数写入，客户端传值一律忽略；
- 首次保存题目（revision=1），提交回答更新同一条记录（revision+1，旧版本快照入 turn_revisions）；
- 同一 (question_id, revision) 内容冲突时 409 要求核对。
"""

import json
import re
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

import app_config
import db
from fixed_questions import BANKS, canonical_direction, resume_project
from auth import get_current_user, owned_or_none, require_owner
from errors import Conflict, InvalidInput, NotFound

router = APIRouter(prefix="/v1/sessions", tags=["sessions"])

MODULES = tuple(BANKS)
MODES = ("标准", "深度", "压力", "专项", "复测")
QUESTION_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
CHAIN_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def now():
    return datetime.now(UTC).isoformat()


def allocate_public_id():
    return "S" + uuid.uuid4().hex[:10]


class SessionCreate(BaseModel):
    module: str
    mode: str = "标准"
    project_id: str | None = None
    expected_questions: int | None = Field(None, ge=1, le=50)
    duration_minutes: int | None = Field(None, ge=5, le=180)


def seconds_left(session) -> int:
    """按开始时间与实际经过时间计算剩余秒数（未设置时长时用配置默认值）。"""
    duration = session["duration_minutes"] or app_config.DEFAULT_INTERVIEW_MINUTES
    try:
        started = datetime.fromisoformat(session["started_at"])
    except (ValueError, TypeError):
        return 0
    if started.tzinfo is None:
        started = started.replace(tzinfo=UTC)
    elapsed = (datetime.now(UTC) - started).total_seconds()
    return max(0, int(duration * 60 - elapsed))


class TurnPut(BaseModel):
    chain_id: str = Field(min_length=1, max_length=64)
    parent_id: str | None = Field(None, max_length=64)
    point_id: str | None = Field(None, max_length=64)
    dimension: str | None = Field(None, max_length=100)
    difficulty: int | None = Field(None, ge=1, le=5)
    question: str = Field(min_length=1, max_length=4000)
    intent: str | None = Field(None, max_length=500)
    criteria: list[str] = Field(default_factory=list)
    alternatives: list[str] | None = None
    source_ids: list[str] = Field(default_factory=list)
    answer_status: str = "pending"
    answer: str | None = Field(None, max_length=20000)
    transcript_original: str | None = Field(None, max_length=20000)
    hint_used: bool = False
    challenge_reason: str | None = Field(None, max_length=500)
    audio_evidence: dict | None = None
    response_duration: float | None = Field(None, ge=0)
    interaction_type: str = "文字"
    rubric_version: str = "v1"
    prompt_version: str | None = Field(None, max_length=20)
    support_zh: str | None = Field(None, max_length=1000)
    question_type: str | None = Field(None, max_length=30)
    revision: int = Field(1, ge=1)


class CompleteForm(BaseModel):
    end_reason: str | None = Field(None, max_length=200)


def get_session(con, public_id, user):
    return owned_or_none(
        con, "SELECT * FROM sessions WHERE public_id=?", (public_id,), user, "user_id"
    )


def direction(row):
    return canonical_direction(row["question_bank"] or row["module"])


def public_session(row):
    name = direction(row)
    return {**dict(row), "module": name, "question_bank": name}


def turn_dict(row):
    data = dict(row)
    for field in ("criteria", "alternatives", "source_ids", "audio_evidence"):
        if data.get(field):
            try:
                data[field] = json.loads(data[field])
            except json.JSONDecodeError:
                pass
    data["hint_used"] = bool(data["hint_used"])
    return data


def _question_identity(form: TurnPut) -> str:
    """题目内容的稳定标识：更新回答时用于检测内容冲突。"""
    return json.dumps(
        {
            "chain_id": form.chain_id,
            "parent_id": form.parent_id,
            "point_id": form.point_id,
            "dimension": form.dimension,
            "difficulty": form.difficulty,
            "question": form.question,
            "intent": form.intent,
            "criteria": form.criteria,
            "alternatives": form.alternatives,
            "source_ids": form.source_ids,
            "support_zh": form.support_zh,
            "question_type": form.question_type,
        },
        ensure_ascii=False,
        sort_keys=True,
    )


def _validate_new_turn(con, session, question_id, form: TurnPut):
    if form.answer_status not in ("pending", "answered", "skipped", "unusable"):
        raise InvalidInput("answer_status 只能是 pending、answered、skipped 或 unusable")
    if form.interaction_type not in ("文字", "语音"):
        raise InvalidInput("interaction_type 只能是文字或语音")
    if not QUESTION_ID_PATTERN.fullmatch(question_id):
        raise InvalidInput("question_id 格式不合法")
    if not CHAIN_ID_PATTERN.fullmatch(form.chain_id):
        raise InvalidInput("chain_id 格式不合法")
    if form.answer_status != "pending" and not form.answer and form.answer_status != "skipped":
        raise InvalidInput("已回答的问题需要提供回答内容（跳过除外）")
    same_chain = con.execute(
        "SELECT question_id, chain_id, parent_id FROM session_turns WHERE session_id=? AND chain_id=?",
        (session["id"], form.chain_id),
    ).fetchall()
    if form.parent_id is None:
        if same_chain:
            raise Conflict("主问题需使用本场次中尚未出现的新追问链编号")
        followup_depth = 0
    else:
        parent = next((r for r in same_chain if r["question_id"] == form.parent_id), None)
        if not parent:
            raise Conflict(f"父题 {form.parent_id} 不存在于本场次同一追问链中")
        followup_depth = len(same_chain)
    return followup_depth


def _update_answer(con, session, existing, form: TurnPut):
    if form.revision != existing["revision"]:
        raise Conflict("该题已有更新版本，请重新读取后再提交")
    if _question_identity(form) != _stored_identity(existing):
        raise Conflict("题目内容与已保存记录不一致，请核对后再提交")
    ts = now()
    snapshot = json.dumps(dict(existing), ensure_ascii=False, default=str)
    con.execute(
        "INSERT INTO turn_revisions(turn_id, revision, snapshot, created_at) VALUES (?,?,?,?)",
        (existing["id"], existing["revision"], snapshot, ts),
    )
    con.execute(
        "UPDATE session_turns SET answer_status=?, answer=?, transcript_original=?, "
        "hint_used=?, challenge_reason=?, audio_evidence=?, response_duration=?, "
        "interaction_type=?, revision=?, updated_at=? WHERE id=?",
        (
            form.answer_status,
            form.answer,
            form.transcript_original,
            1 if form.hint_used else 0,
            form.challenge_reason,
            json.dumps(form.audio_evidence, ensure_ascii=False) if form.audio_evidence is not None else None,
            form.response_duration,
            form.interaction_type,
            existing["revision"] + 1,
            ts,
            existing["id"],
        ),
    )
    return con.execute(
        "SELECT * FROM session_turns WHERE id=?", (existing["id"],)
    ).fetchone()


def _stored_identity(row) -> str:
    return json.dumps(
        {
            "chain_id": row["chain_id"],
            "parent_id": row["parent_id"],
            "point_id": row["point_id"],
            "dimension": row["dimension"],
            "difficulty": row["difficulty"],
            "question": row["question"],
            "intent": row["intent"],
            "criteria": json.loads(row["criteria"]) if row["criteria"] else [],
            "alternatives": json.loads(row["alternatives"]) if row["alternatives"] else None,
            "source_ids": json.loads(row["source_ids"]) if row["source_ids"] else [],
            "support_zh": row["support_zh"] if "support_zh" in row.keys() else None,
            "question_type": row["question_type"] if "question_type" in row.keys() else None,
        },
        ensure_ascii=False,
        sort_keys=True,
    )


def research_sources(con, project_id, user_id):
    rows = con.execute(
        "SELECT id, blocks FROM project_materials WHERE project_id=? AND user_id=? "
        "AND kind='resume' AND document_id NOT LIKE 'prepmate-demo-v1:%' ORDER BY id DESC LIMIT 1",
        (project_id, user_id),
    ).fetchone()
    if not rows:
        raise Conflict("请先上传包含项目经历的简历")
    blocks = json.loads(rows["blocks"])
    text = "\n".join(block["text"] for block in blocks)
    excerpt = resume_project(text)
    if not excerpt:
        raise Conflict("未找到匹配的项目经历，请补充简历后重试")
    return [f"{rows['id']}:{i}" for i in range(len(blocks))], excerpt


@router.post("", status_code=201)
def create_session(form: SessionCreate, user: dict = Depends(get_current_user)):
    module = canonical_direction(form.module)
    if module not in MODULES:
        raise InvalidInput("面试方向可选：" + "、".join(MODULES))
    if form.expected_questions and form.expected_questions > len(BANKS[module]):
        raise InvalidInput("每个方向最多有 3 道主问题")
    scoring_module = "综合素质" if module == "专业素养" else module
    if form.mode not in MODES:
        raise InvalidInput("mode 只能是标准、深度、压力、专项或复测")
    project_row_id = None
    with db.connect() as con:
        if module == "科研项目":
            if not form.project_id:
                raise InvalidInput("请先上传简历并确认项目经历")
            project = owned_or_none(
                con,
                "SELECT id, user_id, status FROM projects WHERE public_id=?",
                (form.project_id,),
                user,
                "user_id",
            )
            if project["status"] != "confirmed":
                raise Conflict("请先确认简历中的项目经历")
            project_row_id = project["id"]
            research_sources(con, project_row_id, user["id"])
        ts = now()
        for _ in range(5):
            public_id = allocate_public_id()
            if not con.execute(
                "SELECT 1 FROM sessions WHERE public_id=?", (public_id,)
            ).fetchone():
                break
        con.execute(
            "INSERT INTO sessions(public_id, user_id, module, mode, project_id, rubric_version, "
            "status, expected_questions, duration_minutes, started_at, created_at, question_bank) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                public_id,
                user["id"],
                scoring_module,
                form.mode,
                project_row_id,
                "v1",
                "active",
                form.expected_questions,
                form.duration_minutes,
                ts,
                ts,
                module,
            ),
        )
        return public_session(get_session(con, public_id, user))


@router.get("")
def list_sessions(user: dict = Depends(get_current_user)):
    with db.connect() as con:
        rows = con.execute(
            "SELECT * FROM sessions WHERE user_id=? ORDER BY created_at DESC LIMIT 100",
            (user["id"],),
        ).fetchall()
    return [public_session(r) for r in rows]


@router.get("/{public_id}")
def session_detail(public_id: str, user: dict = Depends(get_current_user)):
    with db.connect() as con:
        return public_session(get_session(con, public_id, user))


@router.get("/{public_id}/turns")
def list_turns(public_id: str, user: dict = Depends(get_current_user)):
    """完整有序问答与评分依据（含 intent/criteria，仅服务端可读）。"""
    with db.connect() as con:
        session = get_session(con, public_id, user)
        rows = con.execute(
            "SELECT * FROM session_turns WHERE session_id=? ORDER BY id",
            (session["id"],),
        ).fetchall()
    return [turn_dict(r) for r in rows]


def next_question_id(con, session_id) -> str:
    count = con.execute(
        "SELECT count(*) FROM session_turns WHERE session_id=?", (session_id,)
    ).fetchone()[0]
    return f"Q{count + 1:03d}"


def next_chain_id(con, session_id) -> str:
    count = con.execute(
        "SELECT count(DISTINCT chain_id) FROM session_turns WHERE session_id=?", (session_id,)
    ).fetchone()[0]
    return f"C{count + 1:02d}"


def put_turn(con, session, user, question_id, form: TurnPut):
    """保存/更新一轮问答（服务级函数，供路由与面试编排共同调用）。"""
    require_owner(session["user_id"], user)
    if session["status"] == "completed":
        raise Conflict("面试场次已结束，不能继续保存")
    existing = con.execute(
        "SELECT * FROM session_turns WHERE session_id=? AND question_id=?",
        (session["id"], question_id),
    ).fetchone()
    if existing:
        row = _update_answer(con, session, existing, form)
    else:
        if form.revision != 1:
            raise Conflict("新题目的 revision 必须为 1")
        followup_depth = _validate_new_turn(con, session, question_id, form)
        ts = now()
        con.execute(
            "INSERT INTO session_turns(session_id, user_id, question_id, chain_id, parent_id, "
            "point_id, dimension, difficulty, question, intent, criteria, alternatives, "
            "source_ids, answer_status, answer, transcript_original, hint_used, "
            "challenge_reason, audio_evidence, response_duration, followup_depth, "
            "interaction_type, prompt_version, rubric_version, support_zh, question_type, "
            "revision, timestamp, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                session["id"],
                user["id"],
                question_id,
                form.chain_id,
                form.parent_id,
                form.point_id,
                form.dimension,
                form.difficulty,
                form.question,
                form.intent,
                json.dumps(form.criteria, ensure_ascii=False),
                json.dumps(form.alternatives, ensure_ascii=False) if form.alternatives is not None else None,
                json.dumps(form.source_ids, ensure_ascii=False),
                form.answer_status,
                form.answer,
                form.transcript_original,
                1 if form.hint_used else 0,
                form.challenge_reason,
                json.dumps(form.audio_evidence, ensure_ascii=False) if form.audio_evidence is not None else None,
                form.response_duration,
                followup_depth,
                form.interaction_type,
                form.prompt_version,
                form.rubric_version,
                form.support_zh,
                form.question_type,
                form.revision,
                ts,
                ts,
            ),
        )
        row = con.execute(
            "SELECT * FROM session_turns WHERE session_id=? AND question_id=?",
            (session["id"], question_id),
        ).fetchone()
    return row


@router.put("/{public_id}/turns/{question_id}")
def save_turn(
    public_id: str, question_id: str, form: TurnPut, user: dict = Depends(get_current_user)
):
    with db.connect() as con:
        session = get_session(con, public_id, user)
        row = put_turn(con, session, user, question_id, form)
    return turn_dict(row)


@router.post("/{public_id}/complete")
def complete_session(
    public_id: str, form: CompleteForm, user: dict = Depends(get_current_user)
):
    with db.connect() as con:
        session = get_session(con, public_id, user)
        require_owner(session["user_id"], user)
        if session["status"] == "completed":
            return {"status": "completed", "idempotent": True}
        pending = [
            r["question_id"]
            for r in con.execute(
                "SELECT question_id FROM session_turns WHERE session_id=? AND answer_status='pending'",
                (session["id"],),
            ).fetchall()
        ]
        main_count = con.execute(
            "SELECT count(*) FROM session_turns WHERE session_id=? AND parent_id IS NULL",
            (session["id"],),
        ).fetchone()[0]
        if pending:
            raise Conflict("还有问题未作答，请等待补齐后再结束")
        if session["expected_questions"] and main_count < session["expected_questions"]:
            raise Conflict("本轮问题数未达到预期，请先补齐主问题")
        ts = now()
        con.execute(
            "UPDATE sessions SET status='completed', completed_at=?, end_reason=?, report_status='queued' WHERE id=?",
            (ts, form.end_reason, session["id"]),
        )
        return {"status": "completed", "end_reason": form.end_reason}
