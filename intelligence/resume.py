"""P20 简历与个人画像解析服务。

- 简历文本取自用户上传的 resume 类型材料（复用材料服务，kind=resume，各项目最新版本）；
- P20 输出（画像 + 待确认项 + 疑问）整体存入 profiles.resume_profile，
  版本递增并保留历史快照（profiles.resume_history），避免覆盖用户已确认信息；
- 用户可通过 PUT /v1/me/profile 修改画像（版本 +1、历史保留）；
- 画像供专业知识/英语/综合素质出题模块调用（resume 字段随 profile 传入）。
"""

import hashlib
import json
import llm
from datetime import UTC, datetime

from fastapi import APIRouter, Depends

import db
import prompts
from auth import get_current_user
from errors import ExternalServiceError, InvalidInput
from interview import _project_sources

router = APIRouter(prefix="/v1/me", tags=["resume"])


def now():
    return datetime.now(UTC).isoformat()


def _resume_text(con, user_id) -> str:
    rows = con.execute(
        "SELECT m.* FROM project_materials m "
        "JOIN (SELECT document_id, max(version) AS mv FROM project_materials "
        "      WHERE user_id=? AND kind='resume' GROUP BY document_id) latest "
        "ON latest.document_id=m.document_id AND latest.mv=m.version",
        (user_id,),
    ).fetchall()
    parts = []
    for row in rows:
        for block in json.loads(row["blocks"]):
            parts.append(block["text"])
    return "\n".join(parts)


def _project_sources_of_user(con, user_id) -> list[dict]:
    """项目资料（用于 P20 证据交叉关联）。"""
    sources = []
    for project in con.execute(
        "SELECT id, public_id, name, profile FROM projects WHERE user_id=?",
        (user_id,),
    ).fetchall():
        sources.append(
            {
                "source_id": f"project:{project['public_id']}",
                "kind": "project_profile",
                "filename": project["name"],
                "locator": "项目档案",
                "text": json.dumps(json.loads(project["profile"]), ensure_ascii=False)
                if project["profile"]
                else project["name"],
            }
        )
        sources.extend(_project_sources(con, project["id"]))
    return sources


@router.post("/profile/resume")
async def build_resume_profile(user: dict = Depends(get_current_user)):
    """P20：解析简历与项目资料，生成/更新个人画像（结果交用户核对）。"""
    with db.connect() as con:
        resume_text = _resume_text(con, user["id"])
        if not resume_text.strip():
            raise InvalidInput("请先上传简历材料（资料类型 resume）")
        row = con.execute(
            "SELECT resume_profile, resume_version, resume_history FROM profiles WHERE user_id=?",
            (user["id"],),
        ).fetchone()
        old_profile = json.loads(row["resume_profile"]) if row and row["resume_profile"] else None
        sources = _project_sources_of_user(con, user["id"])
        settings = llm.settings()
        signature = hashlib.sha256(json.dumps([
            resume_text, sources, prompts.get("P20").version,
            settings.model if settings else None, settings.endpoint if settings else None,
        ], ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        history = []
        if row and row["resume_history"]:
            try:
                history = json.loads(row["resume_history"])
            except json.JSONDecodeError:
                history = []
        if history and history[-1].get("signature") == signature and history[-1]["profile"] == old_profile:
            return dict(version=row["resume_version"], prompt_version=history[-1]["prompt_version"],
                        **{k: old_profile[k] for k in ("profile", "uncertain", "questions")})
        try:
            outcome = await prompts.call(
                "P20",
                {"resume_text": resume_text, "old_profile": old_profile, "sources": sources},
            )
        except prompts.PromptError as err:
            raise ExternalServiceError(str(err)) from None
        payload = outcome.data.model_dump(mode="json")
        version = (row["resume_version"] if row else 0) + 1
        history.append({"version": version, "signature": signature, "prompt_version": outcome.version, "created_at": now(), "profile": payload})
        history = history[-20:]  # 保留最近 20 个历史版本
        ts = now()
        con.execute(
            "INSERT INTO profiles(user_id, resume_profile, resume_version, resume_history, "
            "created_at, updated_at) VALUES (?,?,?,?,?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET resume_profile=excluded.resume_profile, "
            "resume_version=excluded.resume_version, resume_history=excluded.resume_history, "
            "updated_at=excluded.updated_at",
            (
                user["id"],
                json.dumps(payload, ensure_ascii=False),
                version,
                json.dumps(history, ensure_ascii=False),
                ts,
                ts,
            ),
        )
    return {
        "version": version,
        "profile": payload["profile"],
        "uncertain": payload["uncertain"],
        "questions": payload["questions"],
        "prompt_version": outcome.version,
    }
