"""题库管理服务：题库 CRUD、题目增改、JSON/CSV 批量导入、指纹去重、检索接口。

- 题库按 (user_id, module, name) 唯一；module ∈ 专业知识/英语面试/综合素质；
- 指纹 = sha256(规范化题干)；同一题库内重复题（任意版本、含软删）不重复导入；
- 任何内容变更（导入/编辑）使题库 version +1，题目记录其入库版本 bank_version；
- 删除为软删除（题目 active=0、题库 status=archived），不物理删除历史数据；
- search_questions 为面试出题模块（P15/P11/P13）的统一检索入口。
"""

import csv
import hashlib
import io
import json
import re
import uuid
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

import db
from auth import get_current_user, owned_or_none, require_owner
from errors import Conflict, InvalidInput, NotFound

router = APIRouter(prefix="/v1/banks", tags=["banks"])

BANK_MODULES = ("专业知识", "英语面试", "综合素质")
QUESTION_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def now():
    return datetime.now(UTC).isoformat()


def allocate_public_id(prefix):
    return prefix + uuid.uuid4().hex[:10]


def fingerprint(question: str) -> str:
    normalized = re.sub(r"\s+", "", question).casefold()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def encode(value):
    return json.dumps(value, ensure_ascii=False)


class BankCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    module: str
    description: str | None = Field(None, max_length=500)


class BankUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=100)
    description: str | None = Field(None, max_length=500)
    status: str | None = None


class QuestionIn(BaseModel):
    category: str | None = Field(None, max_length=100)
    topic: str | None = Field(None, max_length=200)
    question: str = Field(min_length=1, max_length=4000)
    point_key: str | None = Field(None, max_length=64)
    dimension: str | None = Field(None, max_length=100)
    difficulty: int | None = Field(None, ge=1, le=5)
    intent: str | None = Field(None, max_length=500)
    criteria: list[str] = Field(default_factory=list)
    alternatives: list[str] | None = None
    source_ids: list[str] = Field(default_factory=list)
    expected_knowledge: str | None = None
    estimated_time: int | None = Field(None, ge=1)
    tags: list[str] = Field(default_factory=list)


class ImportBody(BaseModel):
    questions: list[QuestionIn] = Field(min_length=1, max_length=2000)


def get_bank(con, public_id, user):
    return owned_or_none(
        con, "SELECT * FROM question_banks WHERE public_id=?", (public_id,), user, "user_id"
    )


def question_dict(row):
    data = dict(row)
    for field in ("criteria", "alternatives", "source_ids", "tags"):
        if data.get(field):
            try:
                data[field] = json.loads(data[field])
            except json.JSONDecodeError:
                pass
    data["active"] = bool(data["active"])
    return data


def _insert_questions(con, bank, questions, version, source: str) -> dict:
    """批量入库并去重。返回 {added, duplicates, invalid, items}。"""
    added, duplicates, invalid = [], [], []
    seen = set()
    for i, q in enumerate(questions, 1):
        if not q.question.strip():
            invalid.append({"row": i, "reason": "题干为空", "source": source})
            continue
        fp = fingerprint(q.question)
        if fp in seen or con.execute(
            "SELECT 1 FROM bank_questions WHERE bank_id=? AND fingerprint=?",
            (bank["id"], fp),
        ).fetchone():
            duplicates.append({"row": i, "question": q.question[:60], "source": source})
            continue
        seen.add(fp)
        public_id = allocate_public_id("Q")
        con.execute(
            "INSERT INTO bank_questions(public_id, bank_id, bank_version, module, category, "
            "topic, question, point_key, dimension, difficulty, intent, criteria, alternatives, "
            "source_ids, expected_knowledge, estimated_time, tags, active, fingerprint, "
            "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                public_id,
                bank["id"],
                version,
                bank["module"],
                q.category,
                q.topic,
                q.question,
                q.point_key,
                q.dimension,
                q.difficulty,
                q.intent,
                encode(q.criteria),
                encode(q.alternatives) if q.alternatives is not None else None,
                encode(q.source_ids),
                q.expected_knowledge,
                q.estimated_time,
                encode(q.tags),
                1,
                fp,
                now(),
                now(),
            ),
        )
        added.append(public_id)
    return {"added": len(added), "duplicates": len(duplicates), "invalid": len(invalid), "items": added, "details": duplicates + invalid}


