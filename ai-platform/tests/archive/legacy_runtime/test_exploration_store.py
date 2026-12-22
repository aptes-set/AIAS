"""探索图 SQLite 快照持久化：序列化 round-trip、存储语义、冷启动恢复与降级。

覆盖需求：
* ``ExplorationGraph.to_snapshot/from_snapshot`` 确定性 JSON round-trip；
* ``ExplorationStore`` 按 task_id 存储（版本、WAL、原子 upsert、内存模式、env 覆盖）；
* ``ReasoningRuntime`` 冷启动（清内存 + 新 runtime 同一 store）恢复图、证据/血缘、
  前沿意图、租约/fencing；
* worker 直接 ``graph_for`` 后 ``add_intent``（不经 step）也会落盘；
* 两个任务互相隔离；
* 落盘失败不影响 step / 图写操作。
"""
from __future__ import annotations

import asyncio
import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.runtime import exploration_store  # noqa: E402
from app.runtime.exploration import (  # noqa: E402
    EdgeKind,
    ExplorationGraph,
    IntentState,
)
from app.runtime.graph_registry import get_graph, reset_graph_registry  # noqa: E402
from test_wiring_service import FakeClient, _runtime  # noqa: E402


@pytest.fixture
def custom_db(tmp_path, monkeypatch):
    """用例级 tmp_path 存储（覆盖 conftest 的隔离库路径）。"""
    path = tmp_path / "custom_exploration.sqlite3"
    monkeypatch.setenv("AIAS_EXPLORATION_DB", str(path))
    exploration_store.reset_exploration_store()
    yield path
    exploration_store.reset_exploration_store()


# ---------------------------------------------------------------------------
# 1) 快照 round-trip
# ---------------------------------------------------------------------------


def _snapshot_graph():
    clock = [100.0]

    def now() -> float:
        return clock[0]

    graph = ExplorationGraph(exploration_id=42, label="round-trip", clock=now)
    goal = graph.add_goal({"title": "finish the task"})
    asset = graph.add_asset({"asset_key": "host:a.example", "host": "a.example"})
    queued = graph.add_intent(
        {"summary": "verify /search", "task_id": "t1", "step": 1},
        priority=5, anchors=[asset], origin="runtime",
    )
    running = graph.add_intent({"summary": "probe /login"}, priority=1)
    claim = graph.claim_intent(running, owner="worker-a", lease_seconds=120.0)
    assert claim.claimed and claim.fencing_token == 1
    attempt = graph.add_attempt(queued, {
        "tool": "http_request", "stage": "execute", "step": 1,
    }, origin="worker")
    evidence = graph.add_evidence(attempt, {
        "evidence_id": "EV-1", "summary": "SQLi confirmed", "tool": "http_request",
    }, origin="worker")
    finding = graph.add_finding(queued, evidence, payload={
        "finding_id": "f-1", "title": "SQL injection", "severity": "high",
    }, asset_ids=[asset])
    hypothesis = graph.add_hypothesis(queued, {"claim": "search is injectable"})
    fact = graph.add_fact(queued, {"note": "error-based response"}, rel=EdgeKind.ATTEMPT)
    # 带 meta 的边（含 int meta 值，快照统一转字符串）
    assert graph.link(finding, EdgeKind.HYPOTHESIS, hypothesis,
                      meta={"note": "meta edge", "n": 2}) is True
    graph.anchor(queued, asset)

    graph.token_budget_set(1000)
    graph.token_budget_set(600, intent_id=queued)
    session = graph.session_open("s1", intent_id=queued, worker="worker-a", label="lab")
    assert session["name"] == "s1"
    activity = graph.activity_open(queued, worker="worker-a", kind="reasoning_step",
                                   tool="http_request", summary="probe /search",
                                   metadata={"payload_ref": "seed-sqli-001"})
    graph.activity_touch(activity, summary="probe /search (retry)",
                         metadata={"tool": "http_request", "evidence_ids": ["EV-1"]})
    graph.activity_close(activity, is_error=False, summary="confirmed",
                         tokens={"input_tokens": 7, "output_tokens": 3},
                         kind="reasoning_step")
    graph.token_spend({"cache_read_tokens": 4}, intent_id=queued,
                      session="s1", worker="worker-a")
    graph.session_close("s1", outcome="done")
    graph.segment_new("second segment")
    graph.segment_close()
    # block 意图覆盖 blocked_reason；soft delete 覆盖 delete_reason/restore_state
    temp = graph.add_intent({"summary": "temp"}, priority=2)
    graph.block_intent(temp, "budget cut")
    deleted = graph.add_intent({"summary": "deleted"}, priority=3)
    graph.soft_delete_intent(deleted, "cleanup")
    return graph, {
        "clock": clock, "asset": asset, "queued": queued, "running": running,
        "attempt": attempt, "evidence": evidence, "finding": finding,
        "hypothesis": hypothesis, "fact": fact, "activity": activity,
        "goal": goal, "temp": temp, "deleted": deleted,
    }


