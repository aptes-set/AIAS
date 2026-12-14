"""A4 资产级干预（``app.intercept.asset_intercept``）真实行为测试。

与任务书断言一一对应：

1. 具体度优先：``asset`` 级 deny + ``company`` 级 allow → 命中 deny（断言规则 id）；
2. 过期规则不生效（clock 推过 ``expires_at``）→ 退到下一档规则；
3. ``ask`` 只产出"需要挂起"的 decision（``kind == 'suspend'``），不直接拒；
4. ``KERNEL_APPROVAL_ENABLED=0``：deny 仍拒、ask 放行（两条断言）；
5. 审计：新增 + 删除 + 命中各 1 条，共 3 条；
6. 按类型 / 通配 / 未命中，以及 ``handoff`` 确实把 ask 交给既有 ``InterceptGate``。

时间全部走注入（``clock`` / ``now=``），没有任何真实等待。
"""
from __future__ import annotations

import pytest

from app.intercept import (
    AssetInterceptPolicy,
    AssetRule,
    AssetRuleError,
    InMemoryAudit,
    InterceptGate,
)
from app.intercept.asset_intercept import (
    AUDIT_RULE_ADD,
    AUDIT_RULE_HIT,
    AUDIT_RULE_REMOVE,
    DECISION_ALLOW,
    DECISION_DENY,
    DECISION_SUSPEND,
)

BASE = 1_700_000_000.0


class Clock:
    """可推进的假时钟：``expires_at`` 到点判定不需要真睡。"""

    def __init__(self, value: float = BASE) -> None:
        self.value = float(value)

    def __call__(self) -> float:
        return self.value

    def advance(self, seconds: float) -> float:
        self.value += float(seconds)
        return self.value


def endpoint_asset(**overrides):
    """一条真实形状的资产（走 ``app.runtime.asset_graph.Asset``）。"""
    from app.runtime.asset_graph import Asset

    data = {
        "id": 41,
        "type": "endpoint",
        "url": "https://shop.acme.test/api/orders/7",
        "method": "DELETE",
        "company_id": 9,
    }
    data.update(overrides)
    return Asset(**data)


def make_policy(**kwargs):
    """默认策略：内存审计 + 注入时钟 + 明确的审批开关。"""
    kwargs.setdefault("clock", Clock(BASE))
    kwargs.setdefault("task_id", "task-a4")
    kwargs.setdefault("actor", "alice")
    return AssetInterceptPolicy(**kwargs)


# ------------------------------------------------------------------ 1. 具体度
def test_asset_rule_beats_company_rule():
    """``asset`` 级 deny + ``company`` 级 allow → 命中 deny，且指出是哪条规则。"""
    policy = make_policy(approval_enabled=True)
    company = policy.add_rule(AssetRule("company", "9", "allow", "公司整体可扫"))
    deny = policy.add_rule(
        AssetRule("asset", "endpoint:DELETE https://shop.acme.test/api/orders/7",
                  "deny", "订单接口禁删")
    )

    decision = policy.check(endpoint_asset())

    assert decision.kind == DECISION_DENY
    assert decision.denied is True
    assert decision.rule_id == deny.id                    # 命中的是 asset 级那条
    assert decision.rule_id != company.id
    assert decision.scope == "asset"
    assert decision.target == "endpoint:DELETE https://shop.acme.test/api/orders/7"
    assert "订单接口禁删" in decision.reason
    # 更具体 > 更宽：list_rules 也把 asset 级排在前面
    assert [rule.id for rule in policy.list_rules()] == [deny.id, company.id]


def test_asset_type_rule_only_matches_that_type():
    policy = make_policy(approval_enabled=True)
    policy.add_rule(AssetRule("asset_type", "endpoint", "deny", "本轮不碰接口"))

    assert policy.check(endpoint_asset()).kind == DECISION_DENY
    # 同样的 URL 但类型是 http_service → 类型规则不命中 → 放行
    service = {"ref": "http_service:https://shop.acme.test", "type": "http_service",
               "url": "https://shop.acme.test"}
    assert policy.check(service).kind == DECISION_ALLOW


def test_wildcard_target_matches_family():
    policy = make_policy(approval_enabled=True)
    policy.add_rule(AssetRule("company", "acme*", "deny", "客户名族禁扫"))
    asset = {"ref": "ip:10.0.9.9", "ip": "10.0.9.9", "company": "acme-holdings"}
    assert policy.check(asset).kind == DECISION_DENY


