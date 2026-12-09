# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.steps（{{s1.json:field}} 占位符解析）。
# 对应能力现由 **能力缺口**：占位符解析随旧 runner 删除，新链路无对应实现；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""CP-6 多步占位符解析（{{s1.json.id}}）。"""
import json

from app.agents.steps import has_placeholder, resolve_args, resolve_string


def _result(body, status=200, headers=None):
    return {"status": status, "body": json.dumps(body), "headers": headers or {}}


def test_resolve_top_level_field():
    results = [_result({"id": 42})]
    assert resolve_string("id={{s1.json.id}}", results) == "id=42"


def test_resolve_nested_field():
    results = [_result({"data": {"order": {"orderId": "A-9"}}})]
    assert resolve_string("{{s1.json.data.order.orderId}}", results) == "A-9"


def test_resolve_status_and_headers():
    results = [{"status": 201, "body": "x", "headers": {"Location": "/o/1"}}]
    assert resolve_string("{{s1.status}}", results) == "201"
    assert resolve_string("{{s1.headers.Location}}", results) == "/o/1"


def test_unresolved_becomes_empty():
    results = [_result({"id": 1})]
    assert resolve_string("x{{s1.json.missing}}y", results) == "xy"
    assert resolve_string("{{s9.json.id}}", results) == ""
    assert resolve_string("{{s1.json.id}}", []) == ""


def test_resolve_args_recursive():
    results = [_result({"id": 7})]
    args = {
        "url": "https://t/o/{{s1.json.id}}",
        "body": json.dumps({"orderId": "{{s1.json.id}}"}),
        "headers": {"X-Ref": "{{s1.json.id}}"},
        "list": ["{{s1.status}}", 1],
    }
    out = resolve_args(args, results)
    assert out["url"].endswith("/o/7")
    assert '"7"' in out["body"]
    assert out["headers"]["X-Ref"] == "7"
    assert out["list"] == ["200", 1]


def test_has_placeholder():
    assert has_placeholder("{{s1.json.id}}")
    assert has_placeholder({"a": ["{{s2.status}}"]})
    assert not has_placeholder({"a": 1})
