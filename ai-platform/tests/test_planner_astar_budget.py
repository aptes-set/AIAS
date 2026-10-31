"""P3：A* 搜索接入主循环 + 工作记忆步骤预算。"""
from __future__ import annotations

from app.planner import Fact, plan_next
from app.planner.loop import LoopAdvisor


def _facts():
    return [
        Fact.of("can_control_input", where="/download", kind="path_or_param"),
        Fact.of("can_read_file", path="/var/www/.env"),
        Fact.of("has_secret", kind="jwt_secret"),
    ]


def test_astar_finds_same_chain():
    goal = {"predicate": "has_session", "args": {"role": "admin"}}
    result = plan_next(_facts(), goal, algorithm="astar")
    assert result.found
    assert [s.primitive for s in result.path] == ["auth.session_forge"]
    assert result.cost == 1


def test_beam_still_available():
    goal = {"predicate": "has_session", "args": {"role": "admin"}}
    result = plan_next(_facts(), goal, algorithm="beam")
    assert result.found


def test_loop_advisor_budget_blocks_further_steps():
    advisor = LoopAdvisor(max_steps=1)
    advisor.add_fact("can_control_input", {"where": "/download", "kind": "path_or_param"})
    advisor.add_fact("can_read_file", {"path": "/var/www/.env"})
    advisor.add_fact("has_secret", {"kind": "jwt_secret"})
    advisor.goal = {"predicate": "has_session", "args": {"role": "admin"}}
    assert advisor.consume_step() is True
    assert advisor.consume_step() is False
    advice = advisor.advise()
    assert advice.found is False
    assert advice.budget_exhausted is True
    assert "预算" in advice.to_prompt()


def test_snapshot_keeps_budget():
    advisor = LoopAdvisor(max_steps=3)
    advisor.consume_step()
    restored = LoopAdvisor.restore(advisor.snapshot())
    assert restored.max_steps == 3
    assert restored.spent_steps == 1
    assert restored.remaining_steps == 2
