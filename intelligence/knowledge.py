"""专业知识 RAG 知识库（总任务书阶段 5）：多源资料管理、预处理、切片、进程内检索。

- 复用 intake.parse（PDF/DOCX/PPTX/TXT）做文档预处理（解析/清洗/结构定位），
  仅片段入库、原始文件不复制（与 01、材料服务同一策略）；
- 切片：按配置 chunk_size/overlap 在解析片段内切分，保留来源元数据
  （document_id/version/kind/filename/section_path/page/slide/chunk_index/text）；
- 检索：进程内关键词检索（复用信息情报中心的中文二元组+精确短语打分能力）。
  Embedding/向量检索按 D3 决策后置，后续按实际效果决定是否引入（本模块接口已预留检索抽象）；
- 版本：同一文档仅最新版本参与检索（避免旧版本重复命中）；删除文档同步删除索引（级联）；
- 隔离：个人集合仅本人可见；is_public 集合（公开教材/论文/政策等）对全体用户共享；
- 检索结果可溯源：每条命中带 source_id/document_id/version/kind/locator/text。
"""

import json
import re
import uuid
from datetime import UTC, datetime
from hashlib import sha256
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Response, UploadFile
from pydantic import BaseModel, Field

import app_config
import db
import intake
from auth import get_current_user, owned_or_none, require_owner
from errors import Conflict, InvalidInput, NotFound

router = APIRouter(prefix="/v1/knowledge", tags=["knowledge"])

DOC_KINDS = ("textbook", "course", "paper", "research", "competition", "policy", "personal")


def now():
    return datetime.now(UTC).isoformat()


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _alloc(prefix):
    return prefix + uuid.uuid4().hex[:8]


def _chunks_of_block(block):
    """按配置尺寸与重叠在片段内切片；保留 section_path（定位）与页码/幻灯片号。"""
    text = block["text"]
    size = app_config.KNOWLEDGE_CHUNK_SIZE
    overlap = app_config.KNOWLEDGE_CHUNK_OVERLAP
    if len(text) <= size:
        return [text]
    chunks, start = [], 0
    while start < len(text):
        chunks.append(text[start : start + size])
        if start + size >= len(text):
            break
        start += size - overlap
    return chunks


def _locator_meta(locator: str):
    page = slide = None
    m = re.search(r"第\s*(\d+)\s*页", locator)
    if m:
        if "PDF" in locator:
            page = m.group(1)
        elif "PPTX" in locator:
            slide = m.group(1)
    return page, slide


def _chunk_rows(document_row_id, version, blocks):
    rows = []
    for block in blocks:
        page, slide = _locator_meta(block["locator"])
        for i, text in enumerate(_chunks_of_block(block), 1):
            rows.append(
                {
                    "document_row_id": document_row_id,
                    "version": version,
                    "chunk_index": len(rows) + 1,
                    "section_path": block["locator"],
                    "page": page,
                    "slide": slide,
                    "text": text,
                    "created_at": now(),
                }
            )
    return rows


class SetCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(None, max_length=500)
    is_public: bool = False


class SetUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=100)
    description: str | None = Field(None, max_length=500)
    is_public: bool | None = None


class DocMeta(BaseModel):
    kind: str
    filename: str = Field(min_length=1, max_length=250)
    url: str | None = None
    published_at: str | None = None


class SearchForm(BaseModel):
    query: str = Field("", max_length=500)
    set_ids: list[str] = Field(default_factory=list)
    kinds: list[str] = Field(default_factory=list)
    limit: int = Field(app_config.KNOWLEDGE_SEARCH_LIMIT, ge=1, le=50)


def get_set(con, public_id, user, for_write=False):
    row = con.execute(
        "SELECT * FROM knowledge_sets WHERE public_id=?", (public_id,)
    ).fetchone()
    if not row:
        raise NotFound("资料集合不存在")
    if row["user_id"] != user["id"]:
        if for_write or not row["is_public"]:
            raise NotFound("资料集合不存在")  # 不泄露存在性
    return row


# ---------------------------------------------------------------- 资料集合

@router.post("/sets", status_code=201)
def create_set(form: SetCreate, user: dict = Depends(get_current_user)):
    ts = now()
    with db.connect() as con:
        if con.execute(
            "SELECT 1 FROM knowledge_sets WHERE user_id=? AND name=?",
            (user["id"], form.name),
        ).fetchone():
            raise Conflict("同名资料集合已存在")
        public_id = _alloc("KS")
        con.execute(
            "INSERT INTO knowledge_sets(public_id, user_id, name, description, is_public, "
            "created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
            (public_id, user["id"], form.name, form.description, 1 if form.is_public else 0, ts, ts),
        )
        return dict(get_set(con, public_id, user))