@router.post("", status_code=201)
def create_bank(form: BankCreate, user: dict = Depends(get_current_user)):
    if form.module not in BANK_MODULES:
        raise InvalidInput("module 只能是专业知识、英语面试或综合素质")
    ts = now()
    with db.connect() as con:
        if con.execute(
            "SELECT 1 FROM question_banks WHERE user_id=? AND module=? AND name=?",
            (user["id"], form.module, form.name),
        ).fetchone():
            raise Conflict("同名题库已存在")
        public_id = allocate_public_id("B")
        con.execute(
            "INSERT INTO question_banks(public_id, user_id, name, module, description, "
            "version, status, created_at, updated_at) VALUES (?,?,?,?,?,1,'active',?,?)",
            (public_id, user["id"], form.name, form.module, form.description, ts, ts),
        )
        return dict(get_bank(con, public_id, user))


@router.get("")
def list_banks(user: dict = Depends(get_current_user)):
    with db.connect() as con:
        rows = con.execute(
            "SELECT b.*, (SELECT count(*) FROM bank_questions q WHERE q.bank_id=b.id AND q.active=1) AS question_count "
            "FROM question_banks b WHERE b.user_id=? ORDER BY b.updated_at DESC LIMIT 100",
            (user["id"],),
        ).fetchall()
    return [dict(r) for r in rows]


@router.get("/{public_id}")
def bank_detail(public_id: str, user: dict = Depends(get_current_user)):
    with db.connect() as con:
        bank = get_bank(con, public_id, user)
        count = con.execute(
            "SELECT count(*) FROM bank_questions WHERE bank_id=? AND active=1",
            (bank["id"],),
        ).fetchone()[0]
    return {**dict(bank), "question_count": count}


@router.put("/{public_id}")
def update_bank(public_id: str, form: BankUpdate, user: dict = Depends(get_current_user)):
    with db.connect() as con:
        bank = get_bank(con, public_id, user)
        require_owner(bank["user_id"], user)
        if form.status is not None and form.status not in ("active", "archived"):
            raise InvalidInput("status 只能是 active 或 archived")
        con.execute(
            "UPDATE question_banks SET name=COALESCE(?,name), description=COALESCE(?,description), "
            "status=COALESCE(?,status), updated_at=? WHERE id=?",
            (form.name, form.description, form.status, now(), bank["id"]),
        )
        return dict(get_bank(con, public_id, user))


@router.delete("/{public_id}")
def archive_bank(public_id: str, user: dict = Depends(get_current_user)):
    """软删除：题库归档，历史数据保留。"""
    with db.connect() as con:
        bank = get_bank(con, public_id, user)
        require_owner(bank["user_id"], user)
        con.execute(
            "UPDATE question_banks SET status='archived', updated_at=? WHERE id=?",
            (now(), bank["id"]),
        )
    return {"archived": True}


@router.get("/{public_id}/questions")
def list_questions(
    public_id: str,
    difficulty: int | None = Query(None, ge=1, le=5),
    category: str | None = Query(None, max_length=100),
    q: str | None = Query(None, max_length=200),
    include_inactive: bool = False,
    limit: int = Query(50, ge=1, le=200),
    user: dict = Depends(get_current_user),
):
    with db.connect() as con:
        bank = get_bank(con, public_id, user)
        sql = "SELECT * FROM bank_questions WHERE bank_id=?"
        params: list = [bank["id"]]
        if not include_inactive:
            sql += " AND active=1"
        if difficulty is not None:
            sql += " AND difficulty=?"
            params.append(difficulty)
        if category:
            sql += " AND category=?"
            params.append(category)
        if q:
            sql += " AND question LIKE ?"
            params.append(f"%{q}%")
        sql += " ORDER BY id LIMIT ?"
        params.append(limit)
        rows = con.execute(sql, params).fetchall()
    return [question_dict(r) for r in rows]


@router.post("/{public_id}/questions", status_code=201)
def add_question(public_id: str, form: QuestionIn, user: dict = Depends(get_current_user)):
    with db.connect() as con:
        bank = get_bank(con, public_id, user)
        require_owner(bank["user_id"], user)
        if bank["status"] == "archived":
            raise Conflict("题库已归档")
        result = _insert_questions(con, bank, [form], bank["version"], "manual")
        if not result["added"]:
            raise Conflict("该题与题库中已有题目重复")
        version = bank["version"] + 1
        con.execute(
            "UPDATE question_banks SET version=?, updated_at=? WHERE id=?",
            (version, now(), bank["id"]),
        )
        row = con.execute(
            "SELECT * FROM bank_questions WHERE public_id=?",
            (result["items"][0],),
        ).fetchone()
    return question_dict(row)


