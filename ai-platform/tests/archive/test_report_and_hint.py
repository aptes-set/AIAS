# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.runner._build_report + Orchestrator。
# 对应能力现由 app/report/nine_sections.py，覆盖见 tests/test_report_nine_sections.py；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""Report generation and hint plumbing (no LLM required)."""
from app.agents.runner import PentestRun, _build_report
from app.agents.orchestrator import Orchestrator


def test_report_contains_target_stats_and_findings():
    run = PentestRun(task_id=1, user_id=1, url="http://target.local", hint="重点测越权")
    run.state = "completed"
    run.stats = {
        "facts": 2,
        "intents": 3,
        "exploits": 2,
        "findings": 1,
        "reviewed": 1,
        "stop_reason": "intent_exhausted",
        "confirmed": [{
            "finding_id": 7, "vuln_type": "idor", "severity": "high",
            "title": "越权读取订单", "confidence": 0.9,
        }],
        "attack_chain": {"nodes": [{"id": "n1"}], "edges": []},
        "next_targets": ["补测导出接口"],
    }
    report = _build_report(run)
    assert "# Sentinel-X AI 渗透报告" in report
    assert "http://target.local" in report
    assert "重点测越权" in report
    assert "越权读取订单" in report
    assert "补测导出接口" in report
    assert "攻击链" in report


def test_report_without_findings_still_generated():
    run = PentestRun(task_id=2, user_id=1, url="http://x")
    run.state = "completed"
    run.stats = {"confirmed": [], "stop_reason": "intent_exhausted"}
    report = _build_report(run)
    assert "本轮未确认漏洞" in report
    assert "事件流/思考" in report


def test_orchestrator_accepts_hint():
    orch = Orchestrator(task_id=1, user_id=1, hint="只测只读")
    assert orch._hint == "只测只读"
