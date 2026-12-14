"""A4 接线验收：``asset_intercept`` / ``intent_intervention`` 真正接进
``app.kernel.policy.ApprovalPolicy``，并给出两个 HTTP 面。

覆盖：

1. 默认不注入 → ``check`` 与改动前逐字一致（普通放行、requires_approval defer）；
2. 资产级 deny / ask 规则 → ``Decision.deny``（code/reason 带 rule id）/ ``defer``；
3. 意图级 stop → deny；pause / force_report → defer；max_attempts=2 第 3 次 deny；
4. 策略异常 → fail-closed deny + ``logger.exception``；缺失目标/意图 → 跳过；
5. 策略 allow → 继续原链（后续 approval 仍触发 defer）；
6. 两个 HTTP 模块各 4 条端点全链路（TestClient + set_policy 注入）；
7. 反向检查：``policy.py`` 源码确实 import/引用了两个模块，且调用顺序正确。
"""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.intercept.asset_intercept import (
    AUDIT_RULE_ADD,
    AUDIT_RULE_HIT,
    AssetInterceptPolicy,
    AssetRule,
    Decision as InterventionDecision,
)
from app.intercept.intent_intervention import (
    ACTION_ALLOW_RETRY,
    ACTION_FORCE_REPORT,
    ACTION_PAUSE,
    ACTION_STOP,
    OUTCOME_DONE,
    OUTCOME_FAILED,
    IntentInterventionPolicy,
    IntentRule,
)
from app.kernel.policy import ApprovalPolicy
from app.kernel.types import Decision, Invocation, InvocationContext, ToolSpec
from app.routers import asset_intercept_api, intent_intervention_api

TASK = "task-a4-wiring"
ASSET_URL = "https://app.example.test/api/orders/7"


async def _handler(_args: dict, *_extra: Any) -> dict:
    return {}


def _inv(
    name: str = "safe_tool",
    args: dict[str, Any] | None = None,
    *,
    requires_approval: bool = False,
    extra: dict[str, Any] | None = None,
    task_id: str = TASK,
    user_id: int = 0,
) -> Invocation:
    spec = ToolSpec(name=name, handler=_handler, requires_approval=requires_approval)
    ctx = InvocationContext(
        user_id=user_id, task_id=task_id, extra=dict(extra or {})
    )
    return Invocation(spec=spec, args=dict(args or {}), ctx=ctx)


def _check(policy: ApprovalPolicy, inv: Invocation) -> Decision:
    return asyncio.run(policy.check(inv))


# ============================================================ 1. 默认行为不变


def test_no_policies_keeps_legacy_allow_and_defer(monkeypatch):
    """asset_policy=None, intent_policy=None：放行与审批 defer 均与老路径一致。"""
    monkeypatch.setenv("KERNEL_APPROVAL_ENABLED", "0")
    plain = ApprovalPolicy(asset_policy=None, intent_policy=None)
    legacy = ApprovalPolicy(intercept_enabled=False)
    assert plain.asset_policy is None and plain.intent_policy is None

    safe = _inv(args={"target": "https://shop.example.test"})
    assert _check(plain, safe) == _check(legacy, safe) == Decision.allow()

    monkeypatch.setenv("KERNEL_APPROVAL_ENABLED", "1")
    plain = ApprovalPolicy(asset_policy=None, intent_policy=None)
    legacy = ApprovalPolicy(intercept_enabled=False)
    risky = _inv(
        "safe_approval_tool",
        {"target": "https://shop.example.test"},
        requires_approval=True,
    )
    got = _check(plain, risky)
    expected = _check(legacy, risky)
    assert got == expected
    assert got.deferred is True
    assert got.rule == "approval.required"
    assert got.approval_id == f"{TASK}:safe_approval_tool"


# ============================================================ 2. 资产级


def test_asset_deny_rule_denies_with_rule_id():
    asset_policy = AssetInterceptPolicy(approval_enabled=True, task_id=TASK)
    rule = asset_policy.add_rule(
        AssetRule("asset", ASSET_URL, "deny", "客户资产禁碰")
    )
    policy = ApprovalPolicy(asset_policy=asset_policy, intercept_enabled=False)
    inv = _inv("http_request", {"url": ASSET_URL, "method": "GET"},
               requires_approval=True)

    decision = _check(policy, inv)

    assert decision.allowed is False
    assert decision.denied is True
    assert decision.deferred is False
    assert decision.rule == f"asset_intercept.deny:{rule.id}"
    assert rule.id in decision.reason
    assert "客户资产禁碰" in decision.reason
    hits = asset_policy.audit.query(request_id=rule.id, action=AUDIT_RULE_HIT)
    assert len(hits) == 1
    assert hits[0].result == "deny"


