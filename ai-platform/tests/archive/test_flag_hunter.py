# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.flag_hunter / runner._build_report。
# 对应能力现由 app/agent/flags.py（extract_flags / has_flag_candidate）+ app/agent/report.py，覆盖见 tests/test_flag_format.py、tests/test_llm_core_runtime.py；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""CTF flag hunter and objective-aware report tests."""
import json

import pytest

from app.agents.flag_hunter import hunt_flag
from app.agents.runner import PentestRun, _build_report


class Bus:
    def __init__(self):
        self.events = []

    def emit(self, ev):
        self.events.append(ev)


async def fake_tool(name, args, **kwargs):
    url = args.get("url", "")
    if url.endswith("/flag"):
        return {"status": 200, "body": "hello flag{demo_123} bye", "headers": {}}
    return {"status": 404, "body": "not found", "headers": {}}


@pytest.mark.asyncio
async def test_hunt_flag_finds_and_records():
    bus = Bus()
    r = await hunt_flag("http://ctf.local/", fake_tool, user_id=1, task_id="1",
                        hint="帮我找到网站里面的flag", event_bus=bus)
    assert r["found"] is True
    assert r["flag"] == "flag{demo_123}"
    assert any(p["path"] == "/flag" and p["hit"] for p in r["probes"])
    assert any(e["type"] == "objective_hit" for e in bus.events)


@pytest.mark.asyncio
async def test_hunt_flag_skipped_without_request():
    r = await hunt_flag("http://ctf.local/", fake_tool, user_id=1, task_id="1",
                        hint="测一下 SQL 注入")
    assert r["found"] is False
    assert "skipped" in r


async def down_tool(name, args, **kwargs):
    return {"status": 502, "body": "<html>502 Bad Gateway</html>", "headers": {}}


@pytest.mark.asyncio
async def test_hunt_flag_stops_on_gateway_502():
    bus = Bus()
    r = await hunt_flag("http://ctf.local/", down_tool, user_id=1, task_id="1",
                        hint="find flag", event_bus=bus)
    assert r["found"] is False
    assert r["unreachable"] is True
    assert r["checked"] == 1
    assert any(e.get("phase") == "target_unreachable" for e in bus.events)


async def clue_tool(name, args, **kwargs):
    url = args.get("url", "")
    if url.endswith("/robots.txt"):
        return {"status": 200, "body": "User-agent: *\nDisallow: /static/secretkey.txt", "headers": {}}
    if url.endswith("/static/secretkey.txt"):
        return {"status": 200, "body": "you-will-never-guess", "headers": {}}
    return {"status": 404, "body": "not found", "headers": {}}


@pytest.mark.asyncio
async def test_hunt_flag_follows_robots_clue():
    r = await hunt_flag("http://ctf.local/", clue_tool, user_id=1, task_id="1",
                        hint="找到 flag", max_requests=6)
    assert r["found"] is False
    kinds = {c["kind"] for c in r["clues"]}
    assert "robots" in kinds
    assert "secret-file" in kinds


async def b64_tool(name, args, **kwargs):
    url = args.get("url", "")
    if url.endswith("/"):
        return {"status": 200, "body": '<script src="/app.js"></script>',
                "headers": {}}
    if url.endswith("/app.js"):
        return {"status": 200, "body": 'var x="ZmxhZ3tiNjR9";',
                "headers": {}}
    return {"status": 404, "body": "not found", "headers": {}}


@pytest.mark.asyncio
async def test_hunt_flag_decodes_base64_in_js():
    r = await hunt_flag("http://ctf.local/", b64_tool, user_id=1, task_id="1",
                        hint="find flag", max_requests=8)
    assert r["found"] is True
    assert r["flag"] == "flag{b64}"


def test_report_has_objective_section():
    run = PentestRun(task_id=1, user_id=1, url="http://ctf.local",
                     hint="找 flag")
    run.state = "completed"
    run.stats = {
        "stop_reason": "flag_found",
        "confirmed": [],
        "objective": {"found": True, "flag": "flag{x}", "checked": 3,
                      "artifacts": ["/flag: flag{x}"]},
        "facts": 1, "intents": 0, "exploits": 0, "findings": 0, "reviewed": 0,
    }
    report = _build_report(run)
    assert "## 目标成果" in report
    assert "flag{x}" in report
    assert "已通过 flag 扫描达成目标" in report


def test_report_explains_no_finding_efforts():
    run = PentestRun(task_id=2, user_id=1, url="http://x", hint="找 flag")
    run.state = "completed"
    run.stats = {"confirmed": [], "objective": {"found": False, "checked": 12,
                                                "probes": [{"path": "/flag", "status": 404,
                                                            "body_len": 9, "error": None}]},
                 "facts": 1, "intents": 3, "exploits": 3, "findings": 0, "reviewed": 0}
    report = _build_report(run)
    assert "未找到 flag" in report
    assert "已完成 3 次利用尝试" in report
