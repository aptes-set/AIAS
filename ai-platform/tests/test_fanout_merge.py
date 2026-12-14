"""B2 归并层 + ``step_many``：指纹口径、证据去重、token 归账、降级不抛。

判据（数得出来的数）：

1. ``fingerprint_intent`` 与 ``service`` 的 target 指纹逐字同口径；args 的键顺序、
   目标大小写/尾斜杠都不影响指纹；无动作语义的意图不参与去重（返回空串）；
2. 同一份证据（type + source + summary）只写一次，第二次只写一条 ``dedupe_of`` 事实；
3. 非 ``done`` 的结果一律不落证据（失败/超时/取消/重复的半截 observation 不是证据）；
4. token 按意图 ``graph.token_spend`` 归账并在 ``MergeReport.tokens`` 汇总；
5. 图/客户端缺失时只降级（``degraded`` 有原因），绝不抛；
6. ``step_many``：图可用 → 取前沿并发跑 self.step 并归并；图不可用 → ``degraded`` +
   ``fanout_degraded`` 事件，仍然把活干完（返回 200 语义，不是异常）。
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.runtime import service as service_module  # noqa: E402
from app.runtime.executor import Executor  # noqa: E402
from app.runtime.exploration import ExplorationGraph  # noqa: E402
from app.runtime.fanout import FanOutResult  # noqa: E402
from app.runtime.fanout_merge import (  # noqa: E402
    fingerprint_evidence,
    fingerprint_intent,
    intent_fields,
    merge_results,
    target_fingerprint,
)
from app.runtime.service import ReasoningRuntime  # noqa: E402
from app.runtime.tool_router import ToolRouter  # noqa: E402


# ------------------------------------------------------------------ 假件


class _EvidenceClient:
    """证据/事件假件：记下每一次 add_evidence 与 append_event。"""

    def __init__(self):
        self.evidence: list[tuple[str, str, str, str]] = []
        self.events: list[tuple[str, str, dict]] = []

    async def add_evidence(self, task_id: str, evidence_type: str, source: str,
                           summary: str, payload=None):
        self.evidence.append((str(task_id), str(evidence_type), str(source), str(summary)))
        return {"id": f"ev{len(self.evidence)}"}

    async def append_event(self, task_id: str, event_type: str, payload):
        self.events.append((str(task_id), str(event_type),
                            payload if isinstance(payload, dict) else {}))
        return {"type": event_type}


class _LedgerGraph:
    """图假件：记 token 归账与 dedupe 事实（只实现 merge 会碰的两个方法）。"""

    def __init__(self):
        self.spends: list[tuple[int, object]] = []
        self.facts: list[dict] = []

    def token_spend(self, usage, intent_id=None):
        amount = int(usage)
        self.spends.append((amount, intent_id))
        return {"total_spent": sum(item[0] for item in self.spends)}

    def add_fact(self, payload):
        self.facts.append(dict(payload))
        return len(self.facts)


def _row(summary: str, *, etype: str = "tool_result", source: str = "http_request",
         fingerprint: str = "") -> dict:
    row = {"type": etype, "source": source, "summary": summary}
    if fingerprint:
        row["fingerprint"] = fingerprint
    return row


def _runtime(client) -> tuple[ReasoningRuntime, list[dict]]:
    """造一个走真 ``_graph_for`` 的 runtime，但把 ``step`` 换成记录桩（不打模型）。"""
    runtime = ReasoningRuntime(reasoner=SimpleNamespace(), router=ToolRouter(),
                               executor=Executor(), client=client)
    calls: list[dict] = []

    async def step(task_id: str, **kwargs):
        calls.append({"task_id": task_id, **kwargs})
        label = str(kwargs.get("user_intent") or kwargs.get("tool_name") or "x")
        await asyncio.sleep(0.005)
        return {"tool": "http_request",
                "observation": {"summary": f"obs:{label}", "ok": True},
                "tokens": 5, "usage": {"total_tokens": 5}}

    runtime.step = step                     # type: ignore[assignment]
    return runtime, calls


# --------------------------------------------------------------- 1) 指纹口径


def test_target_fingerprint_is_byte_identical_to_service():
    for raw in ("HTTP://Ex.COM/", "http://ex.com", "https://a/b/", "", "   "):
        assert target_fingerprint(raw) == service_module._target_fingerprint(raw)


def test_fingerprint_intent_ignores_key_order_case_and_trailing_slash():
    base = {"intent_id": "a", "tool": "http_request",
            "args": {"url": "http://t/x", "payload": "' or 1=1--"}, "target": "HTTP://T/"}
    reordered = {"intent_id": "b", "tool": "http_request",
                 "args": {"payload": "' or 1=1--", "url": "http://t/x"}, "target": "http://t"}
    other_tool = {**base, "intent_id": "c", "tool": "sqlmap_scan"}
    other_payload = {**base, "intent_id": "d", "args": {"url": "http://t/x", "payload": "x"}}

    fp = fingerprint_intent(base)
    assert fp == fingerprint_intent(reordered), "键顺序/目标大小写不该改变指纹"
    assert fp != fingerprint_intent(other_tool), "工具不同就是不同动作"
    assert fp != fingerprint_intent(other_payload), "payload 不同就是不同动作"
    assert len(fp) == 40 and all(ch in "0123456789abcdef" for ch in fp), "sha1 hex"
    assert fingerprint_intent({"intent_id": "empty"}) == "", "无动作语义 → 不参与去重"
    assert fingerprint_intent({"intent_id": "e", "tool": "t"}) == \
        fingerprint_intent({"intent_id": "f", "tool": "t"}), "只有工具也算同一个动作"


def test_fingerprint_evidence_is_content_based():
    fp = fingerprint_evidence("tool_result", "http_request", "s1")
    assert fp == fingerprint_evidence("tool_result", "http_request", "s1")
    assert fp != fingerprint_evidence("tool_result", "http_request", "s2")
    assert fp != fingerprint_evidence("scan_result", "http_request", "s1")
    long_summary = "x" * 5000
    assert fingerprint_evidence("t", "s", long_summary) == \
        fingerprint_evidence("t", "s", long_summary), "同一份超长摘要仍稳定"


def test_intent_fields_reads_graph_nodes_without_calling_summary_method():
    graph = ExplorationGraph(clock=lambda: 100.0)
    intent_id = graph.add_intent({
        "summary": "试试 SQL 注入", "tool": "sqlmap_scan",
        "args": {"url": "http://t/item?id=1"}, "target": "http://t/",
    })
    fields = intent_fields(graph.get_intent(intent_id))
    assert fields["tool"] == "sqlmap_scan"
    assert fields["args"] == {"url": "http://t/item?id=1"}
    assert fields["summary"] == "试试 SQL 注入", "不能把 GraphNode.summary 方法当成摘要"
    assert fields["intent_id"] == str(intent_id)
    assert fields["target_fp"] == target_fingerprint("http://t/")
    assert fingerprint_intent(graph.get_intent(intent_id)) == fingerprint_intent(
        {"tool": "sqlmap_scan", "args": {"url": "http://t/item?id=1"},
         "target": "http://t/"})


# --------------------------------------------------------- 2) 证据去重与归账


def test_merge_writes_unique_evidence_once_and_folds_duplicates():
    async def scenario():
        client, graph = _EvidenceClient(), _LedgerGraph()
        results = [
            FanOutResult("i1", "done", value={"evidence": _row("s1")}, tokens=10),
            FanOutResult("i2", "done", value={"evidence": _row("s1")}, tokens=4),
            FanOutResult("i3", "done", value={"evidence": _row("s2")}, tokens=6),
        ]
        report = await merge_results(results, graph=graph, client=client, task_id="t1")
        return report, client, graph

    report, client, graph = asyncio.run(scenario())
    assert report.total == 3 and report.done == 3
    assert report.evidence_written == 2, "同一份证据只许写一次"
    assert [row[3] for row in client.evidence] == ["s1", "s2"]
    assert report.duplicates == 1
    assert graph.facts and graph.facts[0]["dedupe_of"] == "i1", "重复要指清楚跟谁重复"
    assert graph.facts[0]["fingerprint"] == fingerprint_evidence("tool_result",
                                                                 "http_request", "s1")
    assert report.tokens == 20
    assert graph.spends == [(10, None), (4, None), (6, None)], "token 要逐子归账"


def test_merge_ignores_evidence_from_non_done_results():
    async def scenario():
        client = _EvidenceClient()
        results = [
            FanOutResult("a", "failed", value={"evidence": _row("s1")},
                         error="boom:RuntimeError", tokens=3),
            FanOutResult("b", "timeout", value={"evidence": _row("s2")}, tokens=2),
            FanOutResult("c", "cancelled", value={"evidence": _row("s3")}),
            FanOutResult("d", "skipped_dup", value={"evidence": _row("s4")},
                         duplicate_of="a"),
        ]
        return await merge_results(results, graph=None, client=client, task_id="t1"), client

    report, client = asyncio.run(scenario())
    assert report.total == 4 and report.done == 0
    assert report.failed == 2, "failed + timeout 都算失败"
    assert report.skipped == 2, "cancelled + skipped_dup 算跳过"
    assert report.evidence_written == 0 and client.evidence == []
    assert report.tokens == 5, "花掉的 token 照样要汇总（账不能假装没花）"


def test_merge_accepts_step_shaped_value_and_explicit_evidence_list():
    async def scenario():
        client = _EvidenceClient()
        results = [
            # service.step 的返回形状：tool + observation
            FanOutResult("i1", "done", tokens=11, value={
                "tool": "sqlmap_scan",
                "observation": {"summary": "注入点回显", "ok": True, "data": {"id": 1}},
            }),
            # 显式 evidence 列表
            FanOutResult("i2", "done", value={"evidence": [
                _row("a", source="httpx"), _row("b", source="httpx"),
            ]}),
        ]
        return await merge_results(results, client=client, task_id="t1"), client

    report, client = asyncio.run(scenario())
    assert report.done == 2
    assert report.evidence_written == 3, "1 条 step 形状 + 2 条显式证据"
    assert [(row[1], row[2], row[3]) for row in client.evidence] == [
        ("tool_result", "sqlmap_scan", "注入点回显"),
        ("tool_result", "httpx", "a"),
        ("tool_result", "httpx", "b"),
    ]


def test_merge_with_missing_graph_and_client_degrades_without_raising():
    async def scenario():
        results = [FanOutResult("i1", "done", value=_row("s1"), tokens=5)]
        return await merge_results(results, graph=None, client=None, task_id="t1")

    report = asyncio.run(scenario())
    assert report.tokens == 5 and report.evidence_written == 0
    assert "evidence:tool_result" in report.degraded, "写不了证据要留下降级原因"


def test_merge_retain_order_false_prefers_earliest_completion():
    row = _row("s", fingerprint="fp-fixed")

    async def scenario(retain: bool):
        client, graph = _EvidenceClient(), _LedgerGraph()
        results = [
            FanOutResult("late", "done", value={"evidence": dict(row)},
                         elapsed=0.9),
            FanOutResult("early", "done",
                         value={"evidence": dict(row, summary="s-early")}, elapsed=0.1),
        ]
        report = await merge_results(results, graph=graph, client=client, task_id="t1",
                                     retain_order=retain)
        return report, client, graph

    report, client, graph = asyncio.run(scenario(False))
    assert report.evidence_written == 1 and report.duplicates == 1
    assert client.evidence[0][3] == "s-early", "完成早的先落证据"
    assert graph.facts[0]["dedupe_of"] == "early"

    report, client, graph = asyncio.run(scenario(True))
    assert client.evidence[0][3] == "s", "retain_order=True 按传入顺序（先入先出）"
    assert graph.facts[0]["dedupe_of"] == "late"


def test_merge_books_tokens_on_real_exploration_graph():
    async def scenario():
        graph = ExplorationGraph(clock=lambda: 100.0)
        ids = [graph.add_intent({"summary": f"i{n}"}) for n in range(2)]
        results = [FanOutResult(str(ids[0]), "done", tokens=7, value=_row("s1")),
                   FanOutResult(str(ids[1]), "done", tokens=8, value=_row("s2"))]
        report = await merge_results(results, graph=graph, client=_EvidenceClient(),
                                     task_id="t1")
        return report, graph, ids

    report, graph, ids = asyncio.run(scenario())
    assert report.tokens == 15
    ledger = graph.token_ledger()
    assert ledger["spent"]["total"] == 15, "token 要真的记账（不是只加在 report 里）"
    assert ledger["by_intent"] == {str(ids[0]): 7, str(ids[1]): 8}


# ------------------------------------------------------------- 3) step_many


def test_step_many_fans_out_frontier_and_merges():
    async def scenario():
        client = _EvidenceClient()
        runtime, calls = _runtime(client)
        graph = runtime._graph_for("t1")
        ids = [graph.add_intent({"summary": f"i{n}"}) for n in range(3)]
        out = await runtime.step_many("t1", concurrency=3)
        return out, calls, graph, ids, client

    out, calls, graph, ids, client = asyncio.run(scenario())
    assert out["degraded"] == ""
    assert len(out["results"]) == 3
    assert [item["status"] for item in out["results"]] == ["done", "done", "done"]
    assert [item["ok"] for item in out["results"]] == [True, True, True]
    assert len(calls) == 3 and {call["task_id"] for call in calls} == {"t1"}, \
        "step 只被调 3 次（每个意图一次）"
    assert out["merged"]["total"] == 3 and out["merged"]["done"] == 3
    assert out["merged"]["evidence_written"] == 3
    assert out["merged"]["tokens"] == 15
    assert [graph.get_intent(i).state.value for i in ids] == ["done"] * 3
    assert not [e for e in client.events if e[1] == "fanout_degraded"], "正常路径不该降级"


def test_step_many_degrades_when_graph_is_unavailable():
    async def scenario():
        client = _EvidenceClient()
        runtime, calls = _runtime(client)

        def _boom(**kwargs):
            raise RuntimeError("graph factory exploded")

        runtime._graph_factory = _boom        # type: ignore[assignment]
        intent = {"intent_id": "i1", "tool": "http_request",
                  "args": {"url": "http://t/item?id=1"}, "target": "http://t/"}
        out = await runtime.step_many("t1", intents=[intent], concurrency=2)
        return out, calls, client

    out, calls, client = asyncio.run(scenario())
    assert out["degraded"].startswith("graph_unavailable"), out["degraded"]
    assert len(out["results"]) == 1 and out["results"][0]["status"] == "done"
    assert calls[0]["tool_name"] == "http_request", "意图里的工具要透传给 step"
    assert calls[0]["tool_args"] == {"url": "http://t/item?id=1"}
    assert out["merged"]["evidence_written"] == 1, "图挂了也照样把证据写回去"
    degraded_events = [e for e in client.events if e[1] == "fanout_degraded"]
    assert degraded_events, "降级必须落事件（可见）"
    assert "graph_unavailable" in degraded_events[0][2]["reason"]


def test_step_many_with_no_intents_and_no_graph_returns_empty_report():
    async def scenario():
        client = _EvidenceClient()
        runtime, calls = _runtime(client)

        def _boom(**kwargs):
            raise RuntimeError("no graph")

        runtime._graph_factory = _boom        # type: ignore[assignment]
        return await runtime.step_many("t1", concurrency=2), calls

    out, calls = asyncio.run(scenario())
    assert out["results"] == [] and calls == []
    assert out["merged"]["total"] == 0
    assert out["degraded"].startswith("graph_unavailable")
