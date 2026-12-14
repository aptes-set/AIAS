"""A4 意图级干预（``app.intercept.intent_intervention``）真实行为测试。

与任务书断言一一对应：

1. ``stop`` 后 ``before_attempt`` 不再放行（并且是粘性的，撤规则也不复活）；
2. ``max_attempts=2`` 时第 3 次自动 stop（与 ``after_attempt`` 同一口径）；
3. ``pause`` 不消耗预算（断言计数不变）；
4. ``force_report`` 后 ``after_attempt`` 不累加失败次数；
5. 审计：新增 + 删除 + 命中各 1 条，共 3 条；
6. 具体度（点名意图 > 按种类）、``done`` 清零、未知 outcome 报错、降级口径。
"""
from __future__ import annotations

import pytest

from app.intercept import (
    InMemoryAudit,
    IntentInterventionPolicy,
    IntentRule,
    IntentRuleError,
)
from app.intercept.intent_intervention import (
    ACTION_ALLOW_RETRY,
    ACTION_FORCE_REPORT,
    ACTION_PAUSE,
    ACTION_STOP,
    DECISION_REPORT,
    DECISION_WAIT,
    OUTCOME_BLOCKED,
    OUTCOME_DONE,
    OUTCOME_FAILED,
)
from app.intercept.asset_intercept import DECISION_ALLOW, DECISION_DENY

BASE = 1_700_000_000.0
INTENT = {"intent_id": "i-7", "intent_kind": "login-bruteforce"}


def make_policy(**kwargs):
    kwargs.setdefault("clock", lambda: BASE)
    kwargs.setdefault("task_id", "task-a4")
    kwargs.setdefault("actor", "alice")
    return IntentInterventionPolicy(**kwargs)


# ------------------------------------------------------------------ 1. stop
def test_stop_rule_blocks_before_attempt_repeatedly():
    policy = make_policy(approval_enabled=True)
    rule = policy.add_rule(IntentRule("i-7", ACTION_STOP, "这堵墙不用再撞了"))

    first = policy.before_attempt(INTENT)
    second = policy.before_attempt(INTENT)

    assert first.kind == DECISION_DENY
    assert first.denied is True
    assert first.allowed is False
    assert first.action == ACTION_STOP
    assert first.rule_id == rule.id
    assert first.scope == "intent"
    assert "这堵墙不用再撞了" in first.reason
    assert second.kind == DECISION_DENY          # 不会因为问第二次就放行
    assert second.rule_id == rule.id


def test_stop_is_sticky_even_after_rule_removed():
    policy = make_policy(approval_enabled=True)
    rule = policy.add_rule(IntentRule("i-7", ACTION_STOP, "先停"))
    assert policy.before_attempt(INTENT).kind == DECISION_DENY

    policy.remove_rule(rule.id)
    still = policy.before_attempt(INTENT)
    assert still.kind == DECISION_DENY           # 撤规则不等于恢复执行
    assert still.action == ACTION_STOP
    assert policy.is_stopped(INTENT) is True

    # 显式下 allow_retry 才解除粘性 stop
    retry = policy.add_rule(IntentRule("i-7", ACTION_ALLOW_RETRY, "人工允许再试"))
    resumed = policy.before_attempt(INTENT)
    assert resumed.kind == DECISION_ALLOW
    assert resumed.rule_id == retry.id
    assert policy.is_stopped(INTENT) is False


# ------------------------------------------------------------------ 2. max_attempts
def test_max_attempts_two_stops_on_third_attempt():
    policy = make_policy(approval_enabled=True)
    rule = policy.add_rule(
        IntentRule("i-7", ACTION_ALLOW_RETRY, "最多试两次", max_attempts=2)
    )

    assert policy.before_attempt(INTENT).kind == DECISION_ALLOW
    first = policy.after_attempt(INTENT, OUTCOME_FAILED)
    assert first.failures == 1 and first.stopped is False

    assert policy.before_attempt(INTENT).kind == DECISION_ALLOW
    second = policy.after_attempt(INTENT, OUTCOME_FAILED)
    assert second.failures == 2 and second.stopped is True   # 触顶即停

    third = policy.before_attempt(INTENT)                    # 第 3 次
    assert third.kind == DECISION_DENY
    assert third.denied is True
    assert third.rule_id == rule.id
    assert "上限 2" in third.reason
    assert policy.failures(INTENT) == 2
    assert policy.attempts(INTENT) == 2


