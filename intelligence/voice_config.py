"""语音（ASR）服务配置：与文本模型配置完全独立。

- 独立的配置文件 voice.dat（本机 DPAPI 加密）与独立环境变量 PREPMATE_ASR_*，
  绝不读取或写入文本模型的 model.dat / PREPMATE_MODEL_*，绝不覆盖 DeepSeek 配置；
- API Key 只出现在本机加密文件或环境变量中，公开接口只返回 has_key；
- provider：dashscope_realtime（百炼）、siliconflow（OpenAI 兼容转写接口，默认）与 whisper_local（本地离线，预留，
  faster-whisper 为可选依赖，未安装时给出明确错误）。
"""

import json
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from model_config import _protect, LOCAL_HOSTS

import account_settings

CONFIG_FILE = (
    Path(os.getenv("LOCALAPPDATA") or Path.home() / ".config")
    / "PrepMate"
    / "voice.dat"
)

SILICONFLOW_ENDPOINT = "https://api.siliconflow.cn/v1/audio/transcriptions"
SILICONFLOW_MODEL = "FunAudioLLM/SenseVoiceSmall"
DASHSCOPE_MODEL = "qwen-audio-4-asr-streaming"


class ConfigError(ValueError):
    """A validation hint safe to display without including the submitted values."""


class Settings(BaseModel):
    model_config = ConfigDict(
        frozen=True, extra="forbid", str_strip_whitespace=True, allow_inf_nan=False
    )

    provider: Literal["siliconflow", "dashscope_realtime", "whisper_local"] = "siliconflow"
    endpoint: str = Field(default=SILICONFLOW_ENDPOINT, max_length=2048)
    model: str = Field(default=SILICONFLOW_MODEL, min_length=1, max_length=200)
    api_key: SecretStr | None = Field(default=None, repr=False)
    workspace_id: str = Field(default="", max_length=200)
    timeout: float = Field(default=60, ge=10, le=300)

    @property
    def key(self) -> str:
        if self.api_key is not None:
            return self.api_key.get_secret_value()
        # 环境变量密钥只用于同一环境变量端点，绝不写入磁盘或转发到其他端点。
        if self.endpoint == _env_endpoint():
            return os.getenv("PREPMATE_ASR_KEY", "").strip()
        return ""


def dashscope_endpoint(workspace: str) -> str:
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]{1,62}", workspace):
        raise ConfigError("请填写百炼北京地域的业务空间 ID，例如 ws-xxxx。")
    return f"wss://{workspace}.cn-beijing.maas.aliyuncs.com/api-ws/v1/inference"


def _env_endpoint() -> str:
    if os.getenv("PREPMATE_ASR_PROVIDER", "").strip() == "dashscope_realtime":
        return dashscope_endpoint(os.getenv("PREPMATE_ASR_WORKSPACE", "").strip())
    return os.getenv("PREPMATE_ASR_URL", "").strip() or SILICONFLOW_ENDPOINT


def _env_settings() -> Settings | None:
    provider = os.getenv("PREPMATE_ASR_PROVIDER", "").strip()
    if provider not in ("siliconflow", "dashscope_realtime", "whisper_local"):
        return None
    if provider == "whisper_local":
        endpoint, model = "", os.getenv("PREPMATE_ASR_MODEL", "").strip() or "small"
        return Settings(provider=provider, endpoint=endpoint, model=model)
    endpoint = _env_endpoint()
    model_default = DASHSCOPE_MODEL if provider == "dashscope_realtime" else SILICONFLOW_MODEL
    model = os.getenv("PREPMATE_ASR_MODEL", "").strip() or model_default
    try:
        timeout = max(10.0, min(float(os.getenv("PREPMATE_ASR_TIMEOUT", "60")), 300.0))
    except ValueError:
        timeout = 60.0
    return Settings(
        provider=provider, endpoint=endpoint, model=model, timeout=timeout,
        workspace_id=os.getenv("PREPMATE_ASR_WORKSPACE", "").strip(),
    )


def current() -> tuple[Settings | None, str]:
    try:
        data = account_settings.active(CONFIG_FILE).read_bytes()
    except FileNotFoundError:
        try:
            config = _env_settings()
        except ValueError:
            return None, "invalid"
        return (config, "env") if config is not None else (None, "none")
    except OSError:
        return None, "invalid"
    try:
        return Settings.model_validate_json(_protect(data, decrypt=True)), "local"
    except (OSError, ValueError):
        return None, "invalid"


def public_settings() -> dict:
    config, source = current()
    endpoint = config.endpoint if config else ""
    # 操作者提供的完整地址可能含凭据或查询参数，绝不外发。
    if any(c in endpoint for c in "@?#"):
        endpoint = ""
    return {
        "source": source,
        "enabled": bool(config and (config.provider != "dashscope_realtime" or config.key)),
        "provider": config.provider if config else "",
        "endpoint": endpoint,
        "model": config.model if config else "",
        "workspace_id": config.workspace_id if config else "",
        "timeout": config.timeout if config else 60,
        "has_key": bool(config and config.key),
    }


def prepare(form: Settings) -> Settings:
    """Resolve a candidate without modifying the active configuration."""
    raw = form.endpoint.strip()
    if form.provider == "dashscope_realtime":
        raw = dashscope_endpoint(form.workspace_id)
        form = form.model_copy(update={"model": DASHSCOPE_MODEL})
    if form.provider in ("siliconflow", "dashscope_realtime"):
        if re.search(r"[\s\\@?#\x00-\x1f]", raw):
            raise ConfigError("请填写不含登录信息、查询参数或空格的服务地址。")
        try:
            import httpx

            url = httpx.URL(raw)
            host = url.host
        except (httpx.InvalidURL, ValueError):
            raise ConfigError("请检查服务地址和端口。") from None
        schemes = {"http", "https"} if form.provider == "siliconflow" else {"ws", "wss"}
        if not host or host.startswith(".") or url.scheme not in schemes:
            raise ConfigError("请填写完整的服务地址。")
        if url.port is not None and not 1 <= url.port <= 65535:
            raise ConfigError("请检查服务地址的端口。")
        local = host in LOCAL_HOSTS
        if form.provider == "siliconflow" and not local and url.scheme != "https":
            raise ConfigError("外部语音服务必须使用 HTTPS。本机服务可使用 HTTP。")
        if len(raw) > 2048:
            raise ConfigError("服务地址过长。")
        entered = form.api_key.get_secret_value().strip() if form.api_key else ""
        if entered and not re.fullmatch(r"[!-~]{1,4096}", entered):
            raise ConfigError("请只填写 API Key，不要包含空格、换行或 Bearer 前缀。")
        key = SecretStr(entered)
        previous, _ = current()
        if (not entered and previous and previous.provider == form.provider
                and previous.endpoint == raw and previous.key):
            key = previous.api_key
        elif not entered and not local:
            raise ConfigError("请为此服务地址填写 API Key。更换地址后不能沿用原密钥。")
    else:
        # whisper_local 不需要密钥；endpoint 不使用。
        raw = ""
        key = None
    return Settings(
        provider=form.provider,
        endpoint=raw,
        model=form.model,
        api_key=key,
        workspace_id=form.workspace_id.strip(),
        timeout=form.timeout,
    )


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
