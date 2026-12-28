"""项目服务：项目 CRUD（最小集）。科研面试场次与项目材料均挂靠项目。

- public_id 由后端分配（"P" + 随机），模型返回的临时编号不得直接入库；
- 删除项目级联删除材料与考点；场次 project_id 置空保留历史。
"""

import json
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

import db
from auth import get_current_user, owned_or_none, require_owner
from errors import Conflict, InvalidInput, NotFound

router = APIRouter(prefix="/v1/projects", tags=["projects"])


def now():
    return datetime.now(UTC).isoformat()


def allocate_public_id():
    return "P" + uuid.uuid4().hex[:10]


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class ProjectUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)
    status: str | None = None
    confirmed_facts: list | None = None


def get_project(con, public_id, user):
    return owned_or_none(
        con, "SELECT * FROM projects WHERE public_id=?", (public_id,), user, "user_id"
    )


def project_dict(row):
    data = dict(row)
    for field in ("profile", "confirmed_facts"):
        if data.get(field):
            try:
                data[field] = json.loads(data[field])
            except json.JSONDecodeError:
                pass
    return data


@router.post("", status_code=201)
def create_project(form: ProjectCreate, user: dict = Depends(get_current_user)):
    ts = now()
    with db.connect() as con:
        for _ in range(5):
            public_id = allocate_public_id()
            if not con.execute(
                "SELECT 1 FROM projects WHERE public_id=?", (public_id,)
            ).fetchone():
                break
        con.execute(
            "INSERT INTO projects(public_id, user_id, name, status, created_at, updated_at) "
            "VALUES (?,?,?,'draft',?,?)",
            (public_id, user["id"], form.name, ts, ts),
        )
        row = get_project(con, public_id, user)
    return project_dict(row)


@router.get("")
def list_projects(user: dict = Depends(get_current_user)):
    with db.connect() as con:
        rows = con.execute(
            "SELECT * FROM projects WHERE user_id=? ORDER BY updated_at DESC LIMIT 100",
            (user["id"],),
        ).fetchall()
    return [project_dict(r) for r in rows]


@router.get("/{public_id}")
def project_detail(public_id: str, user: dict = Depends(get_current_user)):
    with db.connect() as con:
        return project_dict(get_project(con, public_id, user))


@router.put("/{public_id}")
def update_project(
    public_id: str, form: ProjectUpdate, user: dict = Depends(get_current_user)
):
    with db.connect() as con:
        row = get_project(con, public_id, user)
        require_owner(row["user_id"], user)
        if form.status is not None and form.status not in ("draft", "confirmed", "archived"):
            raise InvalidInput("项目状态只能是 draft、confirmed 或 archived")
        con.execute(
            "UPDATE projects SET name=COALESCE(?,name), status=COALESCE(?,status), "
            "confirmed_facts=COALESCE(?,confirmed_facts), updated_at=? WHERE id=?",
            (
                form.name,
                form.status,
                json.dumps(form.confirmed_facts, ensure_ascii=False) if form.confirmed_facts is not None else None,
                now(),
                row["id"],
            ),
        )
        return project_dict(get_project(con, public_id, user))


@router.delete("/{public_id}")
def remove_project(public_id: str, user: dict = Depends(get_current_user)):
    with db.connect() as con:
        row = get_project(con, public_id, user)
        require_owner(row["user_id"], user)
        con.execute("DELETE FROM projects WHERE id=?", (row["id"],))
    return {"deleted": True}
