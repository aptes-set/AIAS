"""B3（N-39）：跨步骤占位符摘要落 ``task_context``，重启后可续。

任务书 B3 的三条单测（对应验收 A3-1）：

① 写：一步跑完，``task_context.context.step_history`` 里有这一条摘要
   （``{step, url, method, status, keys}``、不落响应体全文、单条 ≤2KB、
   与 ``tried_actions`` 并存且按 step 覆盖而不是追加）
② 回读：**模拟进程重启**（换一个 ``ReasoningRuntime`` 实例 = 内存缓存清空），
   下一步的 ``{{step1.url}}`` 仍被解析成第 1 步的真实 URL，没有
   ``placeholder_undefined``（对应验收 A3-3 的自动化版本）
③ 裁剪到 20：跑 25 步后 ``step_history`` 只剩最近 20 条（步号 6..25），
   且越界引用（窗口外的 ``{{stepN.x}}``）显式报 ``placeholder_undefined``
   而不是给出别的步的错值（对应验收 A3-4）

不依赖真容器/真 LLM/真网络：backend 用 FakeClient，工具调用用 monkeypatch 掉的
``invoke_tool``（占位符解析走**真的** ``app.runtime.executor.Executor``）。

红线自证：本文件只读 service/executor，不碰 ``models.py`` / ``compile_args`` /
``arg_hints`` / ``tool_router`` 评分 / spec。
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.runtime import executor as executor_module  # noqa: E402
from app.runtime import placeholder, step_history  # noqa: E402
from app.runtime.models import DecisionFrame, RoutedTool  # noqa: E402
from app.runtime.service import ReasoningRuntime  # noqa: E402
from app.runtime.tool_router import RouteOutcome  # noqa: E402

TITLE = "订单列表"


# --------------------------------------------------------------------------
# 桩：backend / reasoner / router / 工具调用（都不碰网络）
# --------------------------------------------------------------------------


class FakeClient:
    """最小 backend 桩：task / events / tree / evidence / context（V26）。"""

    def __init__(self, task_id: str = "t1") -> None:
        self.task_id = task_id
        self.task = {"taskId": task_id, "target": "https://app.example",
                     "state": "running", "scope": {}}
        self.tree = {"hypotheses": [{"id": "h1", "claim": "根假设", "status": "open"}],
                     "attempts": [], "target": {}}
        self.appended: list[dict] = []
        self.state = {"steps": 0, "seconds_spent": 0, "tokens_spent": 0, "context": {}}

    async def get_task(self, task_id):
        return json.loads(json.dumps(self.task))

    async def get_events(self, task_id, since=0):
        return {"events": json.loads(json.dumps(self.appended))}

    async def get_tree(self, task_id):
        return json.loads(json.dumps(self.tree))

    async def append_event(self, task_id, event_type, payload):
        self.appended.append({"type": event_type,
                              "payload": json.loads(json.dumps(payload, default=str))})
        return {"seq": len(self.appended)}

    async def add_evidence(self, task_id, evidence_type, source, summary, payload=None):
        return {"id": "EV-1", "type": evidence_type, "source": source, "summary": summary}

    async def update_target_model(self, task_id, patch):
        return {"target": patch}

    async def add_hypothesis(self, task_id, claim, **kwargs):
        item = {"id": f"h{len(self.tree['hypotheses']) + 1}", "claim": claim, **kwargs}
        self.tree["hypotheses"].append(item)
        return item

    async def record_attempt(self, task_id, hypothesis_id, tool, fingerprint, status,
                             evidence_ids=None, args_hash=None, result_hash=None,
                             duplicate_of=None):
        self.tree["attempts"].append({"id": f"a{len(self.tree['attempts']) + 1}",
                                      "tool": tool, "status": status,
                                      "fingerprint": fingerprint})
        return {"duplicate": status == "duplicate",
                "attempt_id": f"a{len(self.tree['attempts'])}"}

    async def verify_hypothesis(self, *args, **kwargs):
        return {"id": "f1"}

    async def transition(self, task_id, to_state, **kwargs):
        self.task["state"] = to_state
        return {"state": to_state}

    async def get_context(self, task_id):
        return json.loads(json.dumps(self.state))

    async def put_context(self, task_id, *, context=None, **kwargs):
        if context is not None:
            # 后端语义：PUT 带 context 就是整块替换（所以 service 必须写合并后的 dict）
            self.state["context"] = json.loads(json.dumps(context))
        for key in ("steps", "seconds_spent", "tokens_spent"):
            if kwargs.get(key) is not None:
                self.state[key] = int(kwargs[key])
        return json.loads(json.dumps(self.state))


class FakeReasoner:
    """一步一个 frame；不调 LLM。"""

    def __init__(self) -> None:
        self.last_usage = {"prompt_tokens": 1, "completion_tokens": 1}
        self.calls = 0

    async def decide(self, context, tried_actions=None):
        self.calls += 1
        return DecisionFrame(
            task_id=context.task_id,
            current_hypothesis="h1",
            claim="订单接口可能越权",
            required_capability="recon.http",
            next_action=f"采集第 {self.calls} 组基线响应",
            decision="continue",
        )


class FakeRouter:
    def route_detailed(self, frame, context, history=None, exclude=None, **_kwargs):
        return RouteOutcome(tools=[RoutedTool(name="http_request", score=1.0)],
                            filtered_reasons=[])


def _install_fake_tool(monkeypatch) -> list[dict]:
    """把 ``invoke_tool`` 换成纯本地桩：返回一个像 http_request 的响应。"""
    calls: list[dict] = []

    async def fake_invoke(name, args, ctx=None, *, policies=None):
        calls.append({"tool": name, "args": json.loads(json.dumps(args, default=str))})
        url = str((args or {}).get("url") or "")
        return {
            "status_code": 200,
            "url": url,
            "headers": {"content-type": "application/json"},
            "body_preview": json.dumps({"token": f"tok-{len(calls)}", "title": TITLE},
                                       ensure_ascii=False),
            "summary": f"200 {url}",
        }

    monkeypatch.setattr(executor_module, "invoke_tool", fake_invoke)
    return calls


def _runtime(client: FakeClient) -> ReasoningRuntime:
    return ReasoningRuntime(reasoner=FakeReasoner(), router=FakeRouter(),
                            executor=executor_module.Executor(user_id=0), client=client)


def _step(runtime: ReasoningRuntime, url: str, method: str = "GET") -> dict:
    return asyncio.run(runtime.step("t1", tool_args={"url": url, "method": method}))


# --------------------------------------------------------------------------
# ① 写：每步结束把 observation 摘要落进 task_context.context.step_history
# --------------------------------------------------------------------------


def test_step_writes_summary_into_task_context(monkeypatch):
    calls = _install_fake_tool(monkeypatch)
    client = FakeClient()
    runtime = _runtime(client)

    _step(runtime, "https://app.example/api/orders")

    stored = client.state["context"]["step_history"]
    assert len(stored) == 1, "一步一条摘要"
    entry = stored[0]
    assert entry["step"] == 1
    assert entry["url"] == "https://app.example/api/orders", "url 取工具实际打到的地址"
    assert entry["method"] == "GET"
    assert entry["status"] == 200
    assert "status" in entry["keys"] and "body_preview" in entry["keys"], \
        "keys 是 data 顶层键名，告诉模型哪些字段可引用"
    # 任务书 B3 步骤 3：不落响应体全文
    assert "body_preview" not in entry
    assert "token" not in json.dumps(entry, ensure_ascii=False), "响应体字段值一律不落盘"
    assert len(json.dumps(entry, ensure_ascii=False).encode("utf-8")) <= step_history.ENTRY_BYTES

    # 与 action_memory 的 tried_actions 并存：两个不同的 key，互不覆盖
    actions = client.state["context"]["tried_actions"]
    assert actions and actions[0]["action"].startswith("http_request GET")
    assert entry["url"] in actions[0]["action"]

    # 第二步：两条摘要，且 tried_actions 也还是两条（没有谁把谁写没）
    _step(runtime, "https://app.example/api/orders/2")
    stored = client.state["context"]["step_history"]
    assert [item["step"] for item in stored] == [1, 2]
    assert calls[-1]["args"]["url"] == "https://app.example/api/orders/2"
    assert len(client.state["context"]["tried_actions"]) == 2

    # 同一步重复执行 → 覆盖而不是追加（模块级也能验证，不依赖 runtime 的指纹拒绝）
    state = step_history.record(step_history.empty_state(),
                                {"step": 1, "url": "https://a.example/first", "method": "GET",
                                 "status": 200, "keys": ["status"]})
    state = step_history.record(state,
                               {"step": 1, "url": "https://a.example/second", "method": "POST",
                                "status": 500, "keys": ["status"]})
    assert len(state) == 1, "同 step 只能留一条"
    assert state[0]["url"] == "https://a.example/second"
    assert state[0]["status"] == 500
    assert state[0]["method"] == "POST"


# --------------------------------------------------------------------------
# ② 回读：模拟进程重启（内存缓存清空）后仍能解析 {{step1.url}}
# --------------------------------------------------------------------------


def test_restart_rebuilds_history_from_context(monkeypatch):
    calls = _install_fake_tool(monkeypatch)
    client = FakeClient()
    first = _runtime(client)
    _step(first, "https://app.example/api/orders")

    # 进程重启：新实例 = 新的内存缓存（旧实例的 _step_history 不会跟过来）
    restarted = _runtime(client)
    assert restarted._step_history == {}, "重启后内存缓存必须是空的（否则测不到回读）"

    # 直接验证"从 context 重建 history"这一步
    entries = step_history.load_state(client.state["context"])
    rebuilt = step_history.history_for_placeholders(entries)
    assert len(rebuilt) == 1
    resolved, records = placeholder.resolve_args(
        {"url": "{{step1.url}}/detail"}, history=rebuilt
    )
    assert resolved["url"] == "https://app.example/api/orders/detail"
    assert records[0]["source"] == "step1.url"

    # 端到端：重启后的第 2 步真的把 {{step1.url}} 解析成第 1 步的真实 URL
    observation = _step(restarted, "{{step1.url}}/detail")
    assert observation["observation"].get("error") != placeholder.CODE_UNDEFINED
    assert calls[-1]["args"]["url"] == "https://app.example/api/orders/detail"

    # 重启后的这一步自己也进了 context（可继续滚动）
    assert [item["step"] for item in client.state["context"]["step_history"]] == [1, 2]


# --------------------------------------------------------------------------
# ③ 裁剪到 20 + 越界引用显式报错（不给错值）
# --------------------------------------------------------------------------


def test_prunes_to_20_and_out_of_window_raises(monkeypatch):
    _install_fake_tool(monkeypatch)
    client = FakeClient()
    runtime = _runtime(client)
    for index in range(1, 26):
        _step(runtime, f"https://app.example/api/orders/{index}")

    stored = client.state["context"]["step_history"]
    assert len(stored) == step_history.MAX_ENTRIES == 20, "上限 20 条"
    assert [item["step"] for item in stored] == list(range(6, 26)), "裁掉最早的 5 步，留最近 20"
    assert all(len(json.dumps(item, ensure_ascii=False).encode("utf-8"))
               <= step_history.ENTRY_BYTES for item in stored), "单条 ≤2KB"
    assert all(item["url"] for item in stored), "每条都带 url"

    # 回读后按**步号**对齐：第 20 步就是第 20 步，不是"窗口里第 15 条"
    rebuilt = step_history.history_for_placeholders(stored)
    url, _ = placeholder.resolve_args({"url": "{{step20.url}}"}, history=rebuilt)
    assert url["url"] == "https://app.example/api/orders/20", "下标必须按步号铺位"

    # 越界（窗口外的步）→ 显式 placeholder_undefined，不给别的步的错值
    with pytest.raises(placeholder.PlaceholderError) as excinfo:
        placeholder.resolve_args({"url": "{{step5.url}}"}, history=rebuilt)
    assert excinfo.value.code == placeholder.CODE_UNDEFINED

    # A3-4 的具体反例：窗口 = 第 19..38 步时，{{step18.x}} 必须报错
    window = [{"step": step, "url": f"https://app.example/s{step}", "method": "GET",
               "status": 200, "keys": ["status", "url"]} for step in range(19, 39)]
    narrowed = step_history.history_for_placeholders(window)
    with pytest.raises(placeholder.PlaceholderError) as excinfo:
        placeholder.resolve_args({"url": "{{step18.url}}"}, history=narrowed)
    assert excinfo.value.code == placeholder.CODE_UNDEFINED
    assert "step18" in str(excinfo.value), "错误信息要指出是哪个表达式，便于模型自我纠正"
    # 同一份窗口里，窗口内的引用照旧可用
    inside, _ = placeholder.resolve_args({"url": "{{step38.url}}"}, history=narrowed)
    assert inside["url"] == "https://app.example/s38"
