"""PH-01..PH-04 单测：跨步骤占位符解析。

覆盖的是「语义」而不是「实现」：

* 正向：``{{step1.token}}`` 能从**响应体 JSON 的回落层**取到值（``http_request``
  的 observation 只有 ``body_preview`` 字符串，没有 ``token`` 字段——如果只按
  ``data`` 顶层查，正向用例会全红）；
* 负向：未定义引用**不返回空串**，而是 ``error=placeholder_undefined`` + ``available``；
* 稳定：``{{last.body.x}}`` 自引用不崩（深度上限 + 环检测），错误可读；
* 集成：``Executor.execute`` 是唯一注入口，替换发生在 schema 校验之前，
  并且把 ``placeholders_resolved`` 挂到 observation 上供 service 写事件。
"""
from __future__ import annotations

import json

import pytest

from app.runtime import placeholder, step_history
from app.runtime.executor import Executor
from app.runtime.models import DecisionFrame, RoutedTool

STEP1 = {
    "tool": "http_request",
    "ok": True,
    "data": {
        "status": 200,
        "url": "http://127.0.0.1:18191/step1",
        "body_preview": json.dumps({"token": "tok-abc123", "next": "/step2"}),
    },
}
STEP2 = {
    "tool": "http_request",
    "ok": True,
    "data": {
        "status": 200,
        "url": "http://127.0.0.1:18191/step2?token=tok-abc123",
        "body_preview": json.dumps({"session": "sess-xyz789", "next": "/step3"}),
    },
}
SESSION = {"sessions": [{"sessionId": "s1", "cookies": {"sid": "sess-xyz789", "role": "user"}}]}


# --------------------------------------------------------------------------- #
# PH-01 正向：从 body 回落层取字段
# --------------------------------------------------------------------------- #
def test_stepN_field_falls_back_to_body_json():
    args, records = placeholder.resolve_args(
        {"url": "http://127.0.0.1:18191/step2?token={{step1.token}}"},
        history=[STEP1],
    )
    assert args["url"] == "http://127.0.0.1:18191/step2?token=tok-abc123"
    assert len(records) == 1
    rec = records[0]
    assert rec["expr"] == "{{step1.token}}"
    assert rec["placeholder"] == "step1.token"
    # 命中的是 body 层，必须如实标注（否则"值从哪来"不可追）
    assert rec["source"] == "step1.body.token"
    assert rec["value"] == "tok-abc123"
    assert rec["arg"] == "url"


def test_last_url_and_body_shortcuts():
    args, records = placeholder.resolve_args(
        {"url": "{{last.url}}", "body": {"session": "{{last.body.session}}"}},
        history=[STEP1, STEP2],
    )
    assert args["url"] == "http://127.0.0.1:18191/step2?token=tok-abc123"
    assert args["body"] == {"session": "sess-xyz789"}
    assert sorted(r["placeholder"] for r in records) == ["last.body.session", "last.url"]


def test_session_cookie_all_and_single():
    args, records = placeholder.resolve_args(
        {
            "cookies": "{{session.cookie}}",
            "sid": "{{session.cookie.sid}}",
        },
        session=SESSION,
    )
    assert args["sid"] == "sess-xyz789"
    assert args["cookies"] == "sid=sess-xyz789; role=user"
    assert [r["source"] for r in records] == ["session.cookie", "session.cookie.sid"]


def test_nested_json_body_string_is_rewritten_and_stays_string():
    body = json.dumps({"session": "{{last.body.session}}", "code": "1234"})
    args, _ = placeholder.resolve_args({"body": body}, history=[STEP1, STEP2])
    assert isinstance(args["body"], str), "http_request.body 的 schema 是 string，不能变成 dict"
    assert json.loads(args["body"]) == {"session": "sess-xyz789", "code": "1234"}


