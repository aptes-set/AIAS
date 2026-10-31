"""P1 欠账：ROE read_only 内核强制。"""
from __future__ import annotations

import pytest

from app.kernel.context import current_extra, reset_read_only, set_read_only
from app.kernel.policy import ReadOnlyPolicy
from app.kernel.types import Invocation, InvocationContext, ToolSpec


def _inv(side_effects: str, read_only: bool) -> Invocation:
    spec = ToolSpec("t", lambda: None, side_effects=side_effects)
    ctx = InvocationContext(extra={"read_only": True} if read_only else {})
    return Invocation(spec=spec, args={}, ctx=ctx)


@pytest.mark.asyncio
async def test_read_only_denies_write_and_exec():
    policy = ReadOnlyPolicy()
    assert (await policy.check(_inv("write", True))).denied
    assert (await policy.check(_inv("exec", True))).denied


@pytest.mark.asyncio
async def test_read_only_allows_read_and_non_read_only_context():
    policy = ReadOnlyPolicy()
    assert (await policy.check(_inv("read", True))).allowed
    assert (await policy.check(_inv("write", False))).allowed
    assert (await policy.check(_inv("exec", False))).allowed


def test_context_read_only_roundtrip():
    token = set_read_only(True)
    try:
        assert current_extra().get("read_only") is True
    finally:
        reset_read_only(token)
    assert "read_only" not in current_extra()

@pytest.mark.asyncio
async def test_once_approval_is_consumed_once():
    from app.kernel.context import (
        get_approved_actions,
        reset_approved_actions,
        reset_once_approvals,
        set_approved_actions,
        set_once_approvals,
        take_once_approval,
    )

    a = set_approved_actions({"execute_code", "raw_http"})
    o = set_once_approvals({"execute_code": "42"})
    try:
        assert take_once_approval("execute_code") == "42"
        assert "execute_code" not in get_approved_actions()
        assert "raw_http" in get_approved_actions()
        assert take_once_approval("execute_code") == ""
    finally:
        reset_once_approvals(o)
        reset_approved_actions(a)

@pytest.mark.asyncio
async def test_read_only_denies_mutating_http_even_if_side_effect_is_read():
    policy = ReadOnlyPolicy()
    spec = ToolSpec("http_request", lambda: None, side_effects="read")
    ctx = InvocationContext(extra={"read_only": True})

    post = Invocation(spec=spec, args={"url": "http://x", "method": "POST"}, ctx=ctx)
    assert (await policy.check(post)).denied

    get = Invocation(spec=spec, args={"url": "http://x", "method": "GET"}, ctx=ctx)
    assert (await policy.check(get)).allowed


@pytest.mark.asyncio
async def test_read_only_denies_raw_http():
    policy = ReadOnlyPolicy()
    spec = ToolSpec("raw_http", lambda: None, side_effects="read")
    ctx = InvocationContext(extra={"read_only": True})
    assert (await policy.check(Invocation(spec=spec, args={}, ctx=ctx))).denied
