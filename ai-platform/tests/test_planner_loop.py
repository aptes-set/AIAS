"""主循环顾问测试（P3 第二波）。

验证四件事：
1. 观测能 ground 成事实；
2. 有事实后能给出"下一步原语"；
3. 失败会写否定事实，并且**被否定的事实不再参与搜索**；
4. 没路径时给出"缺什么"（可执行提示，而不是一句失败）。
"""
from __future__ import annotations

import pytest

from app.planner.facts import FactStore
from app.planner.loop import Advice, LoopAdvisor


def test_store_dedupes_and_keeps_higher_confidence():
    store = FactStore()
    store.add("can_read_file", {"path": "/flag"}, confidence=0.6)
    store.add("can_read_file", {"path": "/flag"}, confidence=0.9)
    assert len(store) == 1
    assert store.positive()[0].arg("path") == "/flag"


def test_store_keeps_positive_and_negative_separately():
    store = FactStore()
    store.add("has_session", {"role": "admin"})
    store.negate("has_session", {"role": "admin"})
    assert len(store.positive()) == 1
    assert len(store.negative()) == 1


def test_store_round_trip_json():
    store = FactStore()
    store.add("can_exec_cmd", {"user": "www-data"}, rule="uid")
    store.negate("can_ssrf", {"host_port": "169.254.169.254"})
    restored = FactStore.load(store.dump())
    assert len(restored) == len(store)
    assert restored.is_negated({"predicate": "can_ssrf", "args": {"host_port": "*"}})


def test_advise_returns_next_primitive_after_grounding():
    advisor = LoopAdvisor({"predicate": "can_read_file", "args": {"path": "*"}})
    advisor.observe({"status": 200, "body": "root:x:0:0:root:/root:/bin/bash",
                     "url": "http://t/download"})
    advice = advisor.advise()
    # 已经能读文件 -> 目标已满足（path 通配）
    assert advice.found is True


def test_advise_with_partial_facts_gives_plan():
    advisor = LoopAdvisor({"predicate": "has_session", "args": {"role": "admin"}})
    advisor.add_fact("can_read_file", {"path": "/var/www/.env"})
    advisor.add_fact("has_secret", {"kind": "jwt_secret"})
    advice = advisor.advise()
    assert advice.found is True
    assert advice.primitive == "auth.session_forge"
    assert "control" in advice.to_prompt()


def test_mark_failed_creates_negative_facts_and_prunes_search():
    advisor = LoopAdvisor({"predicate": "can_exec_cmd", "args": {"user": "*"}})
    advisor.add_fact("can_control_input", {"where": "/x", "kind": "cmd"})
    # 失败前：能直接执行 cmd.exec
    assert advisor.advise().found is True

    advisor.mark_failed("cmd.exec", reason="waf_blocked")
    # 失败后：can_exec_cmd 被证否，搜索不应再把它算作可达
    assert advisor.store.is_negated({"predicate": "can_exec_cmd", "args": {"user": "*"}})
    assert advisor.advise().found is False


def test_advise_without_goal_is_empty():
    advice = LoopAdvisor().advise()
    assert isinstance(advice, Advice)
    assert advice.found is False


def test_advice_prompt_mentions_missing_preconditions():
    advisor = LoopAdvisor({"predicate": "can_exec_cmd", "args": {"user": "*"}})
    advisor.add_fact("can_control_input", {"where": "/x", "kind": "file"})
    advice = advisor.advise()
    assert advice.found is False
    text = advice.to_prompt()
    assert "缺" in text or "不足" in text


def test_default_goal_selection():
    advisor = LoopAdvisor()
    assert advisor.default_goal(ctf=True)["predicate"] == "can_read_file"
    assert advisor.default_goal(focus=["rce"])["predicate"] == "can_exec_cmd"
    assert advisor.default_goal(focus=["idor"])["predicate"] == "has_session"
    assert advisor.default_goal(focus=["sqli"])["predicate"] == "has_data"
    assert advisor.default_goal() == {}


@pytest.mark.parametrize("focus,expected", [
    (["flag"], "can_read_file"),
    (["upload"], "can_exec_cmd"),
    (["jwt"], "has_session"),
])
def test_goal_from_focus(focus, expected):
    assert LoopAdvisor().default_goal(focus=focus)["predicate"] == expected