def test_asset_ask_rule_defers_with_rule_id():
    asset_policy = AssetInterceptPolicy(approval_enabled=True, task_id=TASK)
    rule = asset_policy.add_rule(
        AssetRule("asset", ASSET_URL, "ask", "订单接口要人工确认")
    )
    policy = ApprovalPolicy(asset_policy=asset_policy, intercept_enabled=False)
    inv = _inv("http_request", {"url": ASSET_URL, "method": "DELETE"})

    decision = _check(policy, inv)

    assert decision.deferred is True
    assert decision.allowed is False
    assert decision.denied is False
    assert decision.rule == f"asset_intercept.suspend:{rule.id}"
    assert rule.id in decision.reason
    assert "订单接口要人工确认" in decision.reason
    assert decision.approval_id == rule.id


def test_asset_target_uses_url_target_host_priority():
    seen: list[str] = []

    class _Recorder:
        def check(self, view: dict, tool: str = "") -> InterventionDecision:
            seen.append(str(view.get("ref") or ""))
            return InterventionDecision(kind="allow")

    policy = ApprovalPolicy(asset_policy=_Recorder(), intercept_enabled=False)
    _check(policy, _inv(args={"url": "https://u.test", "target": "t.test",
                              "host": "h.test"}))
    _check(policy, _inv(args={"target": "t.test", "host": "h.test"}))
    _check(policy, _inv(args={"host": "h.test"}))
    _check(policy, _inv(args={"endpoint": "/only-endpoint"}))

    assert seen == ["https://u.test", "t.test", "h.test"]


# ============================================================ 3. 意图级


def test_intent_stop_rule_denies():
    intent_policy = IntentInterventionPolicy(approval_enabled=True, task_id=TASK)
    rule = intent_policy.add_rule(
        IntentRule(intent_id="i-stop", action=ACTION_STOP, reason="这堵墙不用再撞了")
    )
    policy = ApprovalPolicy(intent_policy=intent_policy, intercept_enabled=False)
    inv = _inv(
        "http_request",
        {"url": ASSET_URL},
        extra={"intent_id": "i-stop", "intent_kind": "login-bruteforce"},
    )

    decision = _check(policy, inv)

    assert decision.denied is True
    assert decision.rule == f"intent_intervention.deny:{rule.id}"
    assert rule.id in decision.reason
    assert "这堵墙不用再撞了" in decision.reason


def test_intent_pause_rule_defers_with_intent_id():
    intent_policy = IntentInterventionPolicy(approval_enabled=True, task_id=TASK)
    rule = intent_policy.add_rule(
        IntentRule(intent_id="i-pause", action=ACTION_PAUSE, reason="先等一下人工")
    )
    policy = ApprovalPolicy(intent_policy=intent_policy, intercept_enabled=False)
    inv = _inv(extra={"intent_id": "i-pause", "intent_kind": "login-bruteforce"})

    decision = _check(policy, inv)

    assert decision.deferred is True
    assert decision.allowed is False
    assert decision.denied is False
    assert decision.rule == f"intent_intervention.wait:{rule.id}"
    assert decision.approval_id == "i-pause"
    assert rule.id in decision.reason
    assert "先等一下人工" in decision.reason


def test_intent_force_report_rule_defers():
    intent_policy = IntentInterventionPolicy(approval_enabled=True, task_id=TASK)
    rule = intent_policy.add_rule(
        IntentRule(intent_id="i-report", action=ACTION_FORCE_REPORT, reason="直接造收")
    )
    policy = ApprovalPolicy(intent_policy=intent_policy, intercept_enabled=False)
    inv = _inv(extra={"intent_id": "i-report"})

    decision = _check(policy, inv)

    assert decision.deferred is True
    assert decision.rule == f"intent_intervention.report:{rule.id}"
    assert decision.approval_id == "i-report"
    assert "直接造收" in decision.reason