def test_same_specificity_latest_rule_wins():
    """同具体度取**最新**：后下的 allow 覆盖先下的 deny（clock 冻结也靠序号定序）。"""
    policy = make_policy(approval_enabled=True)
    first = policy.add_rule(AssetRule("asset_type", "endpoint", "deny", "第一版禁"))
    latest = policy.add_rule(AssetRule("asset_type", "endpoint", "allow", "复核后放开"))

    decision = policy.check(endpoint_asset())

    assert decision.kind == DECISION_ALLOW
    assert decision.rule_id == latest.id
    assert decision.rule_id != first.id
    assert decision.action == "allow"
    assert [rule.id for rule in policy.list_rules()] == [latest.id, first.id]


def test_no_rule_means_allow_and_no_audit():
    policy = make_policy(approval_enabled=True)
    decision = policy.check(endpoint_asset())
    assert decision.kind == DECISION_ALLOW
    assert decision.rule_id == ""
    assert "无资产级规则命中" in decision.reason
    assert len(policy.audit) == 0                 # 没命中不写"命中"行
    assert policy.match(endpoint_asset()) is None


# ------------------------------------------------------------------ 2. 过期
def test_expired_rule_falls_back_to_next_specificity():
    clock = Clock()
    policy = make_policy(clock=clock, approval_enabled=True)
    company = policy.add_rule(AssetRule("company", "9", "allow", "公司整体可扫"))
    expired = policy.add_rule(
        AssetRule("asset", "endpoint:DELETE https://shop.acme.test/api/orders/7",
                  "deny", "临时禁删（10 分钟后失效）", expires_at=BASE + 600)
    )

    # 未过期：deny 生效
    assert policy.check(endpoint_asset()).rule_id == expired.id

    clock.advance(601)                            # 越过 expires_at，不真睡
    decision = policy.check(endpoint_asset())

    assert decision.kind == DECISION_ALLOW        # 退到下一档 allow 规则
    assert decision.rule_id == company.id
    assert decision.rule_id != expired.id
    assert expired.expired(clock()) is True


def test_expired_rules_hidden_from_list_rules_until_asked():
    clock = Clock()
    policy = make_policy(clock=clock, approval_enabled=True)
    policy.add_rule(AssetRule("asset", "ip:10.0.0.5", "deny", "临时",
                              expires_at=BASE + 30))
    clock.advance(31)

    assert policy.list_rules() == []
    assert len(policy.list_rules(include_expired=True)) == 1


# ------------------------------------------------------------------ 3. ask
def test_ask_produces_suspend_decision_not_deny():
    policy = make_policy(approval_enabled=True)
    rule = policy.add_rule(AssetRule("asset_type", "endpoint", "ask", "接口先问人"))

    decision = policy.check(endpoint_asset(), tool="http_request")

    assert decision.kind == DECISION_SUSPEND
    assert decision.asking is True
    assert decision.suspended is True
    assert decision.denied is False               # ask 不是拒
    assert decision.allowed is False              # 也不是放行
    assert decision.rule_id == rule.id
    assert "intercept_gate" in decision.reason    # 说清下一步交给谁
    # 只产出结论：check 自己不建挂起请求（挂起归 gate）
    assert decision.degraded is False


# ------------------------------------------------------------------ 4. 降级
def test_gate_disabled_keeps_deny_but_degrades_ask(monkeypatch):
    """``KERNEL_APPROVAL_ENABLED=0``：deny 仍拒；ask 退化为放行（两条断言）。"""
    monkeypatch.setenv("KERNEL_APPROVAL_ENABLED", "0")
    policy = make_policy()                        # approval_enabled=None → 现读环境
    policy.add_rule(AssetRule("asset_type", "endpoint", "deny", "接口禁动"))
    policy.add_rule(AssetRule("asset", "ip:10.0.0.5", "ask", "问问再动"))

    denied = policy.check(endpoint_asset())
    asked = policy.check({"ref": "ip:10.0.0.5", "type": "ip", "ip": "10.0.0.5"})

    assert denied.kind == DECISION_DENY           # 断言一：安全默认不退
    assert denied.denied is True
    assert asked.kind == DECISION_ALLOW           # 断言二：ask 退化为放行
    assert asked.degraded is True
    assert "KERNEL_APPROVAL_ENABLED=0" in asked.reason


