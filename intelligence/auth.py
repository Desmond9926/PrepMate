"""多用户认证：stdlib scrypt 密码哈希、PyJWT 令牌、注册/登录/身份提取与归属校验。

规则：
- 密码哈希格式自描述：scrypt$N$r$p$盐(base64)$哈希(base64)，常量时间比较；
- 系统账号 local（role=system）不可登录、不可注册同名，密码哈希为空；
- 越权访问：GET 用 NotFound（不泄露存在性），写/删用 Forbidden。
"""

import base64
import hashlib
import hmac
import json
import re
import secrets
import uuid
from datetime import UTC, datetime, timedelta

import jwt as pyjwt
from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, Field, model_validator

import app_config
import db
import account_settings
from errors import Conflict, Forbidden, NotFound, Unauthorized

router = APIRouter(prefix="/v1/auth", tags=["auth"])

USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_]{3,32}$")
RESERVED_USERNAMES = {"local"}


class RegisterForm(BaseModel):
    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=8, max_length=128)

    @model_validator(mode="after")
    def check_username(self):
        if not USERNAME_PATTERN.fullmatch(self.username):
            raise ValueError("用户名需为 3–32 位字母、数字或下划线")
        if self.username in RESERVED_USERNAMES:
            raise ValueError("该用户名为系统保留名称，不可使用")
        return self


class LoginForm(BaseModel):
    username: str = Field(min_length=1, max_length=32)
    password: str = Field(min_length=1, max_length=128)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=app_config.SCRYPT_N,
        r=app_config.SCRYPT_R,
        p=app_config.SCRYPT_P,
    )
    return "scrypt${}${}${}${}${}".format(
        app_config.SCRYPT_N,
        app_config.SCRYPT_R,
        app_config.SCRYPT_P,
        base64.b64encode(salt).decode("ascii"),
        base64.b64encode(dk).decode("ascii"),
    )


def verify_password(password: str, stored: str | None) -> bool:
    if not stored:
        return False
    try:
        _, n, r, p, salt_b64, hash_b64 = stored.split("$")
        n, r, p = int(n), int(r), int(p)
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(hash_b64)
    except (ValueError, TypeError):
        return False
    try:
        dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p)
    except ValueError:
        return False
    return hmac.compare_digest(dk, expected)


def create_token(user: dict, ttl_hours: float | None = None) -> str:
    now = datetime.now(UTC)
    ttl = ttl_hours if ttl_hours is not None else app_config.token_ttl_hours()
    payload = {
        "sub": user["id"],
        "role": user["role"],
        "iat": now,
        "exp": now + timedelta(hours=ttl),
    }
    return pyjwt.encode(payload, app_config.jwt_secret(), algorithm="HS256")


def decode_token(token: str) -> dict:
    try:
        return pyjwt.decode(
            token, app_config.jwt_secret(), algorithms=["HS256"],
            options={"require": ["sub", "exp"]},
        )
    except pyjwt.ExpiredSignatureError:
        raise Unauthorized("登录已过期，请重新登录") from None
    except pyjwt.InvalidTokenError:
        raise Unauthorized("登录凭证无效，请重新登录") from None


def _authenticated_user(authorization: str = Header(default="")) -> dict:
    if not authorization.startswith("Bearer "):
        raise Unauthorized("请先登录")
    payload = decode_token(authorization[7:].strip())
    user_id = payload.get("sub")
    if not isinstance(user_id, str):
        raise Unauthorized("登录凭证无效，请重新登录")
    with db.connect() as con:
        row = con.execute(
            "SELECT id, username, role FROM users WHERE id=?", (user_id,)
        ).fetchone()
    if not row:
        raise Unauthorized("账号不存在或已被移除")
    return {"id": row["id"], "username": row["username"], "role": row["role"]}


async def get_current_user(user: dict = Depends(_authenticated_user)):
    # Bind before FastAPI dispatches sync endpoints to its worker threads.
    token = account_settings.owner.set(None if user["role"] == "admin" else user["id"])
    try:
        yield user
    finally:
        account_settings.owner.reset(token)


def require_owner(owner_id: str, user: dict) -> None:
    """写/删类接口的归属校验：非本人且非管理员一律拒绝。"""
    if user["id"] == owner_id or user["role"] == "admin":
        return
    raise Forbidden("无权操作其他用户的数据")


def require_admin(user: dict) -> None:
    """管理员权限校验：公共资料维护与模型/语音/搜索配置管理仅限 admin。"""
    if user["role"] != "admin":
        raise Forbidden("该操作需要管理员权限")


def promote_admin(con, username: str) -> dict:
    """把既有账号提升为管理员（供运维脚本与测试使用）。

    - 只提升已注册账号，不创建账号、不设置或修改密码；
    - 系统账号 local 不可提升（不可登录，提升无意义且危险）；
    - 不存在"注册即管理员"路径，管理员初始化只经本函数（脚本调用）。
    """
    row = con.execute(
        "SELECT id, username, role FROM users WHERE username=?", (username,)
    ).fetchone()
    if not row:
        raise NotFound("账号不存在")
    if row["role"] == "system":
        raise Forbidden("系统账号不可提升为管理员")
    con.execute("UPDATE users SET role='admin' WHERE id=?", (row["id"],))
    return {"id": row["id"], "username": row["username"], "role": "admin"}


