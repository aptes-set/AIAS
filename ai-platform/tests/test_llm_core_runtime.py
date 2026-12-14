from app.agent.report import finalize_from_task
from app.agent.flags import extract_flags, has_flag_candidate
from app.agent.tree import (
    add_hypothesis, fingerprint, initial_tree, next_hypothesis, record_attempt,
)
from app.agent.utility_tools import dispatch
from types import SimpleNamespace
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


def test_tree_duplicate_is_recorded_and_does_not_exhaust_hypothesis():
    # S2-05 语义变更：duplicate 是"记录 + 不终止"，不再把假设打成 exhausted/dead。
    tree = initial_tree("http://target/", "找flag")
    args = {"method": "GET", "url": "http://target/"}
    first = record_attempt(tree, "http_request", args, status="failed")
    second = record_attempt(tree, "http_request", args, status="failed")
    assert first["fingerprint"] == second["fingerprint"]
    assert second["status"] == "duplicate"
    assert tree["hypotheses"][0]["status"] != "exhausted"
    assert tree["hypotheses"][0]["status"] in ("open", "verifying")
    record = [d for d in tree.get("duplicates", []) if d.get("fingerprint") == first["fingerprint"]]
    assert record, "duplicate 必须留下可查记录"
    assert record[0]["occurrences"] >= 1
    assert tree["stats"]["duplicates"] == 1


def test_finalize_from_task_always_returns_report():
    out = finalize_from_task(_Task(), "用户主动停止")
    assert "收尾原因" in out
    assert "五位一体" in out
    assert "42" in out


def test_captcha_form_fields_are_parsed():
    from app.collector.captcha import detect_captcha

    html = '''<form method="POST" action="/contact">
      <input type="hidden" name="csrfmiddlewaretoken" value="abc">
      <input name="captcha_0">
      <img src="/captcha/image/123/">
    </form>'''
    out = detect_captcha(SimpleNamespace(url="http://x/contact", status=200, body=html))
    assert out is not None
    assert out["payload"]["formMethod"] == "POST"
    assert out["payload"]["formAction"] == "/contact"
    assert out["payload"]["formFields"]["csrfmiddlewaretoken"] == "abc"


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
    # P12-D：攻击链只接受 confirmed + evidence_ids 的发现（旧实现无条件建链）
    r = await dispatch("attack_chain_build", {
        "target": "http://example/",
        "findings": [{"id": "f1", "vuln_type": "idor", "location": "/api/a",
                      "title": "IDOR", "severity": "high",
                      "status": "confirmed", "evidence_ids": ["e1"]}],
    })
    assert r["ok"] is True
    assert r["chain"]["steps"]
    assert r["chain"]["steps"][0]["evidence_ids"] == ["e1"]

    refused = await dispatch("attack_chain_build", {
        "target": "http://example/",
        "findings": [{"id": "f2", "title": "IDOR", "confidence": 0.9}],
    })
    assert refused["ok"] is False
    assert "confirmed" in refused["reason"]


def test_three_failures_mark_hypothesis_exhausted_and_pick_next():
    tree = initial_tree("http://target/", "find flag")
    h2 = add_hypothesis(tree, "try the second attack surface", dimension="pivot")
    for i in range(3):
        record_attempt(tree, "http_request", {"url": f"http://target/{i}"},
                       hypothesis_id="H1", status="failed")
    h1 = next(h for h in tree["hypotheses"] if h["id"] == "H1")
    assert h1["status"] == "exhausted"
    assert h1["failure_count"] == 3
    assert next_hypothesis(tree)["id"] == h2["id"]


def test_success_resets_failure_count():
    tree = initial_tree("http://target/", "find flag")
    record_attempt(tree, "http_request", {"url": "http://target/a"},
                   hypothesis_id="H1", status="failed")
    record_attempt(tree, "http_request", {"url": "http://target/b"},
                   hypothesis_id="H1", status="success")
    h1 = next(h for h in tree["hypotheses"] if h["id"] == "H1")
    assert h1["failure_count"] == 0
    assert h1["status"] == "verifying"


def test_flag_extraction_is_brand_agnostic():
    text = "SXLAB1{abcd} SXLAC{defg} DASCTF{ghij} flag{jklm}"
    flags = extract_flags(text)
    assert "SXLAB1{abcd}" in flags
    assert "SXLAC{defg}" in flags
    assert "DASCTF{ghij}" in flags
    assert "flag{jklm}" in flags
    assert has_flag_candidate("NEWBRAND{1234}") is True


def test_flag_extraction_uses_hint_prefix():
    assert extract_flags("SXLAC{abcd}", "请找 SXLAC{...}")[0].startswith("SXLAC")
    assert extract_flags("no braces here", "SXLAC{...}") == []