def test_before_attempt_denies_when_failures_already_over_limit():
    """上限只数 ``failed``：``blocked`` 不涨价，但已触顶时执行前就拒。"""
    policy = make_policy(approval_enabled=True)
    policy.add_rule(IntentRule("i-7", ACTION_ALLOW_RETRY, "两次为限", max_attempts=2))
    policy.after_attempt(INTENT, OUTCOME_FAILED)
    policy.after_attempt(INTENT, OUTCOME_BLOCKED)
    assert policy.failures(INTENT) == 1              # blocked 不算失败

    policy.after_attempt(INTENT, OUTCOME_FAILED)
    assert policy.failures(INTENT) == 2
    assert policy.before_attempt(INTENT).kind == DECISION_DENY


# ------------------------------------------------------------------ 3. pause
def test_pause_returns_wait_without_consuming_attempts():
    policy = make_policy(approval_enabled=True)
    rule = policy.add_rule(IntentRule("i-7", ACTION_PAUSE, "先停一下等人"))

    first = policy.before_attempt(INTENT)
    second = policy.before_attempt(INTENT)

    assert first.kind == DECISION_WAIT
    assert first.suspended is True
    assert first.denied is False
    assert first.action == ACTION_PAUSE
    assert first.rule_id == rule.id
    assert second.kind == DECISION_WAIT
    # 不消耗预算：两次暂停后计数一个都没动
    assert policy.attempts(INTENT) == 0
    assert policy.failures(INTENT) == 0
    assert policy.counters(INTENT) == (0, 0)


# ------------------------------------------------------------------ 4. force_report
def test_force_report_stops_counting_failures():
    policy = make_policy(approval_enabled=True)
    rule = policy.add_rule(IntentRule("i-7", ACTION_FORCE_REPORT, "直接写报告"))

    decision = policy.before_attempt(INTENT)
    outcome = policy.after_attempt(INTENT, OUTCOME_FAILED)

    assert decision.kind == DECISION_REPORT
    assert decision.action == ACTION_FORCE_REPORT
    assert decision.rule_id == rule.id
    assert decision.allowed is False
    assert policy.in_report(INTENT) is True
    assert outcome.counted_failure is False          # 造收期间失败不计价
    assert outcome.failures == 0
    assert policy.failures(INTENT) == 0
    assert policy.attempts(INTENT) == 1              # 尝试本身还是记了一笔


def test_done_clears_report_phase_and_counters_of_stop():
    policy = make_policy(approval_enabled=True)
    policy.add_rule(IntentRule("i-7", ACTION_FORCE_REPORT, "造收"))
    policy.before_attempt(INTENT)
    assert policy.in_report(INTENT) is True

    policy.after_attempt(INTENT, OUTCOME_DONE)
    assert policy.in_report(INTENT) is False
    assert policy.is_stopped(INTENT) is False


# ------------------------------------------------------------------ 5. 审计
def test_audit_has_add_remove_and_hit_rows():
    audit = InMemoryAudit()
    policy = make_policy(audit=audit, approval_enabled=True)
    rule = policy.add_rule(IntentRule("i-8", ACTION_PAUSE, "等人"))

    hit = policy.before_attempt({"intent_id": "i-8"})
    policy.remove_rule(rule.id)

    assert hit.kind == DECISION_WAIT
    assert len(audit) == 3                            # 新增 + 命中 + 删除
    assert [row.action for row in audit.records()] == ["rule_add", "rule_hit",
                                                       "rule_remove"]
    assert {row.request_id for row in audit.records()} == {rule.id}
    assert [row.result for row in audit.records()] == ["added", DECISION_WAIT,
                                                       "removed"]
    hits = audit.query(action="rule_hit")
    assert len(hits) == 1
    assert hits[0].diff["rule"]["action"] == ACTION_PAUSE
    assert hits[0].target == "i-8"


def test_remove_missing_intent_rule_still_audits():
    audit = InMemoryAudit()
    policy = make_policy(audit=audit, approval_enabled=True)
    assert policy.remove_rule("inr-nope") is False
    assert len(audit) == 1
    assert audit.records()[0].result == "not_found"