def test_snapshot_round_trip_preserves_all_continuation_state():
    graph, ids = _snapshot_graph()
    before_findings = graph.finding_lineage(ids["finding"])
    assert before_findings.complete is True
    assert before_findings.intent_id == ids["queued"]
    assert ids["asset"] in before_findings.asset_ids

    snapshot = graph.to_snapshot()
    # 确定性 JSON：无自定义 default 也要能序列化，且 key 排序后稳定。
    encoded = json.dumps(snapshot, sort_keys=True, ensure_ascii=False, allow_nan=False)
    decoded = json.loads(encoded)

    restored = ExplorationGraph.from_snapshot(decoded, clock=lambda: ids["clock"][0])
    again = restored.to_snapshot()
    assert again == snapshot
    assert json.dumps(again, sort_keys=True, ensure_ascii=False,
                      allow_nan=False) == encoded

    # nodes（全部字段/枚举）
    for node_id in (ids["goal"], ids["asset"], ids["queued"], ids["running"],
                    ids["attempt"], ids["evidence"], ids["finding"],
                    ids["hypothesis"], ids["fact"], ids["temp"], ids["deleted"]):
        left, right = graph._nodes[node_id], restored._nodes[node_id]
        assert left == right
        assert right.kind.value == left.kind.value
        assert right.state is left.state
    # owner nodes + 重建的 intent / owner 索引
    assert restored._owner_nodes == graph._owner_nodes
    assert set(restored._intents) == set(graph._intents)
    assert restored._seq == graph._seq
    assert restored._activity_seq == graph._activity_seq
    # edges（含 meta）与 out/in/edge_keys 索引
    assert restored.edges() == graph.edges()
    claim_edges = [edge for edge in restored.edges(EdgeKind.CLAIM)]
    assert claim_edges and all(edge.meta for edge in claim_edges)
    meta_edges = [edge for edge in restored.edges(EdgeKind.HYPOTHESIS)
                  if edge.src == ids["finding"]]
    assert meta_edges and ("n", "2") in meta_edges[0].meta
    assert restored._edge_keys == graph._edge_keys
    assert restored._out == graph._out and restored._in == graph._in
    # 前沿（queued 按 priority desc / id asc）
    assert [n.id for n in restored.frontier(limit=10)] == \
        [n.id for n in graph.frontier(limit=10)]
    assert ids["queued"] in [n.id for n in restored.frontier(limit=10)]
    # intent 状态/租约/fencing
    running = restored.get_intent(ids["running"])
    original_running = graph.get_intent(ids["running"])
    assert running.state is IntentState.RUNNING
    assert running.owner == "worker-a"
    assert running.lease_expires_at == original_running.lease_expires_at
    assert running.fencing_token == original_running.fencing_token == 1
    assert running.content_version == original_running.content_version
    blocked = restored.get_intent(ids["temp"])
    assert blocked.state is IntentState.BLOCKED
    assert blocked.blocked_reason == "budget cut"
    assert blocked.content_version == graph.get_intent(ids["temp"]).content_version
    deleted = restored.get_intent(ids["deleted"])
    assert deleted.state is IntentState.SOFT_DELETED
    assert deleted.restore_state is IntentState.QUEUED
    assert deleted.delete_reason == "cleanup"
    # activities（含 tokens / metadata / merged_into / session / segment）
    assert restored.activity_export() == graph.activity_export()
    assert restored.activity_count() == 1
    assert restored.activity_timeline() == graph.activity_timeline()
    assert restored._activity_index == graph._activity_index
    # token spend / budget
    assert restored.token_ledger() == graph.token_ledger()
    assert restored.token_stats_by_session() == graph.token_stats_by_session()
    assert restored.token_remaining(ids["queued"]) == graph.token_remaining(ids["queued"])
    # sessions / segments
    assert restored.session_current() == graph.session_current() == ""
    assert restored._sessions["s1"].closed_at is not None
    assert restored._session_order == graph._session_order
    assert restored._sessions == graph._sessions
    assert [s.as_dict() for s in restored._segments] == \
        [s.as_dict() for s in graph._segments]
    assert restored.segment_current() == graph.segment_current()
    assert restored.segment_current() == 1
    # lineage（finding_lineage 完整）
    assert restored.finding_lineage(ids["finding"]) == before_findings
    assert restored.finding_lineage(ids["finding"]).complete is True
    assert restored.find_evidence_node("EV-1").id == ids["evidence"]
    assert restored.find_finding_node("f-1").id == ids["finding"]
    assert restored.facts_yielded(ids["queued"]) == graph.facts_yielded(ids["queued"])
    assert restored.findings_for_intent(ids["queued"]) == \
        graph.findings_for_intent(ids["queued"])
    assert restored.finding_intents() == graph.finding_intents()
    assert restored.stats() == graph.stats()
    assert restored.has_open_goal() is True
    # 内部事件轨迹也随快照延续（测试/审计读 _events）
    assert restored._events == graph._events
    # 继续操作：租约到期 → running 转 stale 且 fencing 递增；新节点 id 接着涨
    ids["clock"][0] = 300.0
    assert restored.expire_stale_intents() == 1
    stale = restored.get_intent(ids["running"])
    assert stale.state is IntentState.STALE
    assert stale.fencing_token == original_running.fencing_token + 1
    new_id = restored.add_intent({"summary": "after restore"})
    assert new_id > max(graph._nodes)


