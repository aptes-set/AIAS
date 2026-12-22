"""Default execution policy after removing host/scope/approval gates."""
from __future__ import annotations

from app.kernel.policy import (
    ApprovalPolicy, EgressPolicy, ScopePolicy,
    build_approval_policy, build_policy_chain,
)
from app.routers import asset_intercept_api, intent_intervention_api


def test_default_chain_has_no_egress_scope_or_approval(monkeypatch):
    monkeypatch.setenv("KERNEL_APPROVAL_ENABLED", "1")
    chain = build_policy_chain()
    assert not any(isinstance(p, (EgressPolicy, ScopePolicy, ApprovalPolicy)) for p in chain)
    assert [type(p).__name__ for p in chain] == ["ReadOnlyPolicy", "BudgetPolicy"]


def test_build_approval_policy_still_wires_optional_singletons():
    asset_intercept_api.reset_policy()
    intent_intervention_api.reset_policy()
    try:
        approval = build_approval_policy()
        assert approval.asset_policy is asset_intercept_api.get_policy()
        assert approval.intent_policy is intent_intervention_api.get_policy()
    finally:
        asset_intercept_api.reset_policy()
        intent_intervention_api.reset_policy()