def test_intent_max_attempts_third_check_denies():
    """max_attempts=2：两次 failed 后第 3 次 before_attempt（经 check）被拒。"""
    intent_policy = IntentInterventionPolicy(approval_enabled=True, task_id=TASK)
    rule = intent_policy.add_rule(
        IntentRule(
            intent_id="i-max", action=ACTION_ALLOW_RETRY,
            reason="最多试两次", max_attempts=2,
        )
    )
    policy = ApprovalPolicy(intent_policy=intent_policy, intercept_enabled=False)
    inv = _inv(extra={"intent_id": "i-max", "intent_kind": "login-bruteforce"})

    assert _check(policy, inv) == Decision.allow()
    first = intent_policy.after_attempt({"intent_id": "i-max"}, OUTCOME_FAILED)
    assert first.failures == 1 and first.stopped is False

    assert _check(policy, inv) == Decision.allow()
    second = intent_policy.after_attempt({"intent_id": "i-max"}, OUTCOME_FAILED)
    assert second.failures == 2 and second.stopped is True

    third = _check(policy, inv)  # 第 3 次 before_attempt
    assert third.denied is True
    assert third.rule == f"intent_intervention.deny:{rule.id}"
    assert rule.id in third.reason
    assert "上限 2" in third.reason
    assert intent_policy.failures({"intent_id": "i-max"}) == 2

    done = intent_policy.after_attempt({"intent_id": "i-max"}, OUTCOME_DONE)
    assert done.failures == 2


# ============================================================ 4. fail-closed / 跳过


def test_asset_policy_exception_is_fail_closed_and_logged(caplog):
    class _Boom:
        def check(self, view: dict, tool: str = "") -> InterventionDecision:
            raise RuntimeError("asset policy exploded")

    policy = ApprovalPolicy(asset_policy=_Boom(), intercept_enabled=False)
    inv = _inv(args={"url": ASSET_URL})
    with caplog.at_level(logging.ERROR, logger="app.kernel.policy"):
        decision = _check(policy, inv)

    assert decision.denied is True
    assert decision.rule == "asset_intercept.error"
    assert "fail-closed" in decision.reason
    assert "asset policy exploded" in decision.reason
    assert any(
        "asset intercept policy failed" in record.getMessage()
        for record in caplog.records
    )


def test_intent_policy_exception_is_fail_closed_and_logged(caplog):
    class _Boom:
        def before_attempt(self, intent: dict) -> InterventionDecision:
            raise RuntimeError("intent policy exploded")

    policy = ApprovalPolicy(intent_policy=_Boom(), intercept_enabled=False)
    inv = _inv(extra={"intent_id": "i-boom"})
    with caplog.at_level(logging.ERROR, logger="app.kernel.policy"):
        decision = _check(policy, inv)

    assert decision.denied is True
    assert decision.rule == "intent_intervention.error"
    assert "fail-closed" in decision.reason
    assert "intent policy exploded" in decision.reason
    assert any(
        "intent intervention policy failed" in record.getMessage()
        for record in caplog.records
    )


def test_missing_target_or_intent_skips_the_corresponding_policy():
    class _AssetRecorder:
        def __init__(self) -> None:
            self.calls = 0

        def check(self, view: dict, tool: str = "") -> InterventionDecision:
            self.calls += 1
            return InterventionDecision(kind="allow")

    class _IntentRecorder:
        def __init__(self) -> None:
            self.calls = 0

        def before_attempt(self, intent: dict) -> InterventionDecision:
            self.calls += 1
            return InterventionDecision(kind="allow")

    asset = _AssetRecorder()
    intent = _IntentRecorder()
    policy = ApprovalPolicy(
        asset_policy=asset, intent_policy=intent, intercept_enabled=False
    )

    # 没有目标 → 跳过资产层，但意图层照常
    assert _check(policy, _inv(args={}, extra={"intent_id": "i-1"})) == Decision.allow()
    assert asset.calls == 0
    assert intent.calls == 1

    # 没有意图字段 → 跳过意图层，但资产层照常
    assert _check(policy, _inv(args={"url": ASSET_URL}, extra={})) == Decision.allow()
    assert asset.calls == 1
    assert intent.calls == 1
    assert _check(policy, _inv(args={"url": ASSET_URL}, extra={})) == Decision.allow()
    assert asset.calls == 2


# ============================================================ 5. allow 继续原链


def test_asset_allow_continues_to_existing_approval_defer(monkeypatch):
    monkeypatch.setenv("KERNEL_APPROVAL_ENABLED", "1")

    class _AllowAsset:
        def __init__(self) -> None:
            self.calls: list[dict[str, Any]] = []

        def check(self, view: dict, tool: str = "") -> InterventionDecision:
            self.calls.append({"view": dict(view), "tool": tool})
            return InterventionDecision(kind="allow")

    asset = _AllowAsset()
    policy = ApprovalPolicy(asset_policy=asset, intercept_enabled=False)
    inv = _inv(
        "safe_approval_tool",
        {"url": ASSET_URL},
        requires_approval=True,
    )

    decision = _check(policy, inv)

    assert len(asset.calls) == 1
    assert asset.calls[0]["tool"] == "safe_approval_tool"
    assert asset.calls[0]["view"]["ref"] == ASSET_URL
    assert decision.deferred is True
    assert decision.rule == "approval.required"
    assert decision.approval_id == f"{TASK}:safe_approval_tool"