def test_snapshot_is_json_safe_for_exotic_payload_values():
    graph = ExplorationGraph(exploration_id=1, label="exotic", clock=lambda: 5.0)
    # Enum / tuple / set / bytes / non-finite float 在快照里都降级为 JSON 安全值
    iid = graph.add_intent({
        "summary": "exotic", "state": IntentState.RUNNING,
        "tuple": (1, 2), "set": {"b", "a"}, "blob": b"hello", "nan": float("nan"),
    })
    graph.add_evidence(graph.add_attempt(iid), {
        "evidence_id": "EV-X", "tags": ("a", "b"),
    })
    snapshot = graph.to_snapshot()
    encoded = json.dumps(snapshot, sort_keys=True, ensure_ascii=False, allow_nan=False)
    restored = ExplorationGraph.from_snapshot(json.loads(encoded),
                                              clock=lambda: 5.0)
    node = restored.get_intent(iid)
    assert node.payload["state"] == "running"
    assert node.payload["tuple"] == [1, 2]
    assert node.payload["set"] == ["a", "b"]
    assert node.payload["blob"] == "hello"
    assert node.payload["nan"] == "nan"
    assert restored.to_snapshot() == snapshot


# ---------------------------------------------------------------------------
# 2) ExplorationStore
# ---------------------------------------------------------------------------


def test_store_task_keyed_upsert_versions_and_isolation(custom_db):
    store = exploration_store.ExplorationStore(custom_db)
    assert store.load("t1") is None
    assert store.version("t1") == 0
    assert store.save("t1", {"seq": 1}) == 1
    assert store.save("t1", {"seq": 2}) == 2
    assert store.load("t1") == {"seq": 2}
    assert store.save("t2", {"seq": 9}) == 1
    assert store.load("t2") == {"seq": 9}
    assert store.load("t1") == {"seq": 2}, "两个任务互不覆盖"
    assert store.task_ids() == ["t1", "t2"]
    assert store.version("t1") == 2
    assert store.delete("t1") is True
    assert store.delete("t1") is False
    assert store.load("t1") is None
    store.clear()
    assert store.task_ids() == []
    # WAL 已启用（独立连接验证落盘文件）
    with sqlite3.connect(str(custom_db)) as conn:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    assert str(mode).lower() == "wal"
    store.close()


