from app.agent.report import finalize_from_task
from app.agent.tree import fingerprint, initial_tree, record_attempt
from app.agent.utility_tools import dispatch
import pytest


class _Task:
    hint = "拿到flag"
    events = [
        {"type": "thinking", "content": "正在分析业务逻辑"},
        {"type": "tool_call", "name": "http_request"},
        {"type": "tool_result", "result": {"exchange_id": "42"}},
    ]
    hypotheses = []
    report = None


def test_tree_duplicate_marks_hypothesis_dead():
    tree = initial_tree("http://target/", "找flag")
    args = {"method": "GET", "url": "http://target/"}
    first = record_attempt(tree, "http_request", args, status="failed")
    second = record_attempt(tree, "http_request", args, status="failed")
    assert first["fingerprint"] == second["fingerprint"]
    assert second["status"] == "duplicate"
    assert tree["hypotheses"][0]["status"] == "dead"
    assert tree["stats"]["duplicates"] == 1


def test_finalize_from_task_always_returns_report():
    out = finalize_from_task(_Task(), "用户主动停止")
    assert "收尾原因" in out
    assert "五位一体" in out
    assert "42" in out


def test_fingerprint_is_stable_for_dict_order():
    assert fingerprint("http_request", {"a": 1, "b": 2}) == fingerprint(
        "http_request", {"b": 2, "a": 1})


def test_finalize_recovers_flag_and_verified_tree():
    t = _Task()
    t.tree = {"target": {"url": "http://target/"}, "hypotheses": [
        {"id": "H1", "claim": "forged admin jwt", "status": "verified",
         "evidence_ids": ["42"]}]}
    t.events = [{"type": "thinking", "content": "found SXLAB{admin_via_forged_jwt}"},
                {"type": "tool_result", "result": {"exchange_id": "42"}}]
    out = finalize_from_task(t, "用户主动停止")
    assert "SXLAB{admin_via_forged_jwt}" in out
    assert "forged admin jwt" in out
    assert "42" in out


@pytest.mark.asyncio
async def test_cve_tools_are_queryable():
    r = await dispatch("cve_search", {"keyword": "log4j", "limit": 2})
    if r.get("error"):
        pytest.skip(f"CVE database unavailable: {r['error']}")
    assert r["ok"] is True
    assert r["count"] >= 1
    assert r["results"][0]["cve_id"].startswith("CVE-")


@pytest.mark.asyncio
async def test_attack_chain_tool_returns_steps():
    r = await dispatch("attack_chain_build", {
        "target": "http://example/",
        "findings": [{"vuln_type": "idor", "location": "/api/a",
                      "title": "IDOR", "confidence": 0.9}],
    })
    assert r["ok"] is True
    assert r["chain"]["steps"]