def test_value_with_quotes_keeps_body_parseable():
    tricky = {
        "tool": "http_request",
        "data": {"body_preview": json.dumps({"echo": 'he said "hi"'})},
    }
    args, _ = placeholder.resolve_args(
        {"body": json.dumps({"q": "{{last.body.echo}}"})}, history=[tricky]
    )
    assert json.loads(args["body"]) == {"q": 'he said "hi"'}


def test_no_placeholder_means_zero_work():
    original = {"method": "GET", "url": "http://x/"}
    args, records = placeholder.resolve_args(original, history=[STEP1])
    assert args == original
    assert records == []


# --------------------------------------------------------------------------- #
# PH-02 负向：未定义不许静默变空串
# --------------------------------------------------------------------------- #
def test_undefined_is_explicit_error_with_available_keys():
    with pytest.raises(placeholder.PlaceholderError) as excinfo:
        placeholder.resolve_args({"url": "{{step9.token}}"}, history=[STEP1])
    err = excinfo.value
    assert err.code == placeholder.CODE_UNDEFINED
    assert "step9.token" in str(err)
    assert "step1.body.token" in err.available
    assert "step1.url" in err.available


def test_undefined_payload_shape_for_executor():
    resolved, records, err = placeholder.resolve_or_error(
        {"url": "{{step1.nope}}"}, history=[STEP1]
    )
    assert resolved is None and records == []
    payload = err.payload()
    assert payload["ok"] is False
    assert payload["error"] == "placeholder_undefined"
    assert payload["available"]
    assert payload["placeholder"] == "step1.nope"


def test_empty_history_last_is_undefined():
    with pytest.raises(placeholder.PlaceholderError) as excinfo:
        placeholder.resolve_args({"url": "{{last.url}}"}, history=[])
    assert excinfo.value.code == placeholder.CODE_UNDEFINED
    assert "没有上一步" in str(excinfo.value)


def test_unknown_root_is_reported():
    with pytest.raises(placeholder.PlaceholderError) as excinfo:
        placeholder.resolve_args({"url": "{{foo.bar}}"}, history=[STEP1])
    assert excinfo.value.code == placeholder.CODE_UNDEFINED
    assert "foo" in str(excinfo.value)


def test_missing_cookie_name_is_reported():
    with pytest.raises(placeholder.PlaceholderError) as excinfo:
        placeholder.resolve_args({"sid": "{{session.cookie.nope}}"}, session=SESSION)
    assert excinfo.value.code == placeholder.CODE_UNDEFINED
    assert "session.cookie.sid" in excinfo.value.available


def test_placeholder_unknown_step_raises():
    # 引用一个根本不存在的步骤（只有 1 步历史）：必须显式报错，不许变成空串。
    with pytest.raises(placeholder.PlaceholderError) as excinfo:
        placeholder.resolve_args({"url": "{{step5.token}}"}, history=[STEP1])
    assert excinfo.value.code == placeholder.CODE_UNDEFINED
    assert "step5" in str(excinfo.value)
    assert "step1.body.token" in excinfo.value.available


def test_placeholder_out_of_window_raises():
    # 步骤 1..5 已滑出最近 20 步的窗口，history_for_placeholders 对这些步位留空表：
    # 引用它们必须报 placeholder_undefined，并说明可能在窗口之外。
    cache = {step: dict(STEP2) for step in range(6, 6 + placeholder.STEP_WINDOW_STEPS)}
    history = step_history.history_for_placeholders(cache=cache)
    assert len(history) == 5 + placeholder.STEP_WINDOW_STEPS
    with pytest.raises(placeholder.PlaceholderError) as excinfo:
        placeholder.resolve_args({"url": "{{step1.body.session}}"}, history=history)
    assert excinfo.value.code == placeholder.CODE_UNDEFINED
    assert "窗口之外" in str(excinfo.value)


