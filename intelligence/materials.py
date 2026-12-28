"""项目材料服务：简历/报告/论文/笔记的上传解析、版本管理与删除。

- 复用 intake.parse（PDF/DOCX/PPTX/TXT/粘贴文本），解析为带定位的片段后仅片段入库，
  原始文件不复制（与 01 现有策略一致，原件由用户自留）；
- document_id 由 (kind, project, filename) 指纹派生；同一文档重复导入相同内容 → duplicate，
  内容变化 → 新版本；发布/回查按 source_id（"{材料行id}:{片段序号}"）定位原片段；
- 全部接口要求登录，且只能操作本人项目的材料。
"""

import json
import re
from datetime import UTC, datetime
from hashlib import sha256
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, Response, UploadFile
from pydantic import BaseModel, Field, HttpUrl, ValidationError

import db
import intake
from auth import get_current_user, owned_or_none, require_owner
from errors import Conflict, InvalidInput, NotFound
from projects import get_project

router = APIRouter(prefix="/v1", tags=["materials"])

MATERIAL_KINDS = ("resume", "report", "paper", "note")
MAX_BYTES = intake.MAX_BYTES


def now():
    return datetime.now(UTC).isoformat()


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


class MaterialMetadata(BaseModel):
    kind: Literal["resume", "report", "paper", "note"]
    filename: str = Field(min_length=1, max_length=250)
    url: HttpUrl | None = None
    published_at: str | None = None

    @classmethod
    def from_json(cls, raw: str):
        try:
            meta = cls.model_validate_json(raw)
        except ValidationError as err:
            item = err.errors()[0]
            raise InvalidInput(f"请核对 {'.'.join(map(str, item['loc']))}：{item['msg']}") from err
        return meta.model_dump(mode="json", exclude_none=True)


def material_dict(row, with_blocks=True):
    data = dict(row)
    if with_blocks:
        data["blocks"] = json.loads(data["blocks"])
        data["sources"] = [
            {
                "source_id": f"{row['id']}:{i}",
                "document_id": row["document_id"],
                "version": row["version"],
                "kind": row["kind"],
                "filename": row["filename"],
                "locator": block["locator"],
                "text": block["text"],
                "url": row["url"],
                "published_at": row["published_at"],
            }
            for i, block in enumerate(data["blocks"])
        ]
    return data


@router.post("/projects/{public_id}/materials")
def upload_material(
    public_id: str,
    response: Response,
    metadata: Annotated[str, Form()],
    text: Annotated[str, Form()] = "",
    file: Annotated[UploadFile | None, File()] = None,
    user: dict = Depends(get_current_user),
):
    meta = MaterialMetadata.from_json(metadata)
    if (file is not None) == bool(text.strip()):
        raise InvalidInput("请只选一种材料：上传文件或粘贴原文")
    with db.connect() as con:
        project = get_project(con, public_id, user)
        require_owner(project["user_id"], user)
        if project["status"] == "archived":
            raise Conflict("项目已归档，请先恢复项目")
        try:
            blocks = (
                intake.parse(file.filename or "", file.file.read(MAX_BYTES + 1))
                if file
                else intake.parse("manual.txt", text.encode("utf-8"))
            )
        except ValueError as err:
            raise InvalidInput(str(err)) from err
        doc_key = encode([meta["kind"], project["id"], meta["filename"]])
        document_id = sha256(doc_key.encode()).hexdigest()[:24]
        fingerprint = sha256(encode([meta, blocks]).encode()).hexdigest()
        # 整个上传在 db.connect() 的连接事务内执行（原子提交），无需另行 BEGIN。
        last = con.execute(
            "SELECT * FROM project_materials WHERE document_id=? ORDER BY version DESC LIMIT 1",
            (document_id,),
        ).fetchone()
        if last and last["fingerprint"] == fingerprint:
            return {**material_dict(last), "duplicate": True}
        version = last["version"] + 1 if last else 1
        con.execute(
            "INSERT INTO project_materials(user_id, project_id, document_id, version, kind, "
            "filename, url, published_at, blocks, fingerprint, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                user["id"],
                project["id"],
                document_id,
                version,
                meta["kind"],
                meta["filename"],
                str(meta["url"]) if meta.get("url") else None,
                meta.get("published_at"),
                encode(blocks),
                fingerprint,
                now(),
            ),
        )
        row = con.execute(
            "SELECT * FROM project_materials WHERE document_id=? AND version=?",
            (document_id, version),
        ).fetchone()
    response.status_code = 201
    return material_dict(row)


@router.get("/projects/{public_id}/materials")
def list_materials(public_id: str, user: dict = Depends(get_current_user)):
    with db.connect() as con:
        project = get_project(con, public_id, user)
        rows = con.execute(
            "SELECT m.id, m.document_id, m.version, m.kind, m.filename, m.url, "
            "m.published_at, m.created_at, "
            "(SELECT count(*) FROM project_materials WHERE document_id=m.document_id) AS doc_versions, "
            "json_array_length(m.blocks) AS block_count "
            "FROM project_materials m WHERE m.project_id=? ORDER BY m.id DESC LIMIT 200",
            (project["id"],),
        ).fetchall()
    return [dict(r) for r in rows]


@router.get("/materials/{material_id}")
def material_detail(material_id: int, user: dict = Depends(get_current_user)):
    with db.connect() as con:
        row = owned_or_none(
            con,
            "SELECT * FROM project_materials WHERE id=?",
            (material_id,),
            user,
            "user_id",
        )
        return material_dict(row)


@router.delete("/materials/{material_id}")
def remove_material(material_id: int, user: dict = Depends(get_current_user)):
    with db.connect() as con:
        row = owned_or_none(
            con,
            "SELECT * FROM project_materials WHERE id=?",
            (material_id,),
            user,
            "user_id",
        )
        require_owner(row["user_id"], user)
        con.execute("DELETE FROM project_materials WHERE id=?", (material_id,))
    return {"deleted": True}
