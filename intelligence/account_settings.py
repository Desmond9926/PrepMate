"""为模型、语音和搜索配置选择当前账号的文件或本机默认文件。"""

from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from uuid import UUID


owner: ContextVar[str | None] = ContextVar("settings_owner", default=None)


@contextmanager
def use_account(user):
    """请求和后台任务按同一规则选取配置，离开作用域后恢复原账号。"""
    token = owner.set(None if user["role"] == "admin" else user["id"])
    try:
        yield
    finally:
        owner.reset(token)


def personal(default: Path) -> Path:
    """管理员管理本机默认值；学生配置按注册时分配的 UUID 隔离。"""
    user_id = owner.get()
    if user_id is None:
        return default
    return default.parent / "accounts" / UUID(user_id).hex / default.name


def active(default: Path) -> Path:
    path = personal(default)
    if path != default:
        try:
            path.stat()
        except FileNotFoundError:
            return default
    return path
