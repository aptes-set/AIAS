"""A4-02 regression suite: default ApprovalPolicy chain injects live A4 policy singletons."""
from __future__ import annotations

import asyncio

import pytest

from app.intercept.asset_intercept import AssetRule
from app.intercept.intent_intervention import IntentRule
from app.kernel.policy import ApprovalPolicy, build_approval_policy, build_policy_chain
from app.kernel.types import Invocation, InvocationContext, ToolSpec

ASSET_URL = "https://orders.example.test/api/orders"


async def _handler(args):
    return {"ok": True}


def _inv(args=None, extra=None):
    spec = ToolSpec(name="http_get", handler=_handler, side_effects="read", risk="low")
    return Invocation(spec=spec, args=dict(args or {}),
                      ctx=InvocationContext(extra=dict(extra or {})))


def test_approval_flag_off_keeps_legacy_four_policy_chain(monkeypatch):
    monkeypatch.setenv("KERNEL_APPROVAL_ENABLED", "0")
    chain = build_policy_chain()
    assert not any(isinstance(p, ApprovalPolicy) for p in chain)
    assert len(chain) == 4


def test_approval_flag_on_injects_asset_and_intent_singletons(monkeypatch):
    monkeypatch.setenv("KERNEL_APPROVAL_ENABLED", "1")
    from app.routers import asset_intercept_api, intent_intervention_api

    # 路由层 /api/v1/asset-intercept 与 /api/v1/intent-intervention 的规则单例
    asset_intercept_api.reset_policy()
    intent_intervention_api.reset_policy()
    try:
        chain = build_policy_chain()
        approvals = [p for p in chain if isinstance(p, ApprovalPolicy)]
        assert len(approvals) == 1
        approval = approvals[0]
        assert approval.asset_policy is asset_intercept_api.get_policy()
        assert approval.intent_policy is intent_intervention_api.get_policy()
        assert build_approval_policy().asset_policy is asset_intercept_api.get_policy()

        # 通过路由单例建规则 → 默认链里的 ApprovalPolicy 立刻看得到（不是第二个空实例）
        asset_intercept_api.get_policy().add_rule(
            AssetRule("asset", ASSET_URL, "deny", "客户资产禁碰"))
        decision = asyncio.run(approval.check(_inv(args={"url": ASSET_URL})))
        assert decision.denied
        assert "asset_intercept" in decision.rule

        intent_intervention_api.get_policy().add_rule(
            IntentRule(intent_id="i-stop", action="stop", reason="人工叫停"))
        intent_decision = asyncio.run(approval.check(_inv(extra={"intent_id": "i-stop"})))
        assert intent_decision.denied
        assert "intent_intervention" in intent_decision.rule
    finally:
        asset_intercept_api.reset_policy()
        intent_intervention_api.reset_policy()
