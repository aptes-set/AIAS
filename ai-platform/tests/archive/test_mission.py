# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.mission / research_bridge。
# 对应能力现由 旧 mission 编排已删；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""Mission Control routing tests."""
from app.agents.mission import build_mission, mission_event
from app.agents.research_bridge import analyze_research


def _baseline(body: str = "<html><form action='/login'><input name='user'></form></html>",
              server: str = "nginx/1.24"):
    return {"status": 200, "headers": {"Server": server}, "body": body}


def test_flag_mission_enables_ctf_and_playbooks():
    m = build_mission("找到网站里面的flag", "http://ctf.local/", _baseline())
    assert m["mode"] == "ctf"
    assert m["capabilities"]["flag_hunter"] is True
    assert m["capabilities"]["phar_playbook"] is True
    assert m["budget"]["max_exploits"] >= 4
    assert "CTF" in m["prompt"]
    assert mission_event(m)["type"] == "mission"


def test_source_mission_enables_research():
    m = build_mission("审计源码找 0day，看看 patch diff",
                      "http://src.local/", _baseline("<?php system($_GET['cmd']); ?>"))
    assert m["mode"] == "research"
    assert m["capabilities"]["research"] is True
    assert m["capabilities"]["code_audit"] is True


def test_plain_mission_uses_strategy_and_surface():
    m = build_mission("测试登录和订单越权", "http://app.local/",
                      _baseline("<form action='/order' method='post'>"
                                "<input name='order_id'></form>"))
    assert m["mode"] == "pentest"
    assert m["families"]
    assert m["surface"]["endpoints"] >= 1
    assert m["capabilities"]["engine"] is True


def test_fingerprint_detected():
    m = build_mission("test", "http://app.local/", _baseline(server="nginx/1.24"))
    assert any(f["product"] == "nginx" for f in m["fingerprints"])


def test_research_bridge_taint():
    body = ("<html><form action='/login'><input name='user'></form>"
            "<script>var q = location.search; document.write(q);</script></html>")
    r = analyze_research("http://app.local/", _baseline(body))
    assert r["surface"]["endpoints"] >= 1
    assert r["taint"]["flow_count"] >= 1