@router.get("/sets")
def list_sets(user: dict = Depends(get_current_user)):
    with db.connect() as con:
        rows = con.execute(
            "SELECT * FROM knowledge_sets WHERE user_id=? OR is_public=1 ORDER BY id",
            (user["id"],),
        ).fetchall()
    return [dict(r) for r in rows]


@router.put("/sets/{public_id}")
def update_set(public_id: str, form: SetUpdate, user: dict = Depends(get_current_user)):
    with db.connect() as con:
        row = get_set(con, public_id, user, for_write=True)
        require_owner(row["user_id"], user)
        con.execute(
            "UPDATE knowledge_sets SET name=COALESCE(?,name), description=COALESCE(?,description), "
            "is_public=COALESCE(?,is_public), updated_at=? WHERE id=?",
            (form.name, form.description, None if form.is_public is None else (1 if form.is_public else 0), now(), row["id"]),
        )
        return dict(get_set(con, public_id, user))


@router.delete("/sets/{public_id}")
def remove_set(public_id: str, user: dict = Depends(get_current_user)):
    with db.connect() as con:
        row = get_set(con, public_id, user, for_write=True)
        require_owner(row["user_id"], user)
        con.execute("DELETE FROM knowledge_sets WHERE id=?", (row["id"],))
    return {"deleted": True}


# ---------------------------------------------------------------- 文档上传/解析/切片

@router.post("/sets/{public_id}/documents")
def upload_document(
    public_id: str,
    response: Response,
    metadata: Annotated[str, Form()],
    text: Annotated[str, Form()] = "",
    file: Annotated[UploadFile | None, File()] = None,
    user: dict = Depends(get_current_user),
):
    try:
        meta = DocMeta.model_validate_json(metadata).model_dump(mode="json", exclude_none=True)
    except Exception as err:
        raise InvalidInput("请核对资料类型、标题与来源链接格式") from err
    if meta["kind"] not in DOC_KINDS:
        raise InvalidInput("kind 只能是 textbook、course、paper、research、competition、policy 或 personal")
    if (file is not None) == bool(text.strip()):
        raise InvalidInput("请只选一种：上传文件或粘贴原文")
    with db.connect() as con:
        kset = get_set(con, public_id, user, for_write=True)
        require_owner(kset["user_id"], user)
        try:
            blocks = (
                intake.parse(file.filename or "", file.file.read(intake.MAX_BYTES + 1))
                if file
                else intake.parse("manual.txt", text.encode("utf-8"))
            )
        except ValueError as err:
            raise InvalidInput(str(err)) from err
        doc_key = encode([meta["kind"], kset["id"], meta["filename"]])
        document_id = sha256(doc_key.encode()).hexdigest()[:24]
        fingerprint = sha256(encode([meta, blocks]).encode()).hexdigest()
        last = con.execute(
            "SELECT * FROM knowledge_documents WHERE document_id=? ORDER BY version DESC LIMIT 1",
            (document_id,),
        ).fetchone()
        if last and last["fingerprint"] == fingerprint:
            return {**_document_view(con, last), "duplicate": True}
        version = last["version"] + 1 if last else 1
        public_id_doc = _alloc("KD")
        con.execute(
            "INSERT INTO knowledge_documents(public_id, user_id, set_id, document_id, version, "
            "kind, filename, url, published_at, blocks, fingerprint, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                public_id_doc,
                user["id"],
                kset["id"],
                document_id,
                version,
                meta["kind"],
                meta["filename"],
                meta.get("url"),
                meta.get("published_at"),
                encode(blocks),
                fingerprint,
                now(),
            ),
        )
        row = con.execute(
            "SELECT * FROM knowledge_documents WHERE public_id=?", (public_id_doc,)
        ).fetchone()
        for chunk in _chunk_rows(row["id"], version, blocks):
            con.execute(
                "INSERT INTO knowledge_chunks(document_row_id, version, chunk_index, "
                "section_path, page, slide, text, created_at) VALUES (?,?,?,?,?,?,?,?)",
                (
                    chunk["document_row_id"],
                    chunk["version"],
                    chunk["chunk_index"],
                    chunk["section_path"],
                    chunk["page"],
                    chunk["slide"],
                    chunk["text"],
                    chunk["created_at"],
                ),
            )
        response.status_code = 201
        return _document_view(con, row)


def _document_view(con, row):
    view = dict(row)
    view.pop("fingerprint", None)
    view["blocks"] = json.loads(view["blocks"])
    counts = con.execute(
        "SELECT count(*) FROM knowledge_chunks WHERE document_row_id=?", (row["id"],)
    ).fetchone()[0]
    view["chunk_count"] = counts
    return view


