"""P12-C 验证类工具的判定器单测（纯函数，离线）。

判定器必须能离线复现“为什么 confirmed”，否则业务逻辑漏洞的结论没法复核。
"""
from __future__ import annotations

from app.agent.logic_tools import (
    LOGIC_HANDLERS,
    LOGIC_TOOL_SCHEMAS,
    amount_variants,
    judge_amount_tamper,
    judge_idempotency,
    judge_race,
    judge_state_space,
)


# ------------------------------------------------------------------ 注册契约
def test_schema_and_handler_are_in_sync():
    names = [s["function"]["name"] for s in LOGIC_TOOL_SCHEMAS]
    assert set(names) == set(LOGIC_HANDLERS)
    assert len(names) == 4


def test_amount_variants_are_fixed_and_flagged():
    variants = amount_variants({"price": 100, "qty": 1})
    assert len(variants) == 8
    assert [v["id"] for v in variants][0] == "A1_negative_price"
    assert sum(1 for v in variants if v.get("invalid")) == 4
    assert sum(1 for v in variants if v.get("tamper")) == 2


# ---------------------------------------------------------------- 状态空间
def test_state_space_confirmed_when_illegal_transition_accepted():
    out = judge_state_space([{"label": "draft 退款", "status": 200, "expect": "reject",
                              "before": "draft", "after": "refunded"}])
    assert out["verdict"] == "confirmed"
    assert out["accepted_illegal"] == ["draft 退款"]
    assert out["graph"]["edges"][0]["from"] == "draft"


def test_state_space_refuted_when_illegal_rejected():
    out = judge_state_space([{"label": "draft 退款", "status": 409, "expect": "reject",
                              "before": "draft", "after": "draft"}])
    assert out["verdict"] == "refuted"


def test_state_space_5xx_is_candidate():
    out = judge_state_space([{"label": "draft 退款", "status": 500, "expect": "reject"}])
    assert out["verdict"] == "candidate"


def test_state_space_network_error_is_refuted_not_confirmed():
    out = judge_state_space([{"label": "draft 退款", "status": 0, "expect": "reject",
                              "error": "ConnectError"}])
    assert out["verdict"] == "refuted"
    assert "未证实" in out["reason"] or "结论" in out["reason"]


# ---------------------------------------------------------------------- 竞态
def test_race_confirmed_when_successes_exceed_limit():
    out = judge_race([{"status": 200}, {"status": 200}, {"status": 409}], expected_max=1)
    assert out["verdict"] == "confirmed"
    assert out["successes"] == 2


def test_race_refuted_at_limit():
    out = judge_race([{"status": 200}, {"status": 409}], expected_max=1)
    assert out["verdict"] == "refuted"


def test_race_all_errors_is_refuted():
    out = judge_race([{"status": 0, "error": "timeout"}], expected_max=1)
    assert out["verdict"] == "refuted"
    assert "未形成有效竞态" in out["reason"]


# ------------------------------------------------------------------ 金额篡改
def test_amount_confirmed_on_invalid_input_accepted():
    out = judge_amount_tamper([{"id": "A1", "invalid": True, "status": 200,
                                "response_total": -1, "expected_total": -1}])
    assert out["verdict"] == "confirmed"
    assert out["confirmed_variants"] == ["A1"]


def test_amount_confirmed_on_total_desync():
    out = judge_amount_tamper([{"id": "A5", "tamper": True, "status": 200,
                                "response_total": 0.01, "expected_total": 100}])
    assert out["verdict"] == "confirmed"
    assert out["evidence"]["response_total"] == 0.01


def test_amount_refuted_when_rejected():
    out = judge_amount_tamper([{"id": "A1", "invalid": True, "status": 400},
                               {"id": "A5", "tamper": True, "status": 400}])
    assert out["verdict"] == "refuted"


def test_amount_candidate_without_amount_field():
    out = judge_amount_tamper([{"id": "A5", "tamper": True, "status": 200,
                                "response_total": None}])
    assert out["verdict"] == "candidate"


# ---------------------------------------------------------------------- 幂等
def test_idempotency_confirmed_on_multiple_effects():
    out = judge_idempotency([{"status": 200, "effect_marker": 900},
                             {"status": 200, "effect_marker": 800}])
    assert out["verdict"] == "confirmed"
    assert out["effect_count"] == 2


def test_idempotency_refuted_when_effect_repeats():
    out = judge_idempotency([{"status": 200, "effect_marker": 900},
                             {"status": 200, "effect_marker": 900}])
    assert out["verdict"] == "refuted"


def test_idempotency_candidate_without_effect_field():
    out = judge_idempotency([{"status": 200}, {"status": 200}])
    assert out["verdict"] == "candidate"