def test_intent_allow_continues_to_existing_approval_defer(monkeypatch):
    monkeypatch.setenv("KERNEL_APPROVAL_ENABLED", "1")

    class _AllowIntent:
        def __init__(self) -> None:
            self.seen: list[dict] = []

        def before_attempt(self, intent: dict) -> InterventionDecision:
            self.seen.append(dict(intent))
            return InterventionDecision(kind="allow")

    intent_policy = _AllowIntent()
    policy = ApprovalPolicy(intent_policy=intent_policy, intercept_enabled=False)
    inv = _inv(
        "safe_approval_tool",
        {"url": ASSET_URL},
        requires_approval=True,
        extra={"intent_id": "i-ok", "intent_kind": "Recon"},
    )

    decision = _check(policy, inv)

    assert intent_policy.seen == [{"intent_id": "i-ok", "intent_kind": "recon"}]
    assert decision.deferred is True
    assert decision.rule == "approval.required"


# ============================================================ 6. HTTP：资产级


@pytest.fixture
def asset_api():
    asset_intercept_api.set_policy(None)
    app = FastAPI()
    app.include_router(asset_intercept_api.router)
    try:
        yield TestClient(app)
    finally:
        asset_intercept_api.set_policy(None)


@pytest.fixture
def intent_api():
    intent_intervention_api.set_policy(None)
    app = FastAPI()
    app.include_router(intent_intervention_api.router)
    try:
        yield TestClient(app)
    finally:
        intent_intervention_api.set_policy(None)


def test_asset_api_create_and_list_roundtrip(asset_api):
    created = asset_api.post(
        "/api/v1/asset-intercept/rules",
        json={
            "target_kind": "asset",
            "target": ASSET_URL,
            "mode": "deny",
            "reason": "订单接口禁删",
        },
    )
    assert created.status_code == 201
    body = created.json()
    assert body["ok"] is True
    assert body["id"].startswith("asr-")
    assert body["rule"]["id"] == body["id"]
    assert body["rule"]["mode"] == "deny"
    assert body["rule"]["enabled"] is True
    assert body["rule"]["target"] == ASSET_URL

    listed = asset_api.get("/api/v1/asset-intercept/rules")
    assert listed.status_code == 200
    data = listed.json()
    assert data["count"] == 1
    assert data["rules"][0]["id"] == body["id"]
    assert data["rules"][0]["reason"] == "订单接口禁删"

    policy = asset_intercept_api.get_policy()
    adds = policy.audit.query(request_id=body["id"], action=AUDIT_RULE_ADD)
    assert len(adds) == 1
    assert adds[0].result == "added"


def test_asset_api_patch_toggle_disables_and_reenables(asset_api):
    created = asset_api.post(
        "/api/v1/asset-intercept/rules",
        json={"target_kind": "asset", "target": ASSET_URL, "mode": "deny"},
    )
    assert created.status_code == 201
    rule_id = created.json()["id"]

    off = asset_api.patch(
        f"/api/v1/asset-intercept/rules/{rule_id}", json={"enabled": False}
    )
    assert off.status_code == 200
    assert off.json()["rule"]["enabled"] is False
    assert asset_intercept_api.get_policy().get_rule(rule_id).enabled is False
    # 停用后不参与命中
    assert asset_intercept_api.get_policy().check(
        {"ref": ASSET_URL}, tool="http_request"
    ).kind == "allow"

    back = asset_api.patch(f"/api/v1/asset-intercept/rules/{rule_id}")  # 无 body = 翻转
    assert back.status_code == 200
    assert back.json()["rule"]["enabled"] is True
    assert back.json()["rule"]["id"] == rule_id


