"""Separate, user-local storage for the optional Tavily search key."""

import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from model_config import _protect

import account_settings

CONFIG_FILE = (
    Path(os.getenv("LOCALAPPDATA") or Path.home() / ".config")
    / "PrepMate"
    / "search.dat"
)


class ConfigError(ValueError):
    """A validation hint that never includes the submitted secret."""


class SearchForm(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    api_key: SecretStr | None = Field(default=None, repr=False)


def current() -> tuple[str, str]:
    try:
        data = account_settings.active(CONFIG_FILE).read_bytes()
    except FileNotFoundError:
        key = os.getenv("PREPMATE_SEARCH_KEY", "").strip()
        if not key:
            return "", "none"
        return (key, "env") if re.fullmatch(r"[!-~]{1,4096}", key) else ("", "invalid")
    except OSError:
        return "", "invalid"
    try:
        key = _protect(data, decrypt=True).decode("utf-8")
        if not re.fullmatch(r"[!-~]{1,4096}", key):
            return "", "invalid"
        return key, "local"
    except (OSError, UnicodeError, ValueError):
        return "", "invalid"


def public_settings() -> dict:
    key, source = current()
    return {
        "source": source,
        "enabled": bool(key),
        "has_key": bool(key),
        "provider": "Tavily"
        if key
        else ("配置异常" if source == "invalid" else "Bing RSS"),
    }


def resolve(form: SearchForm) -> tuple[str, str]:
    entered = form.api_key.get_secret_value().strip() if form.api_key else ""
    if entered:
        if not re.fullmatch(r"[!-~]{1,4096}", entered):
            raise ConfigError("请只填写 API Key，不要包含空格、换行或 Bearer 前缀。")
        return entered, "entered"
    existing, source = current()
    if existing:
        return existing, source
    if source == "invalid":
        raise ConfigError("本机搜索设置无法读取，请填写新密钥以修复配置。")
    raise ConfigError("请先填写 Tavily API Key，或配置 PREPMATE_SEARCH_KEY 环境变量。")


def save(key: str) -> None:
    data = _protect(key.encode("utf-8"))
    path = account_settings.personal(CONFIG_FILE)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temp = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temp = Path(stream.name)
            stream.write(data)
        temp.replace(path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def clear() -> None:
    account_settings.personal(CONFIG_FILE).unlink(missing_ok=True)