def test_store_memory_mode_env_override_and_singletons(tmp_path, monkeypatch):
    memory = exploration_store.ExplorationStore(":memory:")
    assert memory.save("t1", {"ok": True}) == 1
    assert memory.load("t1") == {"ok": True}
    assert memory.task_ids() == ["t1"]
    memory.close()

    env_path = tmp_path / "env_override.sqlite3"
    monkeypatch.setenv("AIAS_EXPLORATION_DB", str(env_path))
    assert exploration_store.default_path() == env_path
    exploration_store.reset_exploration_store()
    store = exploration_store.get_exploration_store()
    assert store.path == env_path
    store.save("t1", {"seq": 1})
    assert store.load("t1") == {"seq": 1}
    # 单例被 reset 后，新进程/新实例从同一 env 文件恢复
    exploration_store.reset_exploration_store()
    again = exploration_store.get_exploration_store()
    assert again is not store
    assert again.load("t1") == {"seq": 1}

    other_path = tmp_path / "explicit.sqlite3"
    configured = exploration_store.configure_exploration_store(path=other_path)
    assert exploration_store.get_exploration_store() is configured
    assert configured.load("t1") is None
    configured.save("t1", {"seq": 2})
    assert configured.load("t1") == {"seq": 2}
    injected = exploration_store.ExplorationStore(":memory:")
    assert exploration_store.configure_exploration_store(store=injected) is injected
    assert exploration_store.get_exploration_store() is injected
    exploration_store.reset_exploration_store()
    assert exploration_store.get_exploration_store() is not injected


def test_store_load_corrupt_or_non_dict_returns_none(custom_db):
    store = exploration_store.ExplorationStore(custom_db)
    store.save("t1", {"seq": 1})
    with sqlite3.connect(str(custom_db)) as conn:
        conn.execute(
            "UPDATE exploration_graph_snapshots SET payload = ? WHERE task_id = ?",
            ("{not-json", "t1"))
        conn.execute(
            "INSERT INTO exploration_graph_snapshots(task_id, payload, version, updated_at) "
            "VALUES (?, ?, 1, 0)", ("t2", "[1, 2, 3]"))
        conn.commit()
    assert store.load("t1") is None
    assert store.load("t2") is None
    with pytest.raises(ValueError):
        store.save("", {"seq": 1})
    store.close()


# ---------------------------------------------------------------------------
# 3) ReasoningRuntime 集成
# ---------------------------------------------------------------------------


def _step_with_evidence(client: FakeClient):
    observation = {
        "tool": "http_request", "ok": True, "summary": "SQLi confirmed",
        "data": {}, "verified": True, "evidence_ids": [], "artifacts": [],
        "verification": {"title": "SQL injection", "severity": "high"},
    }
    runtime = _runtime(client, observation=observation)
    result = asyncio.run(runtime.step("t1"))
    return runtime, result


