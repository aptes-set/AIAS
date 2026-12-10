"""L6 ⑦ 方案② 的单测：开关默认关、开了之后 prompt 带"已试动作"、回落轮换工具族。"""
from __future__ import annotations

import pytest

from app.runtime.reasoner import (
    ANTI_REPEAT_FAMILIES,
    Reasoner,
    anti_repeat_enabled,
    anti_repeat_family,
    anti_repeat_note,
)


class _Ctx:
    def __init__(self, decisions):
        self.recent_decisions = decisions


def test_switch_is_off_by_default(monkeypatch):
    monkeypatch.delenv("REASONER_ANTI_REPEAT", raising=False)
    assert anti_repeat_enabled() is False
    monkeypatch.setenv("REASONER_ANTI_REPEAT", "1")
    assert anti_repeat_enabled() is True


def test_note_lists_tried_actions_and_asks_for_a_different_family(monkeypatch):
    ctx = _Ctx([{"next_action": "采集 https://a.example/ 的响应（变体 1）"},
                {"next_action": "采集 https://a.example/login 的响应（变体 2）"}])
    note = anti_repeat_note(ctx)
    assert "MUST NOT be repeated" in note
    assert "a.example/login" in note
    assert "DIFFERENT tool family" in note


def test_note_is_empty_without_history():
    assert anti_repeat_note(_Ctx([])) == ""


def test_family_rotates_with_history_length():
    families = {anti_repeat_family(_Ctx([{}] * n)) for n in range(len(ANTI_REPEAT_FAMILIES))}
    assert len(families) == len(ANTI_REPEAT_FAMILIES)
    assert families == set(ANTI_REPEAT_FAMILIES)


def test_fallback_uses_rotating_family_when_enabled(monkeypatch):
    monkeypatch.setenv("REASONER_ANTI_REPEAT", "1")

    class _CtxFull:
        task_id = "t-anti"
        previous_next_action = ""
        recent_decisions = [{"next_action": "采集 https://a.example/ 的响应（变体 1）"}] * 2
        frontier = []
        target = "https://a.example"
        budget = {"steps": 1, "max_steps": 40}
        evidence_digest = []

    frame = Reasoner()._fallback(_CtxFull())  # noqa: SLF001
    assert frame.required_capability == ANTI_REPEAT_FAMILIES[2 % len(ANTI_REPEAT_FAMILIES)]
