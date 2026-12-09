"""1B 单测：意图 → 参数编译、空参引导、三振熔断。

覆盖（对应任务书 §三 的入门线与通过线）：
  · 四优先级与 source 取值：from_hint > from_next_action > from_observation > from_target
  · 只填 input_schema 声明过的键
  · invalid_args 返回 hint + available（不是只有 required）
  · 连续 3 次 invalid_args → 路由不再产出该工具 + 写 tool_disabled_for_task
  · frame 没有 args_hint 时行为不变（向后兼容）
"""
from __future__ import annotations

import asyncio
import json

import pytest

from app.runtime import arg_hints, compile_args
from app.runtime.executor import Executor
from app.runtime.models import DecisionFrame, RoutedTool, TaskContext
from app.runtime.service import ReasoningRuntime
from app.runtime.tool_router import ToolRouter

SCHEMA_HTTP = {
    "type": "object",
    "properties": {
        "url": {"type": "string"},
        "method": {"type": "string"},
        "body": {"type": "string"},
    },
    "required": ["url"],
}


def make_frame(*, action: str, args_hint: dict | None = None,
               capability: str = "recon.http") -> DecisionFrame:
    return DecisionFrame(
        task_id="t1", current_hypothesis="H1", claim="claim",
        required_capability=capability, next_action=action,
        args_hint=args_hint or {}, risk="low",
    )


# --------------------------------------------------------------------------- 编译优先级

def test_hint_wins_over_everything():
    frame = make_frame(action="访问 http://next.example/from-action 看看",
                       args_hint={"url": "http://hint.example/x", "method": "POST"})
    args, sources = compile_args.compile_args(
        "http_request", frame, schema=SCHEMA_HTTP,
        target_args={"url": "http://target.example/"},
        observation={"data": {"url": "http://obs.example/y"}},
    )
    assert args["url"] == "http://hint.example/x"
    assert sources["url"] == compile_args.SOURCE_HINT
    assert sources["method"] == compile_args.SOURCE_HINT


def test_next_action_used_when_hint_missing():
    frame = make_frame(action="按 POST 请求 http://next.example/api/v1/orders/7?user_id=8 验证越权")
    args, sources = compile_args.compile_args(
        "http_request", frame, schema=SCHEMA_HTTP,
        target_args={"url": "http://target.example/"},
        observation={"data": {"url": "http://obs.example/y"}},
    )
    assert args["url"] == "http://next.example/api/v1/orders/7?user_id=8"
    assert args["method"] == "POST"
    assert sources["url"] == compile_args.SOURCE_NEXT_ACTION


def test_observation_used_when_action_has_no_url():
    frame = make_frame(action="接着上一步的会话继续看响应差异")
    args, sources = compile_args.compile_args(
        "http_request", frame, schema=SCHEMA_HTTP,
        target_args={"url": "http://target.example/"},
        observation={"data": {"url": "http://obs.example/y"}},
    )
    assert args["url"] == "http://obs.example/y"
    assert sources["url"] == compile_args.SOURCE_OBSERVATION


def test_target_is_last_resort():
    frame = make_frame(action="开始侦察")
    args, sources = compile_args.compile_args(
        "http_request", frame, schema=SCHEMA_HTTP,
        target_args={"url": "http://target.example/", "method": "GET"},
        observation={},
    )
    assert args["url"] == "http://target.example/"
    assert sources["url"] == compile_args.SOURCE_TARGET
    # 方法没有别的来源时也只能来自 target 层
    assert sources["method"] == compile_args.SOURCE_TARGET


def test_only_declared_keys_are_filled():
    frame = make_frame(action="POST http://x.example/a",
                       args_hint={"url": "http://x.example/a", "unexpected": "1"})
    schema = {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]}
    args, _ = compile_args.compile_args("http_request", frame, schema=schema)
    assert args == {"url": "http://x.example/a"}


def test_frame_without_args_hint_still_compiles():
    """向后兼容：旧 frame（没有 args_hint 键）也要走同一套编译。"""
    frame = DecisionFrame(task_id="t1", current_hypothesis="H1", claim="c",
                          required_capability="recon.http",
                          next_action="GET http://a.example/p", risk="low")
    assert frame.args_hint == {}
    args, sources = compile_args.compile_args("http_request", frame, schema=SCHEMA_HTTP)
    assert args["url"] == "http://a.example/p"
    assert sources["url"] == compile_args.SOURCE_NEXT_ACTION


def test_explicit_paths_are_extracted_for_judging():
    """判据 ④ 用：next_action 里显式写出的路径要能被抽出来做匹配。"""
    paths = compile_args.explicit_paths("先看 /api/v1/orders/7?user_id=8 再看 /admin/users")
    assert "/api/v1/orders/7" in paths
    assert "/admin/users" in paths


# --------------------------------------------------------------------------- 空参引导