def test_placeholder_missing_field_raises():
    # 步骤存在，但它的响应里没有被引用的字段：必须显式报错，不许静默返回空值。
    with pytest.raises(placeholder.PlaceholderError) as excinfo:
        placeholder.resolve_args({"url": "{{step1.session}}"}, history=[STEP1])
    assert excinfo.value.code == placeholder.CODE_UNDEFINED
    assert "step1.session" in str(excinfo.value)
    assert "step1.body.token" in excinfo.value.available


# --------------------------------------------------------------------------- #
# PH-04 循环引用：不崩、可读
# --------------------------------------------------------------------------- #
def test_self_referencing_value_raises_cycle_not_recursion():
    loop = {
        "tool": "http_request",
        "data": {"body_preview": json.dumps({"x": "{{last.body.x}}"})},
    }
    with pytest.raises(placeholder.PlaceholderError) as excinfo:
        placeholder.resolve_args({"url": "{{last.body.x}}"}, history=[loop])
    assert excinfo.value.code == placeholder.CODE_CYCLE
    assert "循环引用" in str(excinfo.value)


def test_mutual_cycle_is_capped_by_depth():
    # step1.x 指向 step2.y，step2.y 又指回 step1.x —— 跨步骤互相引用。
    a = {"data": {"body_preview": json.dumps({"x": "{{last.body.y}}"})}}
    b = {"data": {"body_preview": json.dumps({"y": "{{step1.body.x}}"})}}
    with pytest.raises(placeholder.PlaceholderError) as excinfo:
        placeholder.resolve_args({"url": "{{step1.body.x}}"}, history=[a, b])
    assert excinfo.value.code == placeholder.CODE_CYCLE


# --------------------------------------------------------------------------- #
# PH-03 集成：executor 是唯一注入口
# --------------------------------------------------------------------------- #
def _frame() -> DecisionFrame:
    return DecisionFrame(
        task_id="t-ph",
        current_hypothesis="h1",
        claim="三步链路可自动化",
        required_capability="recon.http",
        next_action="GET /step2",
    )


@pytest.mark.asyncio
async def test_executor_resolves_before_invoke_and_records():
    calls: list[dict] = []

    async def fake_invoke(name, args, ctx=None, **_kwargs):
        calls.append({"name": name, "args": dict(args)})
        return {"status_code": 200, "url": args.get("url", ""), "body": '{"ok":true}'}

    executor = Executor(user_id=0, history=[STEP1], session=SESSION)
    import app.runtime.executor as executor_module

    original = executor_module.invoke_tool
    executor_module.invoke_tool = fake_invoke
    try:
        obs = await executor.execute(
            _frame(),
            [RoutedTool(name="http_request", score=1.0)],
            "http_request",
            {"method": "GET", "url": "http://127.0.0.1:18191/step2?token={{step1.token}}"},
        )
    finally:
        executor_module.invoke_tool = original

    assert calls, "工具必须被真正调用（占位符先于 invoke 解析）"
    assert calls[0]["args"]["url"].endswith("token=tok-abc123")
    assert obs["ok"] is True
    assert obs["placeholders_resolved"][0]["placeholder"] == "step1.token"


@pytest.mark.asyncio
async def test_executor_undefined_placeholder_stops_before_invoke():
    calls: list[dict] = []

    async def fake_invoke(name, args, ctx=None, **_kwargs):  # pragma: no cover - must not run
        calls.append(args)
        return {}

    executor = Executor(user_id=0, history=[STEP1], session=SESSION)
    import app.runtime.executor as executor_module

    original = executor_module.invoke_tool
    executor_module.invoke_tool = fake_invoke
    try:
        obs = await executor.execute(
            _frame(),
            [RoutedTool(name="http_request", score=1.0)],
            "http_request",
            {"method": "GET", "url": "http://127.0.0.1:18191/step2?token={{step3.token}}"},
        )
    finally:
        executor_module.invoke_tool = original

    assert calls == [], "占位符未定义时不许把半成品请求发出去"
    assert obs["ok"] is False
    assert obs["error"] == "placeholder_undefined"
    assert any("step1" in key for key in obs["available"])