def test_asset_api_delete_rule(asset_api):
    created = asset_api.post(
        "/api/v1/asset-intercept/rules",
        json={"target_kind": "asset", "target": ASSET_URL, "mode": "deny"},
    )
    rule_id = created.json()["id"]

    deleted = asset_api.delete(f"/api/v1/asset-intercept/rules/{rule_id}")
    assert deleted.status_code == 200
    assert deleted.json() == {"ok": True, "deleted": rule_id}
    assert asset_api.get("/api/v1/asset-intercept/rules").json()["count"] == 0

    missing = asset_api.delete(f"/api/v1/asset-intercept/rules/{rule_id}")
    assert missing.status_code == 404
    detail = missing.json()["detail"]
    assert set(detail) == {"code", "message"}
    assert detail["code"] == "asset_rule_not_found"
    assert rule_id in detail["message"]

    patch_missing = asset_api.patch(
        "/api/v1/asset-intercept/rules/asr-missing", json={"enabled": True}
    )
    assert patch_missing.status_code == 404
    assert patch_missing.json()["detail"]["code"] == "asset_rule_not_found"


def test_asset_api_invalid_rule_is_400_with_code_and_message(asset_api):
    bad_kind = asset_api.post(
        "/api/v1/asset-intercept/rules",
        json={"target_kind": "bogus", "target": ASSET_URL, "mode": "deny"},
    )
    assert bad_kind.status_code == 400
    detail = bad_kind.json()["detail"]
    assert set(detail) == {"code", "message"}
    assert detail["code"] == "invalid_asset_rule"
    assert "target_kind" in detail["message"]

    bad_mode = asset_api.post(
        "/api/v1/asset-intercept/rules",
        json={"target_kind": "asset", "target": ASSET_URL, "mode": "maybe"},
    )
    assert bad_mode.status_code == 400
    assert bad_mode.json()["detail"]["code"] == "invalid_asset_rule"

    no_mode = asset_api.post(
        "/api/v1/asset-intercept/rules",
        json={"target_kind": "asset", "target": ASSET_URL},
    )
    assert no_mode.status_code == 400
    assert no_mode.json()["detail"]["code"] == "invalid_asset_rule"


def test_asset_api_policy_injection_and_lazy_singleton(asset_api):
    asset_intercept_api.set_policy(None)
    first = asset_intercept_api.get_policy()
    second = asset_intercept_api.get_policy()
    assert isinstance(first, AssetInterceptPolicy)
    assert first is second  # 惰性单例

    custom = AssetInterceptPolicy(approval_enabled=True, task_id=TASK)
    assert asset_intercept_api.set_policy(custom) is custom
    assert asset_intercept_api.get_policy() is custom

    created = asset_api.post(
        "/api/v1/asset-intercept/rules",
        json={"target_kind": "asset", "target": ASSET_URL, "mode": "deny"},
    )
    assert created.status_code == 201
    assert custom.get_rule(created.json()["id"]) is not None
    assert first.get_rule(created.json()["id"]) is None  # 注入确实替换了单例


# ============================================================ 7. HTTP：意图级


def test_intent_api_create_list_delete_roundtrip(intent_api):
    created = intent_api.post(
        "/api/v1/intent-intervention/rules",
        json={
            "intent_id": "i-7",
            "intent_kind": "login-bruteforce",
            "action": "stop",
            "reason": "别再撞了",
        },
    )
    assert created.status_code == 201
    body = created.json()
    assert body["ok"] is True
    assert body["id"].startswith("inr-")
    assert body["rule"]["id"] == body["id"]
    assert body["rule"]["action"] == "stop"
    assert body["rule"]["intent_id"] == "i-7"

    listed = intent_api.get("/api/v1/intent-intervention/rules")
    assert listed.status_code == 200
    data = listed.json()
    assert data["count"] == 1
    assert data["rules"][0]["id"] == body["id"]
    assert data["rules"][0]["reason"] == "别再撞了"

    policy = intent_intervention_api.get_policy()
    assert policy.get_rule(body["id"]).intent_id == "i-7"
    assert len(policy.audit.query(request_id=body["id"], action=AUDIT_RULE_ADD)) == 1

    deleted = intent_api.delete(f"/api/v1/intent-intervention/rules/{body['id']}")
    assert deleted.status_code == 200
    assert deleted.json() == {"ok": True, "deleted": body["id"]}
    assert intent_api.get("/api/v1/intent-intervention/rules").json()["count"] == 0

    missing = intent_api.delete(f"/api/v1/intent-intervention/rules/{body['id']}")
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "intent_rule_not_found"


