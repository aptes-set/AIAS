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

# ---------------------------------------------------------------- DEF-01 真修点（reasoner 层）

@pytest.mark.asyncio
async def test_reasoner_reraises_credentials_invalid_instead_of_falling_back(monkeypatch):
    """provider 401 不许被 reasoner 吞掉：必须抛 LLMCredentialsInvalid 让 worker 交还用户。

    修之前：`_from_provider` 一律 `return None` -> 上层用确定性帧继续跑，任务停在 running
    且还在产出 evidence（BYOK-04 的 DEGRADED 就是这么来的）。
    """
    from app.runtime.llm_errors import LLMCredentialsInvalid
    from app.runtime.reasoner import Reasoner

    class _Llm:
        available = True

        async def chat_json(self, *_args, **_kwargs):
            raise _status_error(401)

    class _Ctx:
        task_id = "t-def01"
        previous_next_action = None

    reasoner = Reasoner(_Llm())  # type: ignore[arg-type]
    monkeypatch.setattr('app.runtime.reasoner.build_prompt_payload', lambda _ctx: {})
    monkeypatch.setattr('app.runtime.reasoner.guard_note', lambda _ctx: '')
    with pytest.raises(LLMCredentialsInvalid):
        await reasoner._from_provider(_Ctx())  # noqa: SLF001


@pytest.mark.asyncio
async def test_reasoner_still_falls_back_on_transient_errors(monkeypatch):
    """网络/5xx 仍是"回落确定性帧"，不能因为 DEF-01 把瞬时故障也变成交还用户。"""
    from app.runtime.reasoner import Reasoner

    class _Llm:
        available = True

        async def chat_json(self, *_args, **_kwargs):
            raise _status_error(503)

    class _Ctx:
        task_id = "t-def01b"
        previous_next_action = None

    reasoner = Reasoner(_Llm())  # type: ignore[arg-type]
    monkeypatch.setattr('app.runtime.reasoner.build_prompt_payload', lambda _ctx: {})
    monkeypatch.setattr('app.runtime.reasoner.guard_note', lambda _ctx: '')
    assert await reasoner._from_provider(_Ctx()) is None  # noqa: SLF001
