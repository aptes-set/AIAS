"""P1 计划冻结：plan_hash 稳定，批准后改计划必须重新审批。"""
from __future__ import annotations

import pytest

from app.intent import analyze_intent
from app.intent import freeze


def test_plan_hash_is_deterministic_and_sensitive():
    a = analyze_intent("测试 https://app.test 的 IDOR")
    b = analyze_intent("测试 https://app.test 的 IDOR")
    c = analyze_intent("测试 https://app.test 的 XSS")
    assert a["plan"]["plan_hash"] == b["plan"]["plan_hash"]
    assert a["plan"]["plan_hash"] != c["plan"]["plan_hash"]


def test_freeze_rejects_plan_change():
    task = "task-freeze-1"
    freeze.clear(task)
    a = analyze_intent("测试 https://app.test 的 IDOR")["plan"]
    b = analyze_intent("测试 https://app.test 的 XSS")["plan"]
    digest = freeze.freeze(task, a)
    assert freeze.is_frozen(task)
    assert freeze.freeze(task, a) == digest
    with pytest.raises(freeze.PlanFrozenError):
        freeze.freeze(task, b)
    freeze.clear(task)