# ------------------------------------------------------------------ 6. 具体度 / 降级
def test_intent_rule_beats_kind_rule():
    policy = make_policy(approval_enabled=True)
    kind_rule = policy.add_rule(
        IntentRule(intent_kind="login-bruteforce", action=ACTION_ALLOW_RETRY,
                   reason="这类意图常规重试")
    )
    intent_rule = policy.add_rule(IntentRule("i-7", ACTION_STOP, "这个意图别再跑"))

    decision = policy.before_attempt(INTENT)

    assert decision.kind == DECISION_DENY
    assert decision.rule_id == intent_rule.id
    assert decision.rule_id != kind_rule.id
    assert decision.scope == "intent"
    # 换个意图（同种类）→ 命中种类规则
    other = policy.before_attempt({"intent_id": "i-9",
                                   "intent_kind": "login-bruteforce"})
    assert other.kind == DECISION_ALLOW
    assert other.scope == "intent_kind"


def test_gate_disabled_degrades_pause_but_keeps_stop(monkeypatch):
    monkeypatch.setenv("KERNEL_APPROVAL_ENABLED", "0")
    policy = make_policy()                     # approval_enabled=None → 现读环境
    policy.add_rule(IntentRule("i-7", ACTION_PAUSE, "等人"))
    policy.add_rule(IntentRule("i-8", ACTION_STOP, "别跑了"))

    paused = policy.before_attempt({"intent_id": "i-7"})
    stopped = policy.before_attempt({"intent_id": "i-8"})

    assert paused.kind == DECISION_ALLOW        # 断言一：pause 退化为放行
    assert paused.degraded is True
    assert stopped.kind == DECISION_DENY        # 断言二：stop 仍生效
    assert stopped.denied is True


def test_handoff_sends_pause_to_existing_gate_only():
    """``pause`` → 交给既有 ``InterceptGate`` 挂起；``stop`` 直接拒、不碰 gate。"""
    from app.intercept import InterceptGate

    gate = InterceptGate(audit=InMemoryAudit(), task_id="task-a4", clock=lambda: BASE)
    policy = make_policy(gate=gate, approval_enabled=True)
    policy.add_rule(IntentRule("i-7", ACTION_PAUSE, "等人"))
    policy.add_rule(IntentRule("i-8", ACTION_STOP, "别跑"))

    paused = policy.before_attempt({"intent_id": "i-7"})
    out = policy.handoff(paused, "http_request",
                         {"method": "DELETE", "url": "https://lab.local/users/7"},
                         target="lab.local")
    stopped = policy.before_attempt({"intent_id": "i-8"})

    assert out is not None
    assert out.suspended is True                    # 挂起由 gate 建
    assert gate.pending_requests() == [out.request]
    assert policy.handoff(stopped, "http_request", {}) is None   # stop 不打扰人


def test_no_rule_allows_and_unknown_outcome_raises():
    policy = make_policy(approval_enabled=True)
    decision = policy.before_attempt({"intent_id": "i-404"})
    assert decision.kind == DECISION_ALLOW
    assert decision.rule_id == ""
    assert len(policy.audit) == 0

    with pytest.raises(IntentRuleError):
        policy.after_attempt({"intent_id": "i-404"}, "exploded")


@pytest.mark.parametrize("kwargs", [
    {"intent_id": "i-1", "action": "explode"},
    {"intent_id": "", "intent_kind": "", "action": ACTION_STOP},
    {"intent_id": "i-1", "action": ACTION_STOP, "max_attempts": 0},
])
def test_invalid_intent_rule_is_rejected(kwargs):
    with pytest.raises(IntentRuleError):
        IntentRule(**kwargs)


def test_intent_key_and_kind_read_graph_nodes():
    """真 ``exploration.GraphNode``：``.id`` 当键，payload 里的 kind 当种类。"""
    from app.runtime.exploration import ExplorationGraph, IntentState

    graph = ExplorationGraph(exploration_id=1, clock=lambda: BASE)
    intent_id = graph.add_intent({"summary": "打 login", "kind": "login-bruteforce"},
                                 priority=3)

    policy = make_policy(approval_enabled=True)
    rule = policy.add_rule(IntentRule(intent_kind="login-bruteforce",
                                      action=ACTION_STOP, reason="这类先别打了"))
    node = graph.get_intent(intent_id)
    node.state = IntentState.QUEUED

    decision = policy.before_attempt(node)

    assert decision.kind == DECISION_DENY
    assert decision.rule_id == rule.id
    assert decision.scope == "intent_kind"
    assert decision.target == str(intent_id)