def owned_or_none(con, sql, params, user: dict, owner_column: str):
    """GET 类接口：资源不存在或不属于当前用户时统一返回 NotFound（不泄露存在性）。管理员可跨用户读取。"""
    row = con.execute(sql, params).fetchone()
    if not row:
        raise NotFound("资源不存在")
    if (
        owner_column is not None
        and row[owner_column] != user["id"]
        and user["role"] != "admin"
    ):
        raise NotFound("资源不存在")
    return row


@router.post("/register", status_code=201)
def register(form: RegisterForm):
    with db.connect() as con:
        if con.execute(
            "SELECT id FROM users WHERE username=?", (form.username,)
        ).fetchone():
            raise Conflict("该用户名已被注册")
        user_id = uuid.uuid4().hex
        created = datetime.now(UTC).isoformat()
        con.execute(
            "INSERT INTO users(id, username, password_hash, role, created_at) VALUES (?,?,?,?,?)",
            (user_id, form.username, hash_password(form.password), "student", created),
        )
    return {"id": user_id, "username": form.username, "role": "student", "created_at": created}


@router.post("/login")
def login(form: LoginForm):
    with db.connect() as con:
        row = con.execute(
            "SELECT id, username, password_hash, role, created_at FROM users WHERE username=?",
            (form.username,),
        ).fetchone()
    if not row or not verify_password(form.password, row["password_hash"]):
        raise Unauthorized("用户名或密码不正确")
    user = {"id": row["id"], "username": row["username"], "role": row["role"]}
    return {
        "token": create_token(user),
        "token_type": "bearer",
        "expires_at": (datetime.now(UTC) + timedelta(hours=app_config.token_ttl_hours())).isoformat(),
        "user": user,
    }


@router.get("/me")
def me(user: dict = Depends(get_current_user)):
    with db.connect() as con:
        row = con.execute(
            "SELECT created_at FROM users WHERE id=?", (user["id"],)
        ).fetchone()
    return {**user, "created_at": row["created_at"] if row else None}


class ProfileForm(BaseModel):
    target: dict | None = None
    interview_date: str | None = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    daily_budget: int | None = Field(None, ge=0, le=1440)
    resume_profile: dict | None = None


me_router = APIRouter(prefix="/v1/me", tags=["profile"])


def _resume_view(row) -> dict:
    resume_profile = None
    if row["resume_profile"]:
        try:
            resume_profile = json.loads(row["resume_profile"])
        except json.JSONDecodeError:
            resume_profile = None
    return {
        "resume_profile": resume_profile,
        "resume_version": row["resume_version"],
    }


@me_router.get("/profile")
def get_profile(user: dict = Depends(get_current_user)):
    """用户档案：目标、面试日期、每日可用分钟数与简历画像（跨模块规范接口 1）。"""
    with db.connect() as con:
        row = con.execute(
            "SELECT target, interview_date, daily_budget, resume_profile, resume_version, "
            "updated_at FROM profiles WHERE user_id=?",
            (user["id"],),
        ).fetchone()
    if not row:
        return {
            "target": None, "interview_date": None, "daily_budget": None,
            "resume_profile": None, "resume_version": 0, "updated_at": None,
        }
    return {
        "target": json.loads(row["target"]) if row["target"] else None,
        "interview_date": row["interview_date"],
        "daily_budget": row["daily_budget"],
        **_resume_view(row),
        "updated_at": row["updated_at"],
    }


@me_router.put("/profile")
def put_profile(form: ProfileForm, user: dict = Depends(get_current_user)):
    ts = datetime.now(UTC).isoformat()
    with db.connect() as con:
        row = con.execute(
            "SELECT resume_profile, resume_version, resume_history FROM profiles WHERE user_id=?",
            (user["id"],),
        ).fetchone()
        resume_profile = row["resume_profile"] if row else None
        resume_version = row["resume_version"] if row else 0
        resume_history = []
        if row and row["resume_history"]:
            try:
                resume_history = json.loads(row["resume_history"])
            except json.JSONDecodeError:
                resume_history = []
        if form.resume_profile is not None:
            # 用户主动修改画像：版本 +1 并保留历史（避免覆盖用户已确认信息的原则由版本历史保障）
            resume_version += 1
            resume_profile = json.dumps(form.resume_profile, ensure_ascii=False)
            resume_history.append(
                {"version": resume_version, "created_at": ts, "profile": form.resume_profile}
            )
            resume_history = resume_history[-20:]
        con.execute(
            "INSERT INTO profiles(user_id, target, interview_date, daily_budget, resume_profile, "
            "resume_version, resume_history, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET target=excluded.target, "
            "interview_date=excluded.interview_date, daily_budget=excluded.daily_budget, "
            "resume_profile=excluded.resume_profile, resume_version=excluded.resume_version, "
            "resume_history=excluded.resume_history, updated_at=excluded.updated_at",
            (
                user["id"],
                json.dumps(form.target, ensure_ascii=False) if form.target is not None else None,
                form.interview_date,
                form.daily_budget,
                resume_profile,
                resume_version,
                json.dumps(resume_history, ensure_ascii=False) if resume_history else None,
                ts,
                ts,
            ),
        )
    return get_profile(user)