def test_gate_enabled_env_turns_ask_into_suspend(monkeypatch):
    monkeypatch.setenv("KERNEL_APPROVAL_ENABLED", "1")
    policy = make_policy()
    policy.add_rule(AssetRule("asset_type", "endpoint", "ask", "接口先问人"))
    decision = policy.check(endpoint_asset())
    assert decision.kind == DECISION_SUSPEND
    assert decision.degraded is False


# ------------------------------------------------------------------ 5. 审计
def test_audit_has_add_remove_and_hit_rows():
    audit = InMemoryAudit()
    policy = make_policy(audit=audit, approval_enabled=True)
    rule = policy.add_rule(AssetRule("asset_type", "endpoint", "deny", "接口禁动"))

    hit = policy.check(endpoint_asset(), tool="http_request")
    policy.remove_rule(rule.id)

    assert hit.kind == DECISION_DENY
    assert len(audit) == 3                        # 新增 + 命中 + 删除
    assert [row.action for row in audit.records()] == [
        AUDIT_RULE_ADD, AUDIT_RULE_HIT, AUDIT_RULE_REMOVE,
    ]
    # 三条都挂在同一个 rule id 上（审计表用 request_id 列放 rule id）
    assert {row.request_id for row in audit.records()} == {rule.id}
    assert [row.result for row in audit.records()] == ["added", "deny", "removed"]
    assert audit.query(action=AUDIT_RULE_HIT)[0].diff["rule"]["mode"] == "deny"
    assert audit.query(action=AUDIT_RULE_HIT)[0].tool == "http_request"


def test_remove_missing_rule_still_audits():
    audit = InMemoryAudit()
    policy = make_policy(audit=audit, approval_enabled=True)
    assert policy.remove_rule("asr-nope") is False
    assert len(audit) == 1
    assert audit.records()[0].result == "not_found"


# ------------------------------------------------------------------ 6. 交接
def test_handoff_uses_existing_gate_only_for_ask():
    """``ask`` → 交给既有 ``InterceptGate`` 挂起；``deny`` / ``allow`` 不碰 gate。"""
    gate = InterceptGate(audit=InMemoryAudit(), task_id="task-a4",
                         clock=lambda: BASE)
    policy = make_policy(gate=gate, approval_enabled=True)
    policy.add_rule(AssetRule("asset_type", "endpoint", "ask", "接口先问人"))

    ask = policy.check(endpoint_asset(), tool="http_request")
    out = policy.handoff(ask, "http_request",
                         {"method": "DELETE", "url": "https://shop.acme.test/api/x"},
                         target="shop.acme.test")

    assert out is not None
    assert out.suspended is True                  # 挂起是 gate 建的
    assert out.request is not None
    assert out.request.tool == "http_request"
    assert gate.pending_requests() == [out.request]   # 真的进了 gate 的挂起队列
    assert gate.audit.query(action="suspend")[0].request_id == out.request_id

    # 非 ask 的决策不交接（不打扰人）
    allow = policy.check({"ref": "ip:10.0.0.7", "type": "ip", "ip": "10.0.0.7"},
                         tool="http_request")
    assert allow.kind == DECISION_ALLOW
    assert policy.handoff(allow, "http_request", {}) is None


def test_handoff_none_for_deny_decision():
    policy = make_policy(approval_enabled=True)
    policy.add_rule(AssetRule("asset_type", "endpoint", "deny", "禁"))
    decision = policy.check(endpoint_asset(), tool="http_request")
    assert policy.handoff(decision, "http_request", {}) is None


# ------------------------------------------------------------------ 校验
@pytest.mark.parametrize("kwargs", [
    {"target_kind": "galaxy", "target": "x", "mode": "deny"},
    {"target_kind": "asset", "target": "x", "mode": "maybe"},
    {"target_kind": "asset", "target": "  ", "mode": "deny"},
])
def test_invalid_rule_is_rejected(kwargs):
    with pytest.raises(AssetRuleError):
        AssetRule(**kwargs)


def test_asset_view_accepts_object_mapping_and_string():
    from app.intercept import asset_view

    obj = asset_view(endpoint_asset())
    assert obj["ref"] == "endpoint:DELETE https://shop.acme.test/api/orders/7"
    assert obj["host"] == "shop.acme.test"
    assert obj["type"] == "endpoint"

    mapping = asset_view({"ref": "ip:1.2.3.4", "type": "ip", "company": "acme"})
    assert mapping["company"] == "acme"

    text = asset_view("ip:9.9.9.9")
    assert text["ref"] == "ip:9.9.9.9"
