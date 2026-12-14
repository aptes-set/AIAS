"""WIRING(60)：`runtime/exploration.py` 与 `runtime/payload_index.py` 的**调用**接线。

门禁只查 "有没有被 import"。这组用例回答的是另一个问题：生产代码路径（
`ReasoningRuntime.step()`）到底有没有真的用它们，且副作用能不能被看见。

具体证明两件事：

1. **exploration → 意图图**：每步决策前 `add_intent` 建节点、`claim_intent` 拿
   owner/lease/fencing，执行期开/关一条 activity，收口时 `compare_and_set_intent_state`
   把 running CAS 到 done。用例直接读图：intent 数、activity 数、节点 payload 字段、
   claim 边、终态。
2. **payload_index → 取参**：注入族工具、用户没显式给 payload 时，`step()` 会调用
   `PayloadIndex.lookup`（这里 monkeypatch 计数），命中就把**索引里的** payload 和
   行 id（`payload_ref`）放进 args。注入一份真索引来证明值确实来自库里，而不是别处
   写死的常量。

反向用例同样要真：索引为空 → 回落即兴构造（`payload_ref` 缺省、args 仍可用、
`FALLBACK_HINT` 落事件）；图构造失败 → step 照常返回结果，降级原因进事件与返回值
（不许静默 try/except）。

所有 double 都是 Fake*：确定性、无网络、无 redis、无真 LLM。
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.payload import payload_dict as payload_dict_module  # noqa: E402
from app.runtime import exploration as exploration_module  # noqa: E402
from app.runtime import payload_index as payload_index_module  # noqa: E402
from app.runtime.models import RoutedTool  # noqa: E402
from app.runtime.reasoner import Reasoner  # noqa: E402
from app.runtime.service import ReasoningRuntime, _target_fingerprint  # noqa: E402
from app.runtime.tool_router import RouteOutcome  # noqa: E402

TARGET = "https://app.example"


# --------------------------------------------------------------------------
# Fake doubles
# --------------------------------------------------------------------------


class FakeLLM:
    """确定性 LLM 桩：返回一帧合法决策，capability 可配置。"""

    def __init__(self, capability: str = "recon.http"):
        self.available = True
        self.model = "fake-llm"
        self.capability = capability
        self.calls: list[dict] = []

    async def chat_json(self, system_prompt: str, user_payload: dict) -> dict:
        self.calls.append({
            "system": system_prompt,
            "payload": json.loads(json.dumps(user_payload, ensure_ascii=False, default=str)),
        })
        return {
            "current_hypothesis": "h1",
            "claim": "目标存在可验证的注入边界",
            "required_capability": self.capability,
            "next_action": "对 search 参数做一次注入验证",
            "decision": "continue",
        }


class FakeRouter:
    """只返回指定工具，避免用例依赖真实 manifest 注册表的排序。"""

    def __init__(self, *names: str):
        self.names = list(names or ("http_request",))

    def route_detailed(self, frame, context, history=None, exclude=None, **_kwargs):
        return RouteOutcome(
            tools=[RoutedTool(name=name, score=1.0) for name in self.names],
            filtered_reasons=[],
        )


class FakeExecutor:
    """记录真实传入的 args，并返回固定 observation。"""

    def __init__(self, observation: dict | None = None):
        self.calls: list[dict] = []
        self.observation = observation or {
            "tool": "http_request", "ok": True, "summary": "HTTP 200 基线",
            "data": {}, "verified": False, "evidence_ids": [], "artifacts": [],
        }

    async def execute(self, frame, routed, tool, args, approved=None, available=None, **_kwargs):
        self.calls.append({"tool": tool, "args": json.loads(json.dumps(args, default=str))})
        return dict(self.observation, tool=tool)


class FakeClient:
    """Backend TaskRuntime 桩：只实现 runtime 用到的那几个端点。"""

    def __init__(self, task_id: str = "t1"):
        self.task_id = task_id
        self.task = {"taskId": task_id, "target": TARGET, "state": "running", "scope": {}}
        self.tree = {
            "hypotheses": [{"id": "h1", "claim": "根假设", "status": "open",
                            "confidence": 0.5, "failure_count": 0}],
            "attempts": [],
            "target": {"tech_stack": ["nginx"]},
        }
        self.events: list[dict] = []
        self.appended: list[dict] = []
        self.evidence: list[dict] = []
        # V26 task_context：动作记忆/停滞计数落这里，跨 step 递增（真实后端同形）。
        self.state = {"steps": 0, "seconds_spent": 0, "tokens_spent": 0, "context": {}}

    async def get_task(self, task_id):
        return dict(self.task)

    async def get_events(self, task_id, since=0):
        return {"events": list(self.events)}

    async def get_tree(self, task_id):
        return json.loads(json.dumps(self.tree))

    async def append_event(self, task_id, event_type, payload):
        record = {"type": event_type, "payload": payload}
        self.appended.append(record)
        self.events.append(record)
        return {"seq": len(self.appended)}

    async def add_evidence(self, task_id, evidence_type, source, summary, payload=None):
        item = {"id": f"EV-{len(self.evidence) + 1}", "type": evidence_type,
                "source": source, "summary": summary}
        self.evidence.append(item)
        return item

    async def update_target_model(self, task_id, patch):
        return {"target": patch}

    async def add_hypothesis(self, task_id, claim, **kwargs):
        item = {"id": f"h{len(self.tree['hypotheses']) + 1}", "claim": claim,
                "status": kwargs.get("status", "open")}
        self.tree["hypotheses"].append(item)
        return item

    async def record_attempt(self, task_id, hypothesis_id, tool, fingerprint, status,
                             evidence_ids=None, args_hash=None, result_hash=None,
                             duplicate_of=None):
        self.tree["attempts"].append({"id": f"a{len(self.tree['attempts']) + 1}",
                                      "tool": tool, "status": status,
                                      "fingerprint": fingerprint})
        return {"duplicate": status == "duplicate"}

    async def verify_hypothesis(self, *args, **kwargs):
        return {"id": "f1"}

    async def transition(self, task_id, to_state, **kwargs):
        self.task["state"] = to_state
        return {"state": to_state}

    async def get_context(self, task_id):
        return json.loads(json.dumps(self.state))

    async def put_context(self, task_id, *, context=None, steps=None,
                          seconds_spent=None, tokens_spent=None):
        if context is not None:
            self.state["context"] = json.loads(json.dumps(context))
        if steps is not None:
            self.state["steps"] = int(steps)
        return json.loads(json.dumps(self.state))


def _runtime(client: FakeClient, *, tools: tuple[str, ...] = ("http_request",),
             capability: str = "recon.http",
             observation: dict | None = None) -> ReasoningRuntime:
    return ReasoningRuntime(
        reasoner=Reasoner(FakeLLM(capability)),
        router=FakeRouter(*tools),
        executor=FakeExecutor(observation),
        client=client,
    )


def _events(client: FakeClient, kind: str) -> list[dict]:
    return [event["payload"] for event in client.appended if event["type"] == kind]


# --------------------------------------------------------------------------
# 1) exploration：每步真的在图上留下 intent + activity
# --------------------------------------------------------------------------


def test_step_records_intent_and_activity_nodes_in_exploration_graph():
    client = FakeClient()
    runtime = _runtime(client)

    first = asyncio.run(runtime.step("t1", user_intent="先取基线"))
    second = asyncio.run(runtime.step("t1"))

    graph = runtime._exploration_graphs["t1"]
    # 不是"import 了就算"：图里真的多出两条 intent、两条 activity。
    assert graph.intent_count() == 2
    assert graph.activity_count() == 2
    intents = graph.list_intents()
    assert [node.payload["step"] for node in intents] == [1, 2]
    # 每个 intent 恰好一条 activity（节点 id 会因 owner 节点跳号，所以按 id 集合比）。
    assert set(graph.activity_by_intent()) == {node.id for node in intents}
    assert set(graph.activity_by_intent().values()) == {1}
    assert graph.stats()["intent"] == 2

    # 节点 payload 带的是本步的真实输入（步号、任务、目标、用户意图）。
    first_intent = intents[0]
    assert first_intent.payload["step"] == 1
    assert first_intent.payload["task_id"] == "t1"
    assert first_intent.payload["target"] == TARGET
    assert first_intent.payload["user_intent"] == "先取基线"
    assert "step 1" in first_intent.payload["summary"]

    # activity 行上也留了真实工具名与关闭时间（不是开完就扔）。
    rows = graph.activity_last(intent_id=first_intent.id, limit=5)
    assert rows and rows[0]["tool"] == "http_request"
    assert rows[0]["kind"] == "reasoning_step"
    assert rows[0]["closed_at"] is not None

    # step() 的返回值把落点带出来，测试/审计不用去翻图对象。
    assert first["exploration"]["intent_id"] == first_intent.id
    assert second["exploration"]["intent_id"] == intents[1].id
    assert first["exploration"]["state"] == "done"
    assert first["exploration"]["claimed"] is True
    assert first["exploration"]["cas_done"] is True
    assert first["exploration"]["degraded"] == ""


def test_intent_claim_and_cas_use_the_existing_state_machine():
    client = FakeClient()
    runtime = _runtime(client)

    result = asyncio.run(runtime.step("t1"))

    graph = runtime._exploration_graphs["t1"]
    # claim 真的发生过：CLAIM / LEASE 边 + fencing token 已被 claim 抬过。
    kinds = [edge.rel for edge in graph.edges()]
    assert exploration_module.EdgeKind.CLAIM in kinds
    assert exploration_module.EdgeKind.LEASE in kinds
    intent = graph.get_intent(result["exploration"]["intent_id"])
    assert intent.fencing_token == 1
    # CAS 收口到 done（terminal 状态会清 owner，留下 completed_at）。
    assert intent.state is exploration_module.IntentState.DONE
    assert intent.completed_at is not None
    assert intent.owner == ""
    # 图事件的流水里能看到 add/claimed/done 三个真实动作（done = CAS 的落点）。
    events = [event["event"] for event in graph._events]
    assert "intent_added" in events
    assert "claimed" in events
    assert "done" in events
    # running 的意图一个都不剩（没有僵尸意图）。
    assert graph.intent_count("running") == 0


# --------------------------------------------------------------------------
# 2) payload_index：取参路径真的查库，并用库里的弹药
# --------------------------------------------------------------------------


def _spy_lookup(monkeypatch) -> list[dict]:
    calls: list[dict] = []
    real = payload_index_module.PayloadIndex.lookup

    def spy(self, cls, ctx=None, target_fp=None, **kwargs):
        calls.append({"cls": cls, "ctx": ctx, "target_fp": target_fp})
        return real(self, cls, ctx, target_fp, **kwargs)

    monkeypatch.setattr(payload_index_module.PayloadIndex, "lookup", spy)
    return calls


def test_step_queries_payload_index_and_uses_the_indexed_payload(monkeypatch):
    calls = _spy_lookup(monkeypatch)
    client = FakeClient()
    runtime = _runtime(client, tools=("sqlmap_scan",), capability="web.sqli")

    result = asyncio.run(runtime.step("t1", tool_name="sqlmap_scan"))

    # 真查了库：类别、目标桶都对。
    assert len(calls) >= 1
    assert calls[0]["cls"] == "sqli"
    assert calls[0]["target_fp"] == _target_fingerprint(TARGET)

    args = runtime.executor.calls[0]["args"]
    # 弹药来自索引里的**真实种子行**（payload_dict.SEED_ENTRIES 的 sqli 条目）。
    assert args["payload"] == "' OR 1=1-- -"
    assert args["payload_ref"] == "seed-sqli-001"
    assert result["payload_ref"] == "seed-sqli-001"
    # 索引是现建出来的真索引，不是空壳。
    assert len(runtime._payload_index_cache) >= 1
    assert "sqli" in {row["class"] for row in runtime._payload_index_cache.rows()}

    # 事件里固定留 payload_ref（证据侧能回指到库里的哪一行）。
    selection = _events(client, "payload_selection")
    assert len(selection) == 1
    assert selection[0]["payload_ref"] == "seed-sqli-001"
    assert selection[0]["payload_class"] == "sqli"
    assert selection[0]["candidates"] >= 1


def test_injected_index_row_becomes_the_payload():
    """注入一份自带条目的真索引：args 里出现的必须是这一行的原文。"""
    target_fp = _target_fingerprint(TARGET)
    injected = payload_index_module.PayloadIndex.build(entries=[{
        "id": "px-test-0001",
        "class": "sqli",
        "waf": "unknown",
        "target_fp": target_fp,
        "context": {"sink": "sql", "quote": "single"},
        "payload": "'/**/UNION SELECT 1-- -",
        "note": "用例注入的弹药",
    }])

    client = FakeClient()
    runtime = _runtime(client, tools=("sqlmap_scan",), capability="web.sqli")
    runtime.payload_index = injected

    result = asyncio.run(runtime.step("t1", tool_name="sqlmap_scan"))

    args = runtime.executor.calls[0]["args"]
    assert args["payload"] == "'/**/UNION SELECT 1-- -"
    assert args["payload_ref"] == "px-test-0001"
    assert result["payload_ref"] == "px-test-0001"


# --------------------------------------------------------------------------
# 3) 反向用例：空索引回落即兴、图坏掉降级、显式 payload 不查库
# --------------------------------------------------------------------------


def test_empty_index_falls_back_to_improvised_args(monkeypatch):
    calls = _spy_lookup(monkeypatch)
    client = FakeClient()
    runtime = _runtime(client, tools=("sqlmap_scan",), capability="web.sqli")
    runtime.payload_index = payload_index_module.PayloadIndex()  # 空库：这一格还空着

    result = asyncio.run(runtime.step("t1", tool_name="sqlmap_scan"))

    assert len(calls) == 1  # 查了，但没命中
    args = runtime.executor.calls[0]["args"]
    # 不命中不是否决票：args 仍然可用（URL 等照旧由 _default_args 给出）。
    assert args["url"] == TARGET
    assert args["method"] == "GET"
    assert "payload" not in args
    assert "payload_ref" not in args
    assert result["payload_ref"] == ""
    # P4-01 语义：库不替代即兴 —— FALLBACK_HINT 原样进事件。
    selection = _events(client, "payload_selection")
    assert len(selection) == 1
    assert selection[0]["payload_ref"] == ""
    assert selection[0]["candidates"] == 0
    assert selection[0]["hint"] == payload_dict_module.FALLBACK_HINT


def test_explicit_payload_skips_the_index(monkeypatch):
    calls = _spy_lookup(monkeypatch)
    client = FakeClient()
    runtime = _runtime(client, tools=("sqlmap_scan",), capability="web.sqli")

    result = asyncio.run(runtime.step(
        "t1", tool_name="sqlmap_scan",
        tool_args={"url": TARGET, "payload": "1 AND SLEEP(5)"},
    ))

    assert calls == []  # 用户显式给了 payload：不查库
    assert runtime.executor.calls[0]["args"]["payload"] == "1 AND SLEEP(5)"
    assert result["payload_ref"] == ""
    assert _events(client, "payload_selection") == []


def test_graph_construction_failure_degrades_step_without_losing_it(monkeypatch):
    def boom(**_kwargs):
        raise RuntimeError("exploration graph unavailable")

    client = FakeClient()
    runtime = _runtime(client)
    runtime._graph_factory = boom

    result = asyncio.run(runtime.step("t1"))

    # step 照常返回、工具照常执行（降级，不是短路）。
    assert result["tool"] == "http_request"
    assert result["observation"]["ok"] is True
    assert len(runtime.executor.calls) == 1
    # 降级原因可见：返回值 + 事件双份，不是被 try/except 吞掉。
    assert "exploration graph unavailable" in result["exploration"]["degraded"]
    degraded = _events(client, "exploration_degraded")
    assert len(degraded) == 1
    assert "exploration graph unavailable" in degraded[0]["reason"]
    # 图确实没建起来（没有半成品状态被当成成功）。
    assert runtime._exploration_graphs == {}


def test_payload_family_only_touches_injection_authz_tools(monkeypatch):
    """http_request 这类通用工具不会被塞一个不知道该放 query 还是 body 的 payload。"""
    calls = _spy_lookup(monkeypatch)
    client = FakeClient()
    runtime = _runtime(client, tools=("http_request",), capability="web.sqli")

    result = asyncio.run(runtime.step("t1"))

    assert calls == []
    args = runtime.executor.calls[0]["args"]
    assert "payload" not in args
    assert result["payload_ref"] == ""
