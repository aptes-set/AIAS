# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.web.lfi。
# 对应能力现由 app/agent/construct_tools.py（build_traversal_payloads / judge_traversal），覆盖见 tests/test_construct_tools.py；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""CP-5 · 5.2 LFI / 路径穿越验证单测（离线，含 query/form/header/cookie/path）。"""
from app.agents.web import lfi as L


def test_classify_body_signatures():
    assert L.classify_body("root:x:0:0:root:/root:/bin/bash") == "linux_passwd"
    assert L.classify_body("[extensions]\nfor 16-bit app support") == "win_ini"
    assert L.classify_body("PATH=/usr/bin\nHOME=/root") == "proc_environ"
    assert L.classify_body("<?php echo 1; ?>") == "php_source"


def test_classify_base64_php():
    import base64
    b64 = base64.b64encode(b"<?php echo 'secret'; ?>").decode()
    assert L.classify_body(b64) == "php_source_b64"
    assert L.classify_body("{}") is None


def test_judge_lfi():
    v, conf, _ = L.judge({"status": 200, "body": "root:x:0:0:root:/root:/bin/bash"})
    assert v == "success" and conf >= 0.9
    assert L.judge({"status": 403})[0] == "fail"
    assert L.judge({"status": 404})[0] == "fail"
    assert L.judge({"status": 200, "body": "blocked by waf"})[0] == "fail"
    assert L.judge({"status": 200, "body": "welcome"})[0] == "uncertain"
    assert L.judge({"error": "timeout"})[0] == "uncertain"


def test_payloads_by_os():
    linux = L.payloads(os_name="linux", limit=10)
    windows = L.payloads(os_name="windows", limit=10)
    assert all(("passwd" in p["value"]) or ("proc/self" in p["value"]) for p in linux)
    assert all("win.ini" in p["value"].lower() for p in windows)
    auto = L.payloads(os_name="auto", php=True, limit=20)
    assert any(p["id"] == "php-filter-source" for p in auto)


def test_detect_and_set_param():
    url = "http://t.example/download?file=x&lang=en"
    assert L.detect_param(url) in ("file", "lang")
    assert L.detect_param(url, "lang") == "lang"
    out = L.set_param(url, "file", "../../etc/passwd")
    assert "..%2F..%2Fetc%2Fpasswd" in out
    assert "lang=en" in out


def test_plan_query_mode():
    out = L.plan("http://t.example/download?file=report.pdf 目录穿越", max_branches=4)
    assert out["ok"] is True
    assert out["family"] == "lfi"
    assert out["param"] == "file"
    assert out["inject"] == "query"
    assert len(out["branches"]) == 4
    b = out["branches"][0]
    assert b.judge["kind"] == "lfi"
    assert "etc%2Fpasswd" in b.args["url"] or "etc/passwd" in b.args["url"]


def test_plan_form_mode():
    out = L.plan("http://t.example/download?file=x", inject="form", max_branches=1)
    b = out["branches"][0]
    assert b.args["method"] == "POST"
    assert "application/x-www-form-urlencoded" in b.args["headers"]["Content-Type"]
    assert b.args["body"].startswith("file=")


def test_plan_header_mode():
    out = L.plan("http://t.example/download?file=x", param="X-File",
                 inject="header", max_branches=1)
    assert out["param"] == "X-File"
    assert "X-File" in out["branches"][0].args["headers"]


def test_plan_cookie_mode():
    out = L.plan("http://t.example/download?file=x", param="file",
                 inject="cookie", max_branches=1)
    assert out["branches"][0].args["cookies"]["file"].startswith("..")


def test_plan_path_mode():
    out = L.plan("http://t.example/files?file=x", param="file",
                 inject="path", max_branches=1)
    assert "/files/" in out["branches"][0].args["url"]
    assert "..%2F" in out["branches"][0].args["url"]


def test_plan_php_includes_filter():
    out = L.plan("http://t.example/index.php?page=home include", max_branches=20)
    ids = [(b.args or {}).get("label") for b in out["branches"]]
    assert "lfi:query:php-filter-source" in ids


def test_plan_requires_url_and_param():
    assert L.plan("no url")["ok"] is False
    assert L.plan("http://t.example/?file=x", param="file")["ok"] is True
    assert L.plan("http://t.example/static/page")["ok"] is False
