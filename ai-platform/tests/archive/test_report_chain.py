# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.runner._build_report。
# 对应能力现由 app/report/nine_sections.py + app/report/poc.py；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""报告里的"攻击链（自动规划）"章节（P3 第五波）。

要求：报告能让人看懂链——每一步的原语、probe/control 状态、信号类型、
以及已确认事实；断点与停止原因也要写清楚。
"""
from __future__ import annotations

from app.agents.runner import PentestRun, _build_report


def _run(stats: dict) -> PentestRun:
    run = PentestRun(task_id=1, user_id=1, url="http://sx-lab-web:8080")
    run.state = "completed"
    run.stats = stats
    return run


def test_report_renders_autoplan_chain():
    run = _run({
        "stop_reason": "intent_exhausted",
        "autoplan": {
            "steps": [
                {
                    "primitive": "http.read_file", "tool": "http_request", "ok": True,
                    "rule": "signal_without_control",
                    "probe": {"status": 200, "matched": True},
                    "control": {"status": 404, "matched": False},
                    "signal": {"kind": "body_regex"},
                },
                {
                    "primitive": "auth.session_forge", "tool": "http_request", "ok": True,
                    "rule": "signal_without_control",
                    "probe": {"status": 200, "matched": True},
                    "control": {"status": 401, "matched": False},
                    "signal": {"kind": "body_regex"},
                },
            ],
            "facts": [
                {"predicate": "has_secret", "args": {"kind": "jwt_secret"}, "negated": False},
                {"predicate": "has_session", "args": {"role": "admin"}, "negated": False},
                {"predicate": "can_ssh", "args": {}, "negated": True},
            ],
            "next_action": {"goal": {"predicate": "has_session"}},
            "stopped_for": "",
        },
    })
    text = _build_report(run)

    assert "攻击链（自动规划" in text
    assert "http.read_file" in text and "auth.session_forge" in text
    # 每步都要有 probe/control 对照
    assert "200/命中" in text and "404/未命中" in text and "401/未命中" in text
    # 已确认事实渲染；被否定的事实不出现
    assert "has_session(role=admin)" in text
    assert "can_ssh" not in text


def test_report_mentions_breakpoint():
    run = _run({
        "autoplan": {
            "steps": [],
            "facts": [],
            "stopped_for": "breakpoint",
            "next_action": {"primitive": "cloud.metadata"},
        },
    })
    text = _build_report(run)
    assert "断点" in text


def test_report_renders_chain_graph():
    run = _run({
        "autoplan": {
            "steps": [
                {"primitive": "http.read_file", "tool": "http_request", "ok": True,
                 "produces": [{"predicate": "can_read_file"}],
                 "probe": {"status": 200, "matched": True},
                 "control": {"status": 404, "matched": False},
                 "signal": {"kind": "body_regex"}},
                {"primitive": "auth.session_forge", "tool": "http_request", "ok": True,
                 "produces": [{"predicate": "has_session"}],
                 "probe": {"status": 200, "matched": True},
                 "control": {"status": 401, "matched": False},
                 "signal": {"kind": "body_regex"}},
            ],
            "facts": [
                {"predicate": "can_control_input", "args": {"kind": "path"}, "negated": False},
                {"predicate": "can_read_file", "args": {"path": "/srv/a"}, "negated": False},
                {"predicate": "has_session", "args": {"role": "admin"}, "negated": False},
            ],
            "next_action": {"goal": {"predicate": "has_session"}},
        },
    })
    text = _build_report(run)
    assert "### 链图" in text
    assert "─▶" in text
    assert "目标：has_session" in text
    assert "✅" in text


def test_report_without_autoplan_has_no_section():
    text = _build_report(_run({"stop_reason": "intent_exhausted"}))
    assert "攻击链（自动规划" not in text
