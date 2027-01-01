"""Small OpenAI-compatible chat-completions client used by the local demo.

The client intentionally accepts a complete chat-completions endpoint through
PREPMATE_MODEL_URL. PREPMATE_MODEL_BASE_URL is also supported for providers
that expose the usual ``/v1/chat/completions`` route.
"""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from http.cookiejar import CookieJar, DefaultCookiePolicy
import re
from typing import Any

import httpx

from model_config import Settings, current


class ModelError(RuntimeError):
    """The configured model endpoint did not return a usable response."""

    def connection_hint(self) -> str:
        """Never return provider error bodies, URLs or authorization headers to the UI."""
        cause = self.__cause__
        if isinstance(cause, httpx.HTTPStatusError):
            code = cause.response.status_code
            if code in (401, 403):
                return "认证失败，请检查 API Key 和模型访问权限。"
            if code in (400, 404, 422):
                return "服务未接受请求，请核对接口地址、模型名称和参数。"
            if code == 402:
                return "模型服务返回 HTTP 402，账号余额不足。请检查 API 平台余额。"
            if code == 429:
                return "请求受限，请检查服务额度或稍后再试。"
            return f"模型服务返回 HTTP {code}，请检查服务状态。"
        if isinstance(cause, httpx.TimeoutException):
            return "请求超时，请检查网络或调高超时时间。"
        if isinstance(cause, (httpx.RequestError, httpx.InvalidURL)):
            return "无法连接模型服务，请检查地址、网络和服务状态。"
        return "模型未返回预期的 JSON，请确认模型支持对话和 JSON 输出。"


def settings() -> Settings | None:
    return current()[0]


def configured() -> bool:
    """Return whether an endpoint can be called. Local providers may omit a key."""
    return settings() is not None


def _headers(config: Settings) -> dict[str, str]:
    headers = {"content-type": "application/json"}
    if config.key:
        headers["authorization"] = "Bearer " + config.key
    return headers


def _payload(
    config: Settings, messages: list[dict[str, Any]], json_mode: bool
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": config.model,
        "messages": messages,
        "temperature": config.temperature,
    }
    # Limit the low-latency option to the official Flash endpoint.
    if (config.model.lower() in {"deepseek-v4-flash", "deepseek-flash"}
            and httpx.URL(config.endpoint).host == "api.deepseek.com" and json_mode):
        payload["thinking"] = {"type": "disabled"}
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    return payload


def _content(response: dict[str, Any]) -> str:
    choices = response.get("choices")
    if not isinstance(choices, list) or not choices:
        raise ModelError("model response has no choices")
    message = choices[0].get("message") if isinstance(choices[0], dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict) and isinstance(part.get("text"), str):
                parts.append(part["text"])
        text = "".join(parts).strip()
        if text:
            return text
    raise ModelError("model response has no text content")


def _json_text(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE)
    try:
        value = json.loads(cleaned)
    except json.JSONDecodeError:
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start < 0 or end <= start:
            raise ModelError("model response is not JSON")
        try:
            value = json.loads(cleaned[start : end + 1])
        except json.JSONDecodeError as err:
            raise ModelError("model response is not JSON") from err
    if not isinstance(value, dict):
        raise ModelError("model JSON must be an object")
    return value


def _decode(response: httpx.Response) -> dict[str, Any]:
    try:
        response.raise_for_status()
        body = response.json()
    except (httpx.HTTPError, ValueError) as err:
        raise ModelError("model request failed") from err
    if not isinstance(body, dict):
        raise ModelError("model response is not an object")
    return body


def json_sync(
    messages: list[dict[str, Any]], timeout: float | None = None
) -> dict[str, Any]:
    config = settings()
    if config is None:
        raise ModelError("model is not configured")
    limit = timeout or config.timeout
    kwargs = {
        "headers": _headers(config),
        "json": _payload(config, messages, True),
        "timeout": limit,
    }
    try:
        response = httpx.post(config.endpoint, **kwargs)
        if response.status_code == 400:
            # A few OpenAI-compatible gateways do not implement response_format.
            response = httpx.post(
                config.endpoint,
                headers=_headers(config),
                json=_payload(config, messages, False),
                timeout=limit,
            )
        body = _decode(response)
    except ModelError:
        raise
    except (httpx.HTTPError, httpx.InvalidURL, UnicodeError) as err:
        raise ModelError("model request failed") from err
    return _json_text(_content(body))


class _RejectCookies(DefaultCookiePolicy):
    def set_ok(self, cookie, request):
        return False


_model_client: ContextVar[httpx.AsyncClient | None] = ContextVar("model_client", default=None)


@asynccontextmanager
async def model_connections():
    # Keep one connection pool for the process lifetime. Cookies are rejected, and
    # credentials remain request headers on each request.
    async with httpx.AsyncClient(
        cookies=CookieJar(policy=_RejectCookies()),
        limits=httpx.Limits(max_connections=16, max_keepalive_connections=8, keepalive_expiry=60),
    ) as client:
        with use_model_connections(client):
            yield client


@contextmanager
def use_model_connections(client):
    token = _model_client.set(client)
    try:
        yield
    finally:
        _model_client.reset(token)


async def json_async(
    messages: list[dict[str, Any]],
    timeout: float | None = None,
    *,
    config: Settings | None = None,
) -> dict[str, Any]:
    if config is None:
        config = settings()
    if config is None:
        raise ModelError("model is not configured")
    limit = timeout or config.timeout
    async def request(client):
        response = await client.post(
            config.endpoint, headers=_headers(config), json=_payload(config, messages, True), timeout=limit
        )
        if response.status_code == 400:
            # Some OpenAI-compatible gateways do not implement response_format.
            response = await client.post(
                config.endpoint, headers=_headers(config), json=_payload(config, messages, False), timeout=limit
            )
        return _json_text(_content(_decode(response)))

    try:
        # Per-read timeouts are reset by upstream keepalive packets.
        async with asyncio.timeout(limit):
            # The lifespan normally provides a shared client. Reuse it for every
            # OpenAI compatible endpoint; this removes a TCP/TLS setup per request.
            client = _model_client.get()
            if client is not None:
                return await request(client)
            # Keep direct library use and tests working outside the app lifespan.
            async with httpx.AsyncClient(
                cookies=CookieJar(policy=_RejectCookies()),
                limits=httpx.Limits(max_connections=16, max_keepalive_connections=8, keepalive_expiry=60),
            ) as temporary:
                return await request(temporary)
    except TimeoutError:
        raise ModelError("model request timed out") from httpx.ReadTimeout("total deadline exceeded")
    except (httpx.HTTPError, httpx.InvalidURL, UnicodeError) as err:
        raise ModelError("model request failed") from err