@router.post("/{public_id}/import")
async def import_questions(
    public_id: str,
    request: Request,
    user: dict = Depends(get_current_user),
):
    """批量导入：JSON 体 {"questions":[...]} 或 multipart 上传 CSV 文件（UTF-8，首行为字段名）。

    实现说明：FastAPI 不允许同一端点混用 Pydantic 请求体与 File/Form 参数，
    因此这里手动按 Content-Type 解析请求（JSON / multipart CSV）。
    """
    questions: list[QuestionIn] = []
    source = "json"
    content_type = request.headers.get("content-type", "")
    if "multipart/form-data" in content_type:
        source = "csv"
        form = await request.form()
        upload = form.get("file")
        if upload is None:
            raise InvalidInput("multipart 请求中缺少 file 字段")
        raw = await upload.read()
        if len(raw) > 4 * 1024 * 1024:
            raise InvalidInput("CSV 文件超过 4 MB")
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise InvalidInput("CSV 需使用 UTF-8 编码") from None
        reader = csv.DictReader(io.StringIO(text))
        for i, row in enumerate(reader, 2):
            try:
                questions.append(_question_from_csv(row))
            except InvalidInput as err:
                raise InvalidInput(f"CSV 第 {i} 行：{err.detail}") from None
    elif "application/json" in content_type:
        raw = await request.body()
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            raise InvalidInput("JSON 请求体格式错误") from None
        try:
            body = ImportBody.model_validate(payload)
        except Exception as err:  # pydantic ValidationError
            raise InvalidInput("题目字段格式不正确，请核对 questions 数组") from err
        questions = body.questions
    else:
        raise InvalidInput("请提交 JSON 请求体（application/json）或 multipart CSV 文件")
    if not questions:
        raise InvalidInput("没有可导入的题目")
    with db.connect() as con:
        bank = get_bank(con, public_id, user)
        require_owner(bank["user_id"], user)
        if bank["status"] == "archived":
            raise Conflict("题库已归档")
        version = bank["version"] + 1
        result = _insert_questions(con, bank, questions, version, source)
        if result["added"]:
            con.execute(
                "UPDATE question_banks SET version=?, updated_at=? WHERE id=?",
                (version, now(), bank["id"]),
            )
    return {
        "bank_version": version if result["added"] else bank["version"],
        "added": result["added"],
        "duplicates": result["duplicates"],
        "invalid": result["invalid"],
        "details": result["details"][:50],
        "added_ids": result["items"],
    }


def _question_from_csv(row: dict) -> QuestionIn:
    def parse_list(value):
        value = (value or "").strip()
        if not value:
            return []
        if value.startswith("["):
            try:
                parsed = json.loads(value)
                if isinstance(parsed, list):
                    return [str(x) for x in parsed]
            except json.JSONDecodeError:
                raise InvalidInput("列表字段需为 JSON 数组或分号分隔文本") from None
        return [x.strip() for x in value.split("；") if x.strip()] or [
            x.strip() for x in value.split(";") if x.strip()
        ]

    try:
        difficulty = int(row.get("difficulty") or 0) or None
    except ValueError:
        raise InvalidInput("difficulty 需为整数") from None
    return QuestionIn(
        category=row.get("category") or None,
        topic=row.get("topic") or None,
        question=(row.get("question") or "").strip(),
        point_key=row.get("point_key") or None,
        dimension=row.get("dimension") or None,
        difficulty=difficulty,
        intent=row.get("intent") or None,
        criteria=parse_list(row.get("criteria")),
        alternatives=parse_list(row.get("alternatives")) or None,
        source_ids=parse_list(row.get("source_ids")),
        expected_knowledge=row.get("expected_knowledge") or None,
        estimated_time=int(row.get("estimated_time") or 0) or None
        if str(row.get("estimated_time") or "").isdigit()
        else None,
        tags=parse_list(row.get("tags")),
    )