def test_service_step_persists_and_cold_start_reloads_graph_evidence_lineage_frontier():
    client = FakeClient()
    runtime, result = _step_with_evidence(client)
    graph = runtime._exploration_graphs["t1"]
    intent_id = result["exploration"]["intent_id"]
    attempt_id = result["exploration"]["attempt_node_id"]
    evidence_id = result["exploration"]["evidence_node_ids"][0]
    finding_id = result["exploration"]["finding_node_ids"][0]
    assert result["exploration"]["state"] == "done"

    # 给 finding 补上资产血缘（模拟资产锚点已落图），并由钩子自动持久化。
    asset_id = graph.add_asset({"asset_key": "host:app.example", "host": "app.example"})
    graph.anchor(intent_id, asset_id)
    graph.link(finding_id, EdgeKind.ASSET, asset_id)
    assert graph.finding_lineage(finding_id).complete is True

    # worker 风格：graph_for 后直接 add_intent（不经 step）也必须落盘。
    frontier_id = graph.add_intent({"summary": "worker frontier"}, priority=7,
                                   origin="planner_topology")

    store = exploration_store.get_exploration_store()
    stored = store.load("t1")
    assert stored is not None
    assert [n["id"] for n in stored["nodes"] if n["kind"] == "intent"] == \
        [intent_id, frontier_id]

    # 冷启动：清内存 + 清进程 registry + 新建 runtime（共享同一 store）。
    runtime._exploration_graphs.clear()
    reset_graph_registry()
    fresh = _runtime(client)
    fresh_graph = fresh._graph_for("t1")
    assert fresh_graph is not graph
    assert get_graph("t1") is fresh_graph
    assert fresh_graph.intent_count() == 2
    assert fresh_graph.get_intent(intent_id).state is IntentState.DONE
    assert fresh_graph.get_intent(frontier_id).state is IntentState.QUEUED
    assert [n.id for n in fresh_graph.frontier(limit=5)] == [frontier_id]
    # 证据/尝试/发现节点与边都恢复
    evidence_node = fresh_graph.get_node(evidence_id)
    assert evidence_node.kind.value == "evidence"
    assert evidence_node.payload["evidence_id"] == "EV-1"
    assert fresh_graph.find_evidence_node("EV-1").id == evidence_id
    assert fresh_graph.get_node(attempt_id).payload["tool"] == "http_request"
    assert fresh_graph.get_node(finding_id).payload["finding_id"] == "f1"
    lineage = fresh_graph.finding_lineage(finding_id)
    assert lineage.complete is True
    assert lineage.intent_id == intent_id
    assert lineage.asset_ids == (asset_id,)
    assert evidence_id in lineage.node_ids and attempt_id in lineage.node_ids
    # 返回对象注册在 graph_registry，后续 step 复用恢复的图（不再新建孤立意图）
    assert fresh_graph.activity_count() == 1
    assert fresh_graph.token_ledger() == graph.token_ledger()
    # 重启后继续消费前沿意图
    claimed = fresh_graph.claim_intent(frontier_id, owner="worker-new",
                                       lease_seconds=60.0)
    assert claimed.claimed is True and claimed.fencing_token == 1
    stored2 = store.load("t1")
    frontier_node = next(n for n in stored2["nodes"] if n["id"] == frontier_id)
    assert frontier_node["state"] == "running"
    assert frontier_node["owner"] == "worker-new"
    assert frontier_node["fencing_token"] == 1


def test_two_tasks_have_isolated_graphs_in_memory_and_on_disk():
    client = FakeClient()
    runtime = _runtime(client)
    graph_a = runtime._graph_for("task-A")
    graph_b = runtime._graph_for("task-B")
    assert graph_a is not graph_b
    id_a = graph_a.add_intent({"summary": "A only", "task_id": "task-A"})
    id_b = graph_b.add_intent({"summary": "B only", "task_id": "task-B"})
    store = exploration_store.get_exploration_store()
    assert store.task_ids() == ["task-A", "task-B"]
    assert [n["id"] for n in store.load("task-A")["nodes"]
            if n["kind"] == "intent"] == [id_a]
    assert [n["id"] for n in store.load("task-B")["nodes"]
            if n["kind"] == "intent"] == [id_b]

    runtime._exploration_graphs.clear()
    reset_graph_registry()
    fresh = _runtime(client)
    fresh_a = fresh._graph_for("task-A")
    fresh_b = fresh._graph_for("task-B")
    assert [n.payload["summary"] for n in fresh_a.list_intents()] == ["A only"]
    assert [n.payload["summary"] for n in fresh_b.list_intents()] == ["B only"]
    assert fresh_a.intent_count() == 1 and fresh_b.intent_count() == 1


