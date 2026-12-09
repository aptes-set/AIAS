# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.steps + web.upload.plan。
# 对应能力现由 占位符解析随旧 runner 删除；上传判定见 app/agent/construct_tools.py，覆盖见 tests/test_construct_tools.py；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""CP-5 补强：从 HTML 表单提取 CSRF（{{s1.html:name}}）。"""
import json

from app.agents.steps import resolve_args, resolve_string

HTML = """
<form><input type="hidden" name="csrf_token" value="tok-abc" />
<input value="v2" name="other" /></form>
"""


def _result(body=HTML, status=200):
    return {"status": status, "body": body}


def test_html_placeholder_both_attribute_orders():
    results = [_result()]
    assert resolve_string("{{s1.html:csrf_token}}", results) == "tok-abc"
    assert resolve_string("{{s1.html:other}}", results) == "v2"
    assert resolve_string("{{s1.html:missing}}", results) == ""


def test_html_placeholder_inside_multipart_body():
    results = [_result()]
    body = (
        '--B\r\nContent-Disposition: form-data; name="csrf_token"\r\n\r\n'
        "{{s1.html:csrf_token}}\r\n--B--\r\n"
    )
    out = resolve_args({"body": body, "label": "upload"}, results)
    assert "tok-abc" in out["body"]
    assert "{{" not in out["body"]


def test_html_placeholder_with_json_placeholders():
    results = [_result(), _result(json.dumps({"id": 7}))]
    out = resolve_string("{{s2.json.id}}-{{s1.html:csrf_token}}", results)
    assert out == "7-tok-abc"


def test_html_template_with_placeholder_changes_strategy():
    """上传 planner 在 CSRF 为空时生成 {{s1.html:...}} 占位。"""
    from app.agents.web import upload as U

    html = ('<form action="/upload.php" enctype="multipart/form-data">'
            '<input type="hidden" name="csrf_token" value="" />'
            '<input type="file" name="f" /></form>')
    out = U.plan("POST https://t.example/upload.php " + html, marker="M", max_branches=1)
    branch = out["branches"][0]
    assert "{{s1.html:csrf_token}}" in branch.steps[1]["args"]["body"]