def test_invalid_args_carries_hint_and_available():
    manifest_schema = {"type": "object", "properties": {"channel_id": {"type": "string"}},
                       "required": ["channel_id"]}
    payload = arg_hints.invalid_args_payload(
        "pivot_exec", manifest_schema, ["$.channel_id: required"],
        available={"url": "http://a.example/", "sessionId": "s-1"},
    )
    assert payload["error"] == "invalid_args"
    assert "必填：channel_id" in payload["hint"]
    assert "可复用" in payload["hint"]
    assert payload["available"]["sessionId"] == "s-1"
    assert payload["example"] == {"channel_id": "<pivot_open 返回的 channel_id>"}


def test_executor_returns_hint_when_args_empty():
    frame = make_frame(action="解析页面 JS")
    routed = [RoutedTool(name="js_extract_apis", score=1.0)]
    out = asyncio.run(Executor().execute(frame, routed, "js_extract_apis", {},
                                         available={"url": "http://a.example/app.js"}))
    assert out["ok"] is False
    assert out["error"] == "invalid_args"
    assert "js_text" in out["hint"]
    assert out["available"]["url"] == "http://a.example/app.js"
    assert out["example"].get("js_text")


# --------------------------------------------------------------------------- 三振熔断

class _Client:
    def __init__(self):
        self.events: list[dict] = []

    async def get_task(self, task_id):
        return {"taskId": task_id, "target": "http://a.example/", "scope": {}, "state": "running"}

    async def get_events(self, task_id, since=0):
        return {"events": list(self.events)}

    async def get_tree(self, task_id):
        return {"attempts": [], "hypotheses": [{"id": "H1", "claim": "c", "status": "open"}]}

    async def append_event(self, task_id, event_type, payload):
        self.events.append({"type": event_type, "payload": payload})
        return {"seq": len(self.events)}

    async def add_evidence(self, task_id, evidence_type, source, summary, payload=None):
        return {"id": "EV-1"}

    async def record_attempt(self, *args, **kwargs):
        return {"duplicate": False}

    async def update_target_model(self, task_id, patch):
        return {}

    async def add_hypothesis(self, task_id, claim, **kwargs):
        return {"id": "H1"}

    async def transition(self, task_id, to_state, **kwargs):
        return {"state": to_state}

    async def put_context(self, task_id, context=None, **kwargs):
        self.context = dict(context or {})
        return {"ok": True}

    async def get_context(self, task_id):
        return {"context": dict(getattr(self, "context", {}))}


class _Reasoner:
    last_usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}

    def __init__(self, capability="crypto.attack"):
        self.capability = capability

    async def decide(self, context):
        # crypto.attack 的 top-1 是 analyze_crypto（required: code_snippet）→ 必然 invalid_args
        return DecisionFrame(task_id=context.task_id, current_hypothesis="H1", claim="c",
                             required_capability=self.capability,
                             next_action="分析这段 JS 里的加密实现", risk="low")


class _Executor:
    """固定返回 invalid_args，用来验证熔断计数。"""

    def __init__(self):
        self.calls = 0

    async def execute(self, *args, **kwargs):
        self.calls += 1
        return {"tool": "analyze_crypto", "ok": False, "error": "invalid_args",
                "summary": "x", "data": {}, "evidence_ids": [], "artifacts": [],
                "hint": "必填：code_snippet；示例：{\"code_snippet\": \"...\"}",
                "available": {"url": "http://a.example/"}, "required": ["code_snippet"]}


def test_three_invalid_args_disable_tool_for_task():
    client = _Client()
    runtime = ReasoningRuntime(reasoner=_Reasoner(), router=ToolRouter(),
                               executor=_Executor(), client=client)
    for _ in range(3):
        asyncio.run(runtime.step("t1"))

    disabled = client.context.get("disabled_tools") or []
    assert "analyze_crypto" in disabled, client.context
    types = [e["type"] for e in client.events]
    assert "tool_disabled_for_task" in types
    assert types.count("invalid_args") == 3
    # 熔断事件里带 streak 与 hint
    event = next(e for e in client.events if e["type"] == "tool_disabled_for_task")
    assert event["payload"]["streak"] == 3
    assert "code_snippet" in event["payload"]["hint"]

    # 第 4 步：路由不再产出该工具（filtered_reasons 里能看到原因）
    before = len(client.events)
    result = asyncio.run(runtime.step("t1"))
    route = [e for e in client.events[before:] if e["type"] == "tool_route"][-1]
    names = [c["name"] for c in route["payload"]["candidates"]]
    assert "analyze_crypto" not in names
    assert any("disabled_after_invalid_args" in str(r)
               for r in route["payload"]["filtered_reasons"])
    assert result["tool"] != "analyze_crypto"


def test_compiled_args_event_has_sources():
    client = _Client()
    runtime = ReasoningRuntime(reasoner=_Reasoner("recon.http"), router=ToolRouter(),
                               executor=_Executor(), client=client)
    asyncio.run(runtime.step("t1"))
    event = next(e for e in client.events if e["type"] == "compiled_args")
    payload = event["payload"]
    assert payload["tool"] in ("http_request", "browser_capture")
    assert payload["sources"], payload
    assert set(payload["sources"].values()) <= set(compile_args.SOURCES)
    assert json.dumps(payload["args"], ensure_ascii=False)
