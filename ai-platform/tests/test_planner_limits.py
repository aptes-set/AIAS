"""步数预算分档 + 无进展检测测试。"""
from __future__ import annotations

import pytest

from app.agent.planner import (
    MAX_STEPS_BY_MODE, NO_PROGRESS_LIMIT, DEFAULT_TIME_BUDGET, CONTINUOUS_TIME_BUDGET,
    _is_progress, _budget_for_mode,
)


def test_budget_modes_defined():
    assert set(MAX_STEPS_BY_MODE.keys()) == {"recon", "auto", "guided", "deep", "continuous"}
    assert MAX_STEPS_BY_MODE["recon"] == 30
    assert MAX_STEPS_BY_MODE["auto"] == 150
    assert MAX_STEPS_BY_MODE["guided"] == 200
    assert MAX_STEPS_BY_MODE["deep"] == 300
    assert MAX_STEPS_BY_MODE["continuous"] == 0  # 无上限


def test_budget_for_mode_known():
    for mode in ("recon", "auto", "guided", "deep"):
        b, t = _budget_for_mode(mode)
        assert b == MAX_STEPS_BY_MODE[mode]
        assert t == DEFAULT_TIME_BUDGET


def test_budget_for_mode_continuous():
    b, t = _budget_for_mode("continuous")
    assert b == 0
    assert t == CONTINUOUS_TIME_BUDGET


def test_budget_for_mode_unknown_defaults_auto():
    b, t = _budget_for_mode("nonsense")
    assert b == MAX_STEPS_BY_MODE["auto"]


def test_budget_for_mode_empty():
    b, t = _budget_for_mode("")
    assert b == MAX_STEPS_BY_MODE["auto"]


def test_no_progress_limit_continuous():
    assert NO_PROGRESS_LIMIT == 0


# ---------- _is_progress ----------

def test_progress_exchange_id():
    assert _is_progress({"exchange_id": "42"}) is True


def test_progress_hypothesis_id():
    assert _is_progress({"hypothesis_id": "js-abc"}) is True


def test_progress_interesting():
    assert _is_progress({"interestingCount": 2}) is True
    assert _is_progress({"interestingCount": 0}) is False


def test_progress_status():
    assert _is_progress({"status": 200}) is True
    assert _is_progress({"status": None}) is False


def test_progress_error_not_progress():
    assert _is_progress({"error": "timeout"}) is False
    assert _is_progress({"error": "timeout", "exchange_id": "1"}) is False


def test_progress_insufficient_not_progress():
    assert _is_progress({"insufficient_data": "no js"}) is False


def test_progress_analysis_result():
    assert _is_progress({"risk_type": "idor"}) is True
    assert _is_progress({"algorithm": "AES-CBC"}) is True
    assert _is_progress({"risk_level": "high"}) is True


def test_progress_playbook_step():
    assert _is_progress({"stepStatus": "completed"}) is True
    assert _is_progress({"stepStatus": "failed"}) is False


def test_progress_resumed():
    assert _is_progress({"resumed": True}) is True


def test_progress_non_dict():
    assert _is_progress(None) is False
    assert _is_progress("string") is False
    assert _is_progress([1, 2]) is False


def test_progress_empty_dict():
    assert _is_progress({}) is False