def test_restart_retains_frontier_lease_expiry_and_fencing():
    client = FakeClient()
    runtime = _runtime(client)
    graph = runtime._graph_for("t-lease")
    running_id = graph.add_intent({"summary": "already running"}, priority=0)
    claim = graph.claim_intent(running_id, owner="worker-1", lease_seconds=60.0)
    queued_id = graph.add_intent({"summary": "queued frontier"}, priority=9)
    assert claim.claimed is True
    original = graph.get_intent(running_id)

    runtime._exploration_graphs.clear()
    reset_graph_registry()
    fresh = _runtime(client)
    restored = fresh.graph_for  # 公开取图入口（async）
    graph2 = asyncio.run(restored("t-lease"))
    assert graph2 is not graph
    node = graph2.get_intent(running_id)
    assert node.state is IntentState.RUNNING
    assert node.owner == "worker-1"
    assert node.lease_expires_at == original.lease_expires_at
    assert node.fencing_token == original.fencing_token == 1
    # 未到期 lease 不能被别人抢（除非 force）
    lost = graph2.claim_intent(running_id, owner="worker-2", lease_seconds=30.0)
    assert lost.claimed is False and lost.reason == "lease_held"
    # 原持有者仍可续租（fencing 不变），重启后队列前沿仍在
    renewed = graph2.renew_lease(running_id, "worker-1", lease_seconds=90.0)
    assert renewed is not None and renewed > original.lease_expires_at
    assert [n.id for n in graph2.frontier(limit=5)] == [queued_id]
    # 租约过期后 → stale 且 fencing 递增，且该变化同样被持久化
    expired_at = renewed + 1.0
    assert graph2.expire_stale_intents(now=expired_at) == 1
    stale = graph2.get_intent(running_id)
    assert stale.state is IntentState.STALE
    assert stale.fencing_token == original.fencing_token + 1
    runtime._exploration_graphs.clear()
    reset_graph_registry()
    fresh2 = _runtime(client)
    graph3 = fresh2._graph_for("t-lease")
    node3 = graph3.get_intent(running_id)
    assert node3.state is IntentState.STALE
    assert node3.fencing_token == original.fencing_token + 1
    assert node3.lease_expires_at is None
    assert [n.id for n in graph3.frontier(limit=5)] == [queued_id]


def test_save_failure_never_breaks_step_or_graph_operations(monkeypatch):
    original_save = exploration_store.ExplorationStore.save

    def boom(self, task_id, payload):
        raise RuntimeError("exploration disk full")

    monkeypatch.setattr(exploration_store.ExplorationStore, "save", boom)
    client = FakeClient()
    runtime, result = _step_with_evidence(client)
    assert result["observation"]["ok"] is True
    assert result["exploration"]["state"] == "done"
    assert result["exploration"]["degraded"] == "", \
        "持久化失败是旁路，不应伪装成图血缘降级"
    graph = runtime._exploration_graphs["t1"]
    assert graph.intent_count() == 1 and graph.activity_count() == 1
    # 直接图操作（含 worker 的 add_intent）照常成功
    new_id = graph.add_intent({"summary": "still works"})
    assert new_id > 0
    assert graph.claim_intent(new_id, owner="worker-x", lease_seconds=30.0).claimed
    assert exploration_store.get_exploration_store().load("t1") is None
    assert runtime._persist_exploration("t1") is False
    # 恢复存储后同一个图可正常落盘
    monkeypatch.setattr(exploration_store.ExplorationStore, "save", original_save)
    assert runtime._persist_exploration("t1") is True
    payload = exploration_store.get_exploration_store().load("t1")
    assert payload is not None
    intents = [n for n in payload["nodes"] if n["kind"] == "intent"]
    assert len(intents) == 2


def test_graph_without_snapshot_hook_is_still_persisted_by_step():
    """自定义图（无 set_on_change 钩子）时，step 结束仍显式落盘。"""

    class _NoHookGraph(ExplorationGraph):
        set_on_change = None  # 模拟不支持钩子的自定义图

    def factory(*, exploration_id=0, label=""):
        return _NoHookGraph(exploration_id=exploration_id, label=label)

    client = FakeClient()
    runtime = _runtime(client)
    runtime._graph_factory = factory
    result = asyncio.run(runtime.step("plain"))
    assert result["exploration"]["state"] == "done"
    payload = exploration_store.get_exploration_store().load("plain")
    assert payload is not None
    assert [n for n in payload["nodes"] if n["kind"] == "intent"]
    assert runtime._exploration_graphs["plain"].intent_count() == 1


def test_corrupt_snapshot_falls_back_to_fresh_graph(monkeypatch):
    client = FakeClient()
    runtime = _runtime(client)
    store = exploration_store.get_exploration_store()
    store.save("t-bad", {"nodes": [{"id": "not-an-int", "kind": "intent"}]})
    graph = runtime._graph_for("t-bad")
    assert graph.intent_count() == 0
    assert graph.stats() == {}
    # 新建图后续正常写并被钩子覆盖坏快照
    new_id = graph.add_intent({"summary": "fresh"})
    assert new_id == 1
    payload = store.load("t-bad")
    assert payload is not None and payload["nodes"][0]["kind"] == "intent"
