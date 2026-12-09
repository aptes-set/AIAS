# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.code_audit / command_hunter / engine_baseline / phar_hunter / runner。
# 对应能力现由 对应能力改为 app/services/（rule_gen / vuln_analysis）与 app/agent/*_tools.py；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""Playbooks: phar, command injection, source audit lenses."""
import pytest

from app.agents.code_audit import audit_source, build_lenses
from app.agents.command_hunter import hunt_command_injection
from app.agents.engine_baseline import run_engine_baseline
from app.agents.phar_hunter import hunt_phar, looks_like_phar_source
from app.agents.runner import PentestRun, _build_report


PHAR_SOURCE = """
<?php
class File {
  public $ext = "txt";
  public function __destruct() {
    $filename = $_GET['filename'].".".$this->ext;
    file_put_contents($filename, $_GET['content']);
  }
}
if (file_exists($_REQUEST['filename'])) { echo "file exits"; }
"""


async def phar_tool(name, args, **kwargs):
    url = args.get("url", "")
    if "action=write" in url:
        return {"status": 200, "body": "", "headers": {}}
    if "/x.php" in url:
        return {"status": 200, "body": "<pre>CTF2{demo_phar}</pre>", "headers": {}}
    if args.get("method") == "POST":
        return {"status": 200, "body": "file exits", "headers": {}}
    return {"status": 200, "body": PHAR_SOURCE, "headers": {}}


@pytest.mark.asyncio
async def test_phar_playbook_extracts_flag():
    r = await hunt_phar("http://ctf.local/", phar_tool, user_id=1, task_id="1")
    assert r["found"] is True
    assert r["flag"] == "CTF2{demo_phar}"
    assert r["method"] == "phar_deserialization"


def test_phar_source_detection():
    assert looks_like_phar_source(PHAR_SOURCE)
    assert not looks_like_phar_source("<html>hello</html>")


async def cmd_tool(name, args, **kwargs):
    if args.get("method") == "POST" and "cat" in args.get("body", ""):
        return {"status": 200, "body": "PING ... CTF2{demo_cmd}", "headers": {}}
    return {"status": 200, "body": '<form><input name="target"></form>', "headers": {}}


@pytest.mark.asyncio
async def test_command_playbook_extracts_flag():
    r = await hunt_command_injection("http://ctf.local/", cmd_tool, user_id=1, task_id="1")
    assert r["found"] is True
    assert r["flag"] == "CTF2{demo_cmd}"
    assert r["param"] == "target"


def test_source_audit_and_lenses():
    audit = audit_source(PHAR_SOURCE)
    assert audit["language"] == "php"
    names = {s["name"] for s in audit["sinks"]}
    assert "对象析构" in names
    assert "文件写入" in names or "任意文件写入" in names
    lenses = build_lenses(audit, {"flag": "CTF2{x}", "checked": 3}, "找 flag")
    assert "code_audit" in lenses
    assert "dataflow" in lenses


def test_report_contains_code_audit_and_engine():
    run = PentestRun(task_id=1, user_id=1, url="http://x", hint="找 flag")
    run.state = "completed"
    run.stats = {
        "confirmed": [], "objective": {"found": False, "checked": 1, "probes": []},
        "code_audit": audit_source(PHAR_SOURCE),
        "engine": {"calls": [{"engine": "nuclei_scan", "count": 0, "error": None}],
                   "findings": []},
    }
    report = _build_report(run)
    assert "## 代码审计" in report
    assert "## 五位一体分析" in report
    assert "## 工具与引擎" in report
    assert "nuclei_scan" in report


async def engine_tool(name, args, **kwargs):
    return {"findings": [{"info": {"name": "demo", "severity": "high"}}],
            "elapsed_ms": 12}


@pytest.mark.asyncio
async def test_engine_baseline_calls_nuclei():
    r = await run_engine_baseline("http://ctf.local/", engine_tool,
                                  user_id=1, task_id="1")
    assert r["used"] == ["nuclei_scan"]
    assert r["calls"][0]["count"] == 1
