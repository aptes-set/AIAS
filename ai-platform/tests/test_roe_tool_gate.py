"""ROE-02/R0E-03 单测：工具层闸门（construct / logic / authz 三族）。

测的是"字节有没有被允许发出去"这一层语义：

1. 无交战（公共任务）→ ``http_request`` 这类 construct 工具在到达 handler **之前**
   就被拒（``rule=roe.no_engagement``），handler 一次都不执行；
2. 无交战 → 只读公网知识查询（``cve_search`` 等）照旧放行；
3. 有交战 + 目标在范围内 → 放行（且只有这时才真的调到 handler）；
4. 有交战 + 目标越界 → 拒（``roe.out_of_scope``）；
5. 校验器不可用 / 返回 None → fail-closed 拒绝；
6. 开关默认关（``KERNEL_ROE_ENABLED`` 未设）→ 历史行为不变，不误伤既有调用。
"""
from __future__ import annotations

import os

import pytest

from app.engagement.roe_gate import (
    FAMILY_AUTHZ,
    FAMILY_CONSTRUCT,
    KNOWLEDGE_TOOLS,
    RULE_CHECKER_UNAVAILABLE,
    RULE_NO_ENGAGEMENT,
    RULE_OUT_OF_SCOPE,
    RoeToolGate,
    family_of,
)
from app.kernel.invoke import invoke_tool, set_policies
from app.kernel.types import InvocationContext

pytestmark = pytest.mark.asyncio


def _ctx(*, task_id: str = "t-roe", user_id: int = 0,
         engagement_id=None, read_only: bool = False) -> InvocationContext:
    extra = {}
    if engagement_id is not None:
        extra["engagement_id"] = engagement_id
    if read_only:
        extra["read_only"] = True
    return InvocationContext(
        user_id=user_id, task_id=task_id, approved=set(),
        phase="roe-test", extra=extra,
    )


def _policies(gate: RoeToolGate):
    """只留 ROE 闸门 + 默认链里不干扰的项。

    直接调 ``invoke_tool(policies=[...])``：不污染全局策略链，也不依赖
    ``KERNEL_SCOPE_ENABLED`` 这类环境开关。
    """
    return [gate]


@pytest.fixture(autouse=True)
def _clean_global_policies():
    set_policies(None)
    yield
    set_policies(None)


# --------------------------------------------------------------------------- #
# 族划分
# --------------------------------------------------------------------------- #
async def test_families_cover_three_groups():
    assert family_of("http_request") == FAMILY_CONSTRUCT
    assert family_of("execute_code") == FAMILY_CONSTRUCT
    assert family_of("credential_use") == FAMILY_AUTHZ
    assert family_of("session_switch") == FAMILY_AUTHZ
    assert family_of("mutate_compare")
    assert family_of("cve_search") == "", "知识类不进动作族"


async def test_gate_is_off_by_default(monkeypatch):
    monkeypatch.delenv("KERNEL_ROE_ENABLED", raising=False)
    assert RoeToolGate().enabled is False
    monkeypatch.setenv("KERNEL_ROE_ENABLED", "1")
    assert RoeToolGate().enabled is True


# --------------------------------------------------------------------------- #
# 负向：无交战不许发动作
# --------------------------------------------------------------------------- #
async def test_construct_tool_without_engagement_is_denied_before_handler():
    async def checker(engagement_id, user_id, target):  # pragma: no cover - must not run
        raise AssertionError("无交战不应该走到范围校验")

    gate = RoeToolGate(enabled=True, checker=checker,
                       engagement_resolver=lambda *_: None)
    result = await invoke_tool(
        "http_request",
        {"method": "GET", "url": "http://127.0.0.1:1/never"},
        _ctx(),
        policies=_policies(gate),
    )
    assert result.get("blocked") is True
    assert result.get("rule") == RULE_NO_ENGAGEMENT
    assert "construct" in result.get("reason", "")


async def test_knowledge_query_without_engagement_is_allowed():
    gate = RoeToolGate(enabled=True, engagement_resolver=lambda *_: None)
    # cve_search 属知识类：闸门不该拦；这里只断言"不是 ROE 拒绝"，
    # 至于工具本身的输出由它自己的用例负责。
    result = await invoke_tool(
        "cve_search", {"keyword": "log4j"}, _ctx(), policies=_policies(gate)
    )
    assert result.get("rule") != RULE_NO_ENGAGEMENT
    assert result.get("blocked") is not True


async def test_knowledge_tool_names_are_explicit():
    assert {"cve_search", "web_search", "search_knowledge"} <= KNOWLEDGE_TOOLS


# --------------------------------------------------------------------------- #
# 正向 / 越界 / 校验器不可用
# --------------------------------------------------------------------------- #
async def test_in_scope_action_is_allowed():
    calls: list[str] = []

    async def checker(engagement_id, user_id, target):
        calls.append(target)
        return True

    gate = RoeToolGate(enabled=True, checker=checker,
                       engagement_resolver=lambda *_: 7)
    result = await invoke_tool(
        "http_request",
        {"method": "GET", "url": "http://127.0.0.1:1/x"},
        _ctx(engagement_id=7),
        policies=_policies(gate),
    )
    assert result.get("blocked") is not True
    assert calls == ["http://127.0.0.1:1/x"], "放行必须真的查过范围"


async def test_out_of_scope_action_is_denied():
    async def checker(engagement_id, user_id, target):
        return False

    gate = RoeToolGate(enabled=True, checker=checker,
                       engagement_resolver=lambda *_: 7)
    result = await invoke_tool(
        "http_request",
        {"method": "GET", "url": "http://evil.example/x"},
        _ctx(engagement_id=7),
        policies=_policies(gate),
    )
    assert result.get("blocked") is True
    assert result.get("rule") == RULE_OUT_OF_SCOPE


async def test_checker_none_is_fail_closed():
    async def checker(engagement_id, user_id, target):
        return None

    gate = RoeToolGate(enabled=True, checker=checker,
                       engagement_resolver=lambda *_: 7)
    result = await invoke_tool(
        "http_request",
        {"method": "GET", "url": "http://127.0.0.1:1/x"},
        _ctx(engagement_id=7),
        policies=_policies(gate),
    )
    assert result.get("blocked") is True
    assert result.get("rule") == RULE_CHECKER_UNAVAILABLE


async def test_gate_off_keeps_legacy_behaviour(monkeypatch):
    monkeypatch.delenv("KERNEL_ROE_ENABLED", raising=False)
    os.environ.pop("KERNEL_ROE_ENABLED", None)
    gate = RoeToolGate(engagement_resolver=lambda *_: None)
    result = await invoke_tool(
        "http_request",
        {"method": "GET", "url": "http://127.0.0.1:1/x"},
        _ctx(),
        policies=_policies(gate),
    )
    # 闸门关着 → 不产生 ROE 拒绝（工具自身可能因连不上而返回 error，那是另一回事）
    assert result.get("rule") != RULE_NO_ENGAGEMENT