@router.get("/sets/{public_id}/documents")
def list_documents(public_id: str, user: dict = Depends(get_current_user)):
    with db.connect() as con:
        kset = get_set(con, public_id, user)
        rows = con.execute(
            "SELECT d.id, d.public_id, d.document_id, d.version, d.kind, d.filename, d.url, "
            "d.published_at, d.created_at, "
            "(SELECT count(*) FROM knowledge_chunks c WHERE c.document_row_id=d.id) AS chunk_count "
            "FROM knowledge_documents d WHERE d.set_id=? ORDER BY d.id DESC LIMIT 200",
            (kset["id"],),
        ).fetchall()
    return [dict(r) for r in rows]


@router.get("/documents/{doc_id}")
def document_detail(doc_id: str, user: dict = Depends(get_current_user)):
    with db.connect() as con:
        row = con.execute(
            "SELECT d.*, s.public_id AS set_public_id, s.user_id AS set_owner FROM "
            "knowledge_documents d JOIN knowledge_sets s ON s.id=d.set_id "
            "WHERE d.public_id=?", (doc_id,)
        ).fetchone()
        if not row or (row["set_owner"] != user["id"] and not row["is_public"]):
            raise NotFound("文档不存在")
        return _document_view(con, row)


@router.delete("/documents/{doc_id}")
def remove_document(doc_id: str, user: dict = Depends(get_current_user)):
    with db.connect() as con:
        row = con.execute(
            "SELECT * FROM knowledge_documents WHERE public_id=?", (doc_id,)
        ).fetchone()
        if not row or row["user_id"] != user["id"]:
            raise NotFound("文档不存在")
        con.execute("DELETE FROM knowledge_documents WHERE id=?", (row["id"],))  # 级联删除索引
    return {"deleted": True}


# ---------------------------------------------------------------- 进程内检索

def _score_tokens(query: str):
    words = re.findall(r"[a-z0-9]+|[㐀-鿿]+", query.lower())
    tokens = {
        t
        for w in words
        for t in ([w] if w.isascii() or len(w) < 3 else [w[j : j + 2] for j in range(len(w) - 1)])
    }
    return tokens, query.lower()


def search_service(con, user_id, query="", set_ids=None, kinds=None, limit=None):
    """知识库检索（进程内关键词检索；供出题模块直调，非 HTTP）。"""
    tokens, phrase = _score_tokens(query)
    visible = (
        "user_id=? OR is_public=1",
        [user_id],
    )
    sql = (
        "SELECT c.*, d.public_id AS document_public_id, d.document_id, d.version AS doc_version, "
        "d.kind, d.filename, s.public_id AS set_public_id, s.name AS set_name, "
        "s.is_public AS set_is_public FROM knowledge_chunks c "
        "JOIN knowledge_documents d ON d.id=c.document_row_id "
        "JOIN knowledge_sets s ON s.id=d.set_id "
        f"WHERE (s.user_id=? OR s.is_public=1) "
        "AND c.version=(SELECT max(c2.version) FROM knowledge_chunks c2 "
        "  JOIN knowledge_documents d2 ON d2.id=c2.document_row_id WHERE d2.document_id=d.document_id) "
    )
    params = list(visible[1])
    if set_ids:
        sql += " AND s.public_id IN (" + ",".join("?" for _ in set_ids) + ")"
        params.extend(set_ids)
    if kinds:
        sql += " AND d.kind IN (" + ",".join("?" for _ in kinds) + ")"
        params.extend(kinds)
    rows = con.execute(sql, params).fetchall()
    scored = []
    for r in rows:
        text = r["text"].lower()
        score = sum(t in text for t in tokens) + 5 * bool(phrase and phrase in text)
        if score or not query:
            scored.append((score, r))
    scored.sort(key=lambda x: (-x[0], x[1]["id"]))
    limit = limit or app_config.KNOWLEDGE_SEARCH_LIMIT
    results = []
    for score, r in scored[:limit]:
        results.append(
            {
                "source_id": f"kdoc:{r['document_row_id']}:{r['chunk_index']}",
                "document_id": r["document_id"],
                "document_public_id": r["document_public_id"],
                "version": r["doc_version"],
                "kind": r["kind"],
                "filename": r["filename"],
                "set_id": r["set_public_id"],
                "set_name": r["set_name"],
                "is_public": bool(r["set_is_public"]),
                "locator": r["section_path"] or "正文",
                "page": r["page"],
                "slide": r["slide"],
                "text": r["text"],
                "relevance_score": score,
            }
        )
    return results


@router.post("/search")
def search(form: SearchForm, user: dict = Depends(get_current_user)):
    if any(k not in DOC_KINDS for k in form.kinds):
        raise InvalidInput("kinds 包含未知资料类型")
    with db.connect() as con:
        results = search_service(
            con, user["id"], form.query, form.set_ids or None, form.kinds or None, form.limit
        )
    return {"sources": results, "empty": not results}