@router.put("/{public_id}/questions/{question_id}")
def update_question(
    public_id: str, question_id: str, form: QuestionIn, user: dict = Depends(get_current_user)
):
    with db.connect() as con:
        bank = get_bank(con, public_id, user)
        require_owner(bank["user_id"], user)
        row = con.execute(
            "SELECT * FROM bank_questions WHERE public_id=? AND bank_id=?",
            (question_id, bank["id"]),
        ).fetchone()
        if not row:
            raise NotFound("题目不存在")
        fp = fingerprint(form.question)
        if fp != row["fingerprint"] and con.execute(
            "SELECT 1 FROM bank_questions WHERE bank_id=? AND fingerprint=? AND id!=?",
            (bank["id"], fp, row["id"]),
        ).fetchone():
            raise Conflict("修改后的题干与题库中已有题目重复")
        version = bank["version"] + 1
        con.execute(
            "UPDATE bank_questions SET bank_version=?, category=?, topic=?, question=?, "
            "point_key=?, dimension=?, difficulty=?, intent=?, criteria=?, alternatives=?, "
            "source_ids=?, expected_knowledge=?, estimated_time=?, tags=?, fingerprint=?, "
            "updated_at=? WHERE id=?",
            (
                version,
                form.category,
                form.topic,
                form.question,
                form.point_key,
                form.dimension,
                form.difficulty,
                form.intent,
                encode(form.criteria),
                encode(form.alternatives) if form.alternatives is not None else None,
                encode(form.source_ids),
                form.expected_knowledge,
                form.estimated_time,
                encode(form.tags),
                fp,
                now(),
                row["id"],
            ),
        )
        con.execute(
            "UPDATE question_banks SET version=?, updated_at=? WHERE id=?",
            (version, now(), bank["id"]),
        )
        updated = con.execute(
            "SELECT * FROM bank_questions WHERE id=?", (row["id"],)
        ).fetchone()
    return question_dict(updated)


@router.delete("/{public_id}/questions/{question_id}")
def remove_question(public_id: str, question_id: str, user: dict = Depends(get_current_user)):
    """软删除：题目 active=0，历史保留。"""
    with db.connect() as con:
        bank = get_bank(con, public_id, user)
        require_owner(bank["user_id"], user)
        result = con.execute(
            "UPDATE bank_questions SET active=0, updated_at=? WHERE public_id=? AND bank_id=?",
            (now(), question_id, bank["id"]),
        )
        if not result.rowcount:
            raise NotFound("题目不存在")
    return {"deactivated": True}


def find_questions(con, user_id, module, limit=5, max_difficulty=None, asked=()):
    """题库检索服务函数（供面试出题模块进程内调用，非 HTTP）。"""
    sql = (
        "SELECT q.*, b.name AS bank_name FROM bank_questions q "
        "JOIN question_banks b ON b.id=q.bank_id "
        "WHERE (b.user_id=? OR (b.user_id='local' AND b.public_id IN ('PREPMATE-ENG','PREPMATE-COMP'))) "
        "AND b.status='active' AND q.active=1 AND q.module=?"
    )
    params: list = [user_id, module]
    if max_difficulty is not None:
        sql += " AND q.difficulty<=?"
        params.append(max_difficulty)
    if asked:
        sql += " AND q.question NOT IN (" + ",".join("?" for _ in asked) + ")"
        params.extend(asked)
    sql += " ORDER BY (b.user_id='local'), q.id LIMIT ?"
    params.append(limit)
    return con.execute(sql, params).fetchall()


@router.get("/questions/search")
def search_questions(
    module: str | None = Query(None),
    difficulty: int | None = Query(None, ge=1, le=5),
    category: str | None = Query(None, max_length=100),
    q: str | None = Query(None, max_length=200),
    limit: int = Query(20, ge=1, le=100),
    user: dict = Depends(get_current_user),
):
    """跨题库检索（面试出题模块统一入口）：按模块/难度/分类/关键词过滤。"""
    if module is not None and module not in BANK_MODULES:
        raise InvalidInput("module 只能是专业知识、英语面试或综合素质")
    with db.connect() as con:
        sql = (
            "SELECT q.*, b.name AS bank_name FROM bank_questions q "
            "JOIN question_banks b ON b.id=q.bank_id "
            "WHERE b.user_id=? AND b.status='active' AND q.active=1"
        )
        params: list = [user["id"]]
        if module:
            sql += " AND q.module=?"
            params.append(module)
        if difficulty is not None:
            sql += " AND q.difficulty=?"
            params.append(difficulty)
        if category:
            sql += " AND q.category=?"
            params.append(category)
        if q:
            sql += " AND (q.question LIKE ? OR q.topic LIKE ? OR q.intent LIKE ?)"
            like = f"%{q}%"
            params.extend([like, like, like])
        sql += " ORDER BY q.id LIMIT ?"
        params.append(limit)
        rows = con.execute(sql, params).fetchall()
    return [question_dict(r) for r in rows]
