"""User-local model settings. A saved override takes precedence over the environment."""

import json
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr

import account_settings

CONFIG_FILE = (
    Path(os.getenv("LOCALAPPDATA") or Path.home() / ".config")
    / "PrepMate"
    / "model.dat"
)
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


class ConfigError(ValueError):
    """A validation hint safe to display without including the submitted values."""


class Settings(BaseModel):
    model_config = ConfigDict(
        frozen=True, extra="forbid", str_strip_whitespace=True, allow_inf_nan=False
    )

    endpoint: str = Field(min_length=1, max_length=2048)
    model: str = Field(min_length=1, max_length=200)
    api_key: SecretStr | None = Field(default=None, repr=False)
    timeout: float = Field(default=30, ge=3, le=120)
    temperature: float = Field(default=0.2, ge=0, le=1.5)

    @property
    def key(self) -> str:
        if self.api_key is not None:
            return self.api_key.get_secret_value()
        # Never copy the environment secret to disk or send it to a different endpoint.
        if self.endpoint == _env_endpoint():
            return os.getenv("PREPMATE_MODEL_KEY", "").strip()
        return ""


def _complete(base: str) -> str:
    base = base.rstrip("/")
    if not base or base.endswith("/chat/completions"):
        return base
    if re.search(r"/v\d+$", base):
        return base + "/chat/completions"
    return base + "/v1/chat/completions"


def _env_endpoint() -> str:
    direct = os.getenv("PREPMATE_MODEL_URL", "").strip().rstrip("/")
    return direct or _complete(os.getenv("PREPMATE_MODEL_BASE_URL", "").strip())


def _number(name: str, default: float, low: float, high: float) -> float:
    try:
        return max(low, min(float(os.getenv(name, str(default))), high))
    except ValueError:
        return default


def _protect(data: bytes, *, decrypt: bool = False) -> bytes:
    if os.name != "nt":
        # NamedTemporaryFile creates the replacement with owner-only permissions on POSIX.
        return data
    import ctypes as ct
    from ctypes import wintypes

    class Blob(ct.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ct.c_void_p)]

    crypt = ct.WinDLL("crypt32", use_last_error=True)
    transform = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    buffer = ct.create_string_buffer(data)
    source = Blob(len(data), ct.addressof(buffer))
    result = Blob()
    # Current Windows user, CRYPTPROTECT_UI_FORBIDDEN; never fall back to cleartext.
    if not transform(ct.byref(source), None, None, None, None, 1, ct.byref(result)):
        raise ct.WinError(ct.get_last_error())
    try:
        return ct.string_at(result.data, result.size)
    finally:
        ct.memset(result.data, 0, result.size)
        ct.windll.kernel32.LocalFree(ct.c_void_p(result.data))


def current() -> tuple[Settings | None, str]:
    try:
        data = account_settings.active(CONFIG_FILE).read_bytes()
    except FileNotFoundError:
        endpoint, model = _env_endpoint(), os.getenv("PREPMATE_MODEL", "").strip()
        if not endpoint or not model:
            return None, "none"
        try:
            config = Settings(
                endpoint=endpoint,
                model=model,
                timeout=_number("PREPMATE_MODEL_TIMEOUT", 30, 3, 120),
                temperature=_number("PREPMATE_MODEL_TEMPERATURE", 0.2, 0, 1.5),
            )
        except ValueError:
            return None, "none"
        return config, "env"
    except OSError:
        return None, "invalid"
    try:
        return Settings.model_validate_json(_protect(data, decrypt=True)), "local"
    except (OSError, ValueError):
        # Do not silently redirect queries to another provider if the file is unreadable.
        return None, "invalid"


def public_settings() -> dict:
    config, source = current()
    endpoint = config.endpoint if config else ""
    # An operator-provided full URL may contain credentials or a token in the query.
    if any(c in endpoint for c in "@?#"):
        endpoint = ""
    return {
        "source": source,
        "enabled": config is not None,
        "endpoint": endpoint,
        "model": config.model if config else "",
        "timeout": config.timeout if config else 30,
        "temperature": config.temperature if config else 0.2,
        "has_key": bool(config and config.key),
    }


def prepare(form: Settings) -> Settings:
    """Resolve a candidate without modifying the active configuration."""
    raw = form.endpoint.rstrip("/")
    if re.search(r"[\s\\@?#\x00-\x1f]", raw):
        raise ConfigError("请填写不含登录信息、查询参数或空格的服务地址。")
    try:
        url = httpx.URL(raw)
        host = url.host
    except (httpx.InvalidURL, ValueError):
        raise ConfigError("请检查服务地址和端口。") from None
    if not host or host.startswith(".") or url.scheme not in {"http", "https"}:
        raise ConfigError("请填写完整的模型服务地址。")
    if url.port is not None and not 1 <= url.port <= 65535:
        raise ConfigError("请检查服务地址的端口。")
    local = host in LOCAL_HOSTS
    if not local and url.scheme != "https":
        raise ConfigError("外部模型服务必须使用 HTTPS。本机服务可使用 HTTP。")

    previous, _ = current()
    endpoint = raw if previous and raw == previous.endpoint else _complete(raw)
    if len(endpoint) > 2048:
        raise ConfigError("服务地址过长。")
    entered = form.api_key.get_secret_value().strip() if form.api_key else ""
    if entered and not re.fullmatch(r"[!-~]{1,4096}", entered):
        raise ConfigError("请只填写 API Key，不要包含空格、换行或 Bearer 前缀。")
    key = SecretStr(entered)
    if not entered and previous and previous.endpoint == endpoint and previous.key:
        key = previous.api_key
    elif not entered and not local:
        raise ConfigError("请为此服务地址填写 API Key。更换地址后不能沿用原密钥。")
    return form.model_copy(update={"endpoint": endpoint, "api_key": key})


def save(config: Settings) -> None:
    fields = config.model_dump(exclude={"api_key"})
    fields["api_key"] = (
        config.api_key.get_secret_value() if config.api_key is not None else None
    )
    data = _protect(json.dumps(fields).encode())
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
