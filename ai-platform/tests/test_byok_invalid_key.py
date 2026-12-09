"""N-18 / BYOK-04：错 key 必须转 waiting_user，不许停在 running 空转。

修之前：worker 的 tick 里 `except Exception: logger.warning(...)` 把 LLM 鉴权失败
当成可重试的抖动，任务一直 running，还继续产出 evidence（用户以为在跑）。
修之后：401/403/无效 key → 转 waiting_user + 事件 `llm_credentials_invalid`
（与"从未配置"的 `llm_credentials_missing` 区分文案）；网络/5xx 仍然重试。
"""
from __future__ import annotations

import httpx
import pytest

from app.runtime.worker import _is_llm_auth_error


def _status_error(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", "https://llm.example/v1/chat")
    response = httpx.Response(status, request=request, json={"error": "nope"})
    return httpx.HTTPStatusError(f"{status}", request=request, response=response)


@pytest.mark.parametrize("status", [401, 403])
def test_http_auth_status_is_credential_error(status):
    assert _is_llm_auth_error(_status_error(status)) is True


@pytest.mark.parametrize("status", [429, 500, 502, 503])
def test_transient_status_is_not_credential_error(status):
    assert _is_llm_auth_error(_status_error(status)) is False


def test_timeout_is_not_credential_error():
    assert _is_llm_auth_error(httpx.ReadTimeout("timed out")) is False
    assert _is_llm_auth_error(httpx.ConnectError("refused")) is False


@pytest.mark.parametrize(
    "message",
    [
        "Error code: 401 - {'error': {'message': 'Authentication Fails, Your api key is invalid'}}",
        "invalid_api_key",
        "Unauthorized: no permission for model deepseek-chat",
    ],
)
def test_provider_messages_are_credential_errors(message):
    assert _is_llm_auth_error(RuntimeError(message)) is True


def test_plain_runtime_error_is_not_credential_error():
    assert _is_llm_auth_error(RuntimeError("schema validation failed")) is False


class _AuthError(Exception):
    """Mimics a provider SDK error class name."""


def test_error_class_name_counts():
    assert _is_llm_auth_error(_AuthError("boom")) is True