def test_intent_api_attempts_reports_after_attempt_and_triggers_stop(intent_api):
    created = intent_api.post(
        "/api/v1/intent-intervention/rules",
        json={
            "intent_id": "i-2",
            "action": "allow_retry",
            "reason": "两次为限",
            "max_attempts": 2,
        },
    )
    assert created.status_code == 201
    rule_id = created.json()["id"]

    first = intent_api.post(
        "/api/v1/intent-intervention/attempts",
        json={"intent_id": "i-2", "outcome": "failed"},
    )
    assert first.status_code == 200
    a1 = first.json()["attempt"]
    assert a1["intent"] == "i-2"
    assert a1["outcome"] == "failed"
    assert a1["attempts"] == 1
    assert a1["failures"] == 1
    assert a1["counted_failure"] is True
    assert a1["stopped"] is False

    second = intent_api.post(
        "/api/v1/intent-intervention/attempts",
        json={"intent_id": "i-2", "intent_kind": "login-bruteforce",
              "outcome": "failed"},
    )
    assert second.status_code == 200
    a2 = second.json()["attempt"]
    assert a2["attempts"] == 2
    assert a2["failures"] == 2
    assert a2["stopped"] is True
    assert "上限 2" in a2["reason"]

    policy = intent_intervention_api.get_policy()
    blocked = policy.before_attempt({"intent_id": "i-2"})
    assert blocked.kind == "deny"
    assert blocked.rule_id == rule_id
    assert "上限 2" in blocked.reason

    done = intent_api.post(
        "/api/v1/intent-intervention/attempts",
        json={"intent_id": "i-2", "outcome": "done"},
    )
    assert done.status_code == 200
    assert done.json()["attempt"]["counted_failure"] is False


def test_intent_api_invalid_rule_and_outcome_are_400(intent_api):
    bad_rule = intent_api.post(
        "/api/v1/intent-intervention/rules",
        json={"intent_id": "", "action": "stop"},
    )
    assert bad_rule.status_code == 400
    detail = bad_rule.json()["detail"]
    assert set(detail) == {"code", "message"}
    assert detail["code"] == "invalid_intent_rule"
    assert "intent_id" in detail["message"]

    bad_action = intent_api.post(
        "/api/v1/intent-intervention/rules",
        json={"intent_id": "i-1", "action": "explode"},
    )
    assert bad_action.status_code == 400
    assert bad_action.json()["detail"]["code"] == "invalid_intent_rule"

    bad_outcome = intent_api.post(
        "/api/v1/intent-intervention/attempts",
        json={"intent_id": "i-1", "outcome": "exploded"},
    )
    assert bad_outcome.status_code == 400
    assert bad_outcome.json()["detail"]["code"] == "invalid_outcome"

    no_intent = intent_api.post(
        "/api/v1/intent-intervention/attempts",
        json={"outcome": "failed"},
    )
    assert no_intent.status_code == 400
    assert no_intent.json()["detail"]["code"] == "invalid_intent"


def test_intent_api_policy_injection_and_lazy_singleton(intent_api):
    intent_intervention_api.set_policy(None)
    first = intent_intervention_api.get_policy()
    second = intent_intervention_api.get_policy()
    assert isinstance(first, IntentInterventionPolicy)
    assert first is second  # 惰性单例

    custom = IntentInterventionPolicy(approval_enabled=True, task_id=TASK)
    assert intent_intervention_api.set_policy(custom) is custom
    assert intent_intervention_api.get_policy() is custom

    created = intent_api.post(
        "/api/v1/intent-intervention/rules",
        json={"intent_id": "i-x", "action": "pause", "reason": "暂停"},
    )
    assert created.status_code == 201
    assert custom.get_rule(created.json()["id"]) is not None
    assert first.get_rule(created.json()["id"]) is None  # 注入确实替换了单例


# ============================================================ 8. 反向：源码引用


def test_policy_source_references_both_intercept_modules_and_order():
    source_path = Path(__file__).resolve().parents[1] / "app" / "kernel" / "policy.py"
    src = source_path.read_text(encoding="utf-8")

    # 两个模块都在 policy.py 里被 import/引用（不是只有单测驱动）
    assert "from app.intercept.asset_intercept import" in src
    assert "from app.intercept.intent_intervention import" in src
    assert "asset_view(" in src
    assert ".before_attempt(" in src

    # 注入参数默认 None，且存进实例
    assert "asset_policy=None, intent_policy=None" in src
    assert "self._asset_policy = asset_policy" in src
    assert "self._intent_policy = intent_policy" in src

    # check 里 _intervention 在 self.intercept 之前
    check_src = src.split("async def check", 1)[1]
    assert check_src.index("self._intervention(inv)") < check_src.index(
        "self.intercept(inv)"
    )
