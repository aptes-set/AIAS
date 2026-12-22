"""S5-02 运行时接线：攻击矩阵 cell 真的进入 AI 推理循环。

覆盖的行为（全部离线假件，无网络/无 redis）：
1. 任务统一资产视图 → 账本 cell（按 ``(asset_ref, test_kind)`` 去重）；
2. cell 预算口径 = step_equivalent（20% 任务 step 预算或 12.0 兜底，绝不用 token 数）；
3. ``claim_next`` 产出带 cell_id/asset_key/test_kind/payload_ref/summary 的指派；
   重启/换实例不会重复认领同一格，预算与状态持久化；
4. 只有 backend evidence id 存在且步骤成功 → done；无证据/失败/超时 → blocked
   （可 requeue）；明确阴性 → abandoned（必带 reason）；
5. 总开关关闭 / 空资产 → 不产生 cell，不写账本；
6. worker 在前沿不足时把 cell 变成真实 ExplorationGraph 意图（带资产 anchor）；
   串行与并行两条路径都能把指派送进 LLM prompt 并回写账本；
7. service 步骤失败/无证据绝不把 cell 记成 done。
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.runtime import asset_service  # noqa: E402
from app.runtime.asset_graph import AssetGraph  # noqa: E402
from app.runtime.attack_matrix import (  # noqa: E402
    FALLBACK_MATRIX_BUDGET,
    generate_cells,
    matrix_budget,
)
from app.runtime.exploration import ExplorationGraph, NodeKind  # noqa: E402
from app.runtime.matrix_runtime import (  # noqa: E402
    BUDGET_UNIT,
    MatrixLedgerStore,
    TaskMatrixRuntime,
    set_matrix_runtime,
)
from app.runtime.reasoner import Reasoner  # noqa: E402
from app.runtime.service import ReasoningRuntime  # noqa: E402
from app.runtime.worker import RuntimeWorker  # noqa: E402

TASK_ID = "42"
TARGET = "https://app.example"


# --------------------------------------------------------------------------- 假件
@pytest.fixture(autouse=True)
def _isolated_graph_and_matrix(tmp_path, monkeypatch):
    """每个用例独立资产图 + 独立 SQLite 账本；结束还原全局单例。"""
    monkeypatch.delenv("AIAS_MATRIX_RUNTIME", raising=False)
    monkeypatch.setenv("AIAS_MATRIX_RUNTIME_DB", str(tmp_path / "matrix.sqlite3"))
    previous_graph = asset_service.set_asset_graph(AssetGraph())
    runtime = TaskMatrixRuntime(store=MatrixLedgerStore(path=tmp_path / "matrix.sqlite3"))
    previous_runtime = set_matrix_runtime(runtime)
    try:
        yield runtime
    finally:
        set_matrix_runtime(previous_runtime)
        asset_service.set_asset_graph(previous_graph)


def _seed_rich_asset(graph: AssetGraph, task_id: int = 42) -> None:
    """一条六族全适格的 http_service（host/port/param/auth/identity/state 全有）。"""
    graph.upsert_many([{
        "type": "http_service",
        "url": "http://app.test:8080/api/orders?page=1",
        "auth": [{"type": "cookie", "username": "alice", "token": "sid=1"}],
        "extra": {"roles": ["user", "admin"], "state_machine": ["cart", "pay"]},
        "task_id": task_id,
    }])


class _NoopClient:
    async def get_task_ai_config(self, task_id):
        return {"configured": False}

    async def get_context(self, task_id):
        return {"steps": 0, "seconds_spent": 0, "tokens_spent": 0, "context": {}}

    async def put_context(self, task_id, **kwargs):
        return {}

    async def append_event(self, task_id, event_type, payload):
        return {}


class _GraphRuntime:
    """worker 规划桩：只提供 graph_for（没有 step 调用断言需要）。"""

    def __init__(self, graph: ExplorationGraph):
        self._graph = graph
        self.step_calls: list[dict] = []

    async def graph_for(self, task_id):
        return self._graph

    async def step(self, task_id, **kwargs):
        self.step_calls.append({"task_id": task_id, **kwargs})
        return {}


def _worker_with_graph(matrix_runtime: TaskMatrixRuntime, graph: ExplorationGraph,
                       monkeypatch, concurrency: int = 1) -> RuntimeWorker:
    monkeypatch.setenv("AIAS_ENGINE_TICK", "0")
    monkeypatch.setenv("AIAS_RUNTIME_MAX_CONCURRENT_TASKS", "1")
    monkeypatch.setenv("AIAS_FANOUT", "1")
    monkeypatch.setenv("AIAS_FANOUT_CONCURRENCY", str(concurrency))
    monkeypatch.delenv("RUNTIME_USER_INTENT", raising=False)
    runtime = _GraphRuntime(graph)
    worker = RuntimeWorker(runtime=runtime, client=_NoopClient(), interval=0,
                           matrix_runtime=matrix_runtime)
    return worker


def _plan(worker: RuntimeWorker, task_id: str = TASK_ID):
    state = {"steps": 0, "seconds": 0, "tokens": 0, "context": {}}
    return asyncio.run(worker._intent_plan(
        task_id, state, limits=worker.budgets(), task_intent="检查订单接口"))


# --------------------------------------------------------------------------- 1 资产 → cell
def test_asset_view_generates_deduped_ledger_cells(_isolated_graph_and_matrix):
    runtime = _isolated_graph_and_matrix
    graph = asset_service.get_asset_graph()
    _seed_rich_asset(graph)
    view = asset_service.get_task_asset_view(TASK_ID)
    expected = generate_cells(view["assets"])

    status = runtime.sync_task(TASK_ID, task_budget={"steps_limit": 100})
    assert status["counts"]["queued"] == len(expected) >= 6
    keys = [(cell["asset_ref"], cell["test_kind"]) for cell in status["cells"]]
    assert len(keys) == len(set(keys)), "同资产同测试族只能有一个 cell"
    kinds = {cell["test_kind"] for cell in status["cells"]
             if cell["asset_ref"] == "http_service:http://app.test:8080/api/orders?page=1"}
    assert {"injection", "auth", "authz", "state", "infra", "oob"} <= kinds

    # 再 sync 一次（资产图刷新）不新增重复 cell
    again = runtime.sync_task(TASK_ID, task_budget={"steps_limit": 100})
    assert [cell["cell_id"] for cell in again["cells"]] == \
        [cell["cell_id"] for cell in status["cells"]]
    assert again["budget_total"] == pytest.approx(matrix_budget(100))
    assert again["budget_unit"] == BUDGET_UNIT
    assert again["budget_source"].startswith("task_steps_20pct")
    assert again["spent"] == 0.0


def test_task_asset_view_isolation_keeps_ledgers_separate(_isolated_graph_and_matrix):
    runtime = _isolated_graph_and_matrix
    _seed_rich_asset(asset_service.get_asset_graph(), task_id=42)
    assert runtime.sync_task(TASK_ID)["cells"], "本任务应有 cell"
    other = runtime.status("43")
    assert other["cells"] == [] and other["exists"] is False


# --------------------------------------------------------------------------- 2 预算口径
def test_budget_is_step_based_and_never_token_based(_isolated_graph_and_matrix):
    runtime = _isolated_graph_and_matrix
    _seed_rich_asset(asset_service.get_asset_graph())
    status = runtime.sync_task(
        TASK_ID, task_budget={"tokens_limit": 4_000_000, "steps_limit": 100})
    assert status["budget_total"] == pytest.approx(matrix_budget(100))
    assert status["budget_source"] == "task_steps_20pct:100"

    fallback = runtime.sync_task(
        "99", assets=asset_service.get_task_asset_view(TASK_ID)["assets"],
        task_budget={"tokens_limit": 4_000_000})
    assert fallback["budget_total"] == pytest.approx(FALLBACK_MATRIX_BUDGET)
    assert fallback["budget_source"] == "fallback"


def test_budget_exhaustion_never_marks_unrun_cells_done(_isolated_graph_and_matrix):
    runtime = _isolated_graph_and_matrix
    _seed_rich_asset(asset_service.get_asset_graph())
    runtime.sync_task(TASK_ID, task_budget={"steps_limit": 5})  # 20% * 5 = 1.0
    first = runtime.claim_next(TASK_ID, task_budget={"steps_limit": 5})
    assert first is not None and first["budget_cost"] == pytest.approx(1.0)
    assert runtime.claim_next(TASK_ID, task_budget={"steps_limit": 5}) is None
    status = runtime.status(TASK_ID)
    assert status["spent"] == pytest.approx(1.0)
    assert status["counts"]["done"] == 0
    assert status["stop_reason"] == "budget_exhausted"
    assert status["frontier_empty"] is False


# --------------------------------------------------------------------------- 3 认领/持久化
def test_claim_next_payload_and_no_double_execution_across_restart(tmp_path, monkeypatch):
    monkeypatch.delenv("AIAS_MATRIX_RUNTIME", raising=False)
    _seed_rich_asset(asset_service.get_asset_graph())
    path = tmp_path / "matrix.sqlite3"
    runtime = TaskMatrixRuntime(store=MatrixLedgerStore(path=path))
    first = runtime.claim_next(TASK_ID, task_budget={"steps_limit": 100})
    assert first is not None
    for key in ("cell_id", "asset_key", "test_kind", "payload_ref", "summary"):
        assert first.get(key) not in (None, ""), f"指派缺字段 {key}"
    assert first["asset_key"] == first["asset_ref"]

    second = runtime.claim_next(TASK_ID, task_budget={"steps_limit": 100})
    assert second is not None and second["cell_id"] != first["cell_id"]

    # 换实例（模拟重启）不会把已认领的 inflight 再发一次
    restarted = TaskMatrixRuntime(store=MatrixLedgerStore(path=path))
    third = restarted.claim_next(TASK_ID, task_budget={"steps_limit": 100})
    assert third is not None
    assert third["cell_id"] not in {first["cell_id"], second["cell_id"]}
    status = restarted.status(TASK_ID)
    claimed = {first["cell_id"], second["cell_id"], third["cell_id"]}
    for cell in status["cells"]:
        if cell["cell_id"] in claimed:
            assert cell["attempts"] == 1
    assert status["spent"] == pytest.approx(
        first["budget_cost"] + second["budget_cost"] + third["budget_cost"])


def test_restart_keeps_cell_state_and_budget(tmp_path, monkeypatch):
    monkeypatch.delenv("AIAS_MATRIX_RUNTIME", raising=False)
    _seed_rich_asset(asset_service.get_asset_graph())
    path = tmp_path / "matrix.sqlite3"
    runtime = TaskMatrixRuntime(store=MatrixLedgerStore(path=path))
    assignment = runtime.claim_next(TASK_ID, task_budget={"steps_limit": 100})
    result = runtime.record_outcome(TASK_ID, assignment["cell_id"],
                                    evidence_ids=["EV-1"], ok=True)
    assert result["state"] == "done"
    before = runtime.status(TASK_ID)

    restarted = TaskMatrixRuntime(store=MatrixLedgerStore(path=path))
    after = restarted.status(TASK_ID)
    assert after["budget_total"] == pytest.approx(before["budget_total"])
    assert after["spent"] == pytest.approx(before["spent"])
    assert after["counts"] == before["counts"]
    cell = next(item for item in after["cells"]
                if item["cell_id"] == assignment["cell_id"])
    assert cell["state"] == "done"
    assert cell["evidence_refs"] == ["EV-1"]
    assert cell["reason"] == ""


# --------------------------------------------------------------------------- 4 证据门控
def test_no_evidence_blocks_and_requeues_but_never_done(_isolated_graph_and_matrix):
    runtime = _isolated_graph_and_matrix
    _seed_rich_asset(asset_service.get_asset_graph())
    assignment = runtime.claim_next(TASK_ID, task_budget={"steps_limit": 100})
    blocked = runtime.record_outcome(TASK_ID, assignment["cell_id"],
                                     evidence_ids=[], ok=True)
    assert blocked["state"] == "blocked"
    status = runtime.status(TASK_ID)
    cell = next(item for item in status["cells"]
                if item["cell_id"] == assignment["cell_id"])
    assert cell["state"] == "blocked" and cell["evidence_ids"] == []
    assert status["counts"]["done"] == 0
    assert "no backend evidence" in cell["reason"]

    assert runtime.requeue_blocked(TASK_ID) == 1
    retry = runtime.claim_next(TASK_ID, task_budget={"steps_limit": 100})
    assert retry is not None and retry["cell_id"] == assignment["cell_id"]
    assert runtime.status(TASK_ID)["cells"][0]["attempts"] == 2
    done = runtime.record_outcome(TASK_ID, assignment["cell_id"],
                                  evidence_ids=["EV-2"], ok=True)
    assert done["state"] == "done"
    cell = next(item for item in runtime.status(TASK_ID)["cells"]
                if item["cell_id"] == assignment["cell_id"])
    assert cell["evidence_refs"] == ["EV-2"] and cell["reason"] == ""


def test_failed_step_with_evidence_blocks_not_done(_isolated_graph_and_matrix):
    runtime = _isolated_graph_and_matrix
    _seed_rich_asset(asset_service.get_asset_graph())
    assignment = runtime.claim_next(TASK_ID, task_budget={"steps_limit": 100})
    result = runtime.record_outcome(TASK_ID, assignment["cell_id"],
                                    evidence_ids=["EV-3"], ok=False,
                                    reason="tool failed: timeout")
    assert result["state"] == "blocked"
    status = runtime.status(TASK_ID)
    cell = next(item for item in status["cells"]
                if item["cell_id"] == assignment["cell_id"])
    assert cell["state"] == "blocked" and status["counts"]["done"] == 0
    assert "timeout" in cell["reason"]


def test_explicit_negative_abandons_with_reason(_isolated_graph_and_matrix):
    runtime = _isolated_graph_and_matrix
    _seed_rich_asset(asset_service.get_asset_graph())
    assignment = runtime.claim_next(TASK_ID, task_budget={"steps_limit": 100})
    result = runtime.record_outcome(TASK_ID, assignment["cell_id"],
                                    explicit_negative=True,
                                    reason="参数已被证明是服务端常量，注入判据不成立")
    assert result["state"] == "abandoned"
    status = runtime.status(TASK_ID)
    cell = next(item for item in status["cells"]
                if item["cell_id"] == assignment["cell_id"])
    assert cell["state"] == "abandoned"
    assert "判据不成立" in cell["reason"]

    second = runtime.claim_next(TASK_ID, task_budget={"steps_limit": 100})
    blank = runtime.record_outcome(TASK_ID, second["cell_id"], explicit_negative=True)
    assert blank["state"] == "abandoned"
    cell = next(item for item in runtime.status(TASK_ID)["cells"]
                if item["cell_id"] == second["cell_id"])
    assert cell["reason"], "明确阴性也必须留下原因"


def test_tool_verdict_not_vulnerable_abandons_matrix_cell_without_api(_isolated_graph_and_matrix,
                                                                       monkeypatch, tmp_path):
    """真实工具输出 explicit_negative verdict → service 把它落成 abandoned。"""
    from app.agent import executor as executor_module  # noqa: F401
    from app.kernel import ToolSpec, registry
    from app.runtime.executor import Executor as RuntimeExecutor
    from test_wiring_service import FakeClient, FakeLLM, FakeRouter

    monkeypatch.setenv("AIAS_VERIFICATION_DB", str(tmp_path / "verification.sqlite3"))
    _seed_rich_asset(asset_service.get_asset_graph())
    matrix = _isolated_graph_and_matrix
    assignment = matrix.claim_next(TASK_ID, task_budget={"steps_limit": 100})
    assert assignment is not None

    async def verdict_handler(args):
        return {"ok": True, "verdict": "not_vulnerable",
                "summary": "parameter value is a server-side constant"}

    tool_name = "matrix_negative_probe"
    registry.register(ToolSpec(
        tool_name, verdict_handler, side_effects="read", risk="low",
        domains=("utility",), description="explicit negative verdict fixture"))
    client = FakeClient(task_id=TASK_ID)
    runtime = ReasoningRuntime(
        reasoner=Reasoner(FakeLLM()),
        router=FakeRouter(tool_name),
        executor=RuntimeExecutor(user_id=1),
        client=client,
        matrix_runtime=matrix,
    )
    graph = runtime._graph_for(TASK_ID)
    intent_id = graph.add_intent({
        "summary": str(assignment["summary"]), "task_id": TASK_ID,
        "origin": "matrix", "matrix_cell": dict(assignment),
    }, priority=0, origin="matrix")
    try:
        result = asyncio.run(runtime.step(
            TASK_ID, intent_id=intent_id, tool_name=tool_name, tool_args={}))
    finally:
        registry.unregister(tool_name)

    assert result["observation"]["ok"] is True
    assert result["observation"]["explicit_negative"] is True
    assert result["matrix"]["state"] == "abandoned"
    cell = next(item for item in matrix.status(TASK_ID)["cells"]
                if item["cell_id"] == assignment["cell_id"])
    assert cell["state"] == "abandoned"
    assert "server-side constant" in cell["reason"]


def test_claim_ttl_housekeeping_requeues_stale_inflight(tmp_path, monkeypatch):
    monkeypatch.delenv("AIAS_MATRIX_RUNTIME", raising=False)
    monkeypatch.setenv("AIAS_MATRIX_CLAIM_TTL", "30")
    _seed_rich_asset(asset_service.get_asset_graph())
    now = [1000.0]
    clock = lambda: now[0]  # noqa: E731
    path = tmp_path / "ttl.sqlite3"
    runtime = TaskMatrixRuntime(
        store=MatrixLedgerStore(path=path, clock=clock), clock=clock)
    assignment = runtime.claim_next(TASK_ID, task_budget={"steps_limit": 100})
    assert assignment is not None

    status = runtime.status(TASK_ID)
    cell = next(item for item in status["cells"]
                if item["cell_id"] == assignment["cell_id"])
    assert cell["state"] == "queued" and cell["attempts"] == 1

    now[0] += 31
    recovered = runtime.sync_task(
        TASK_ID, task_budget={"steps_limit": 100}, requeue_blocked=True)
    assert recovered["counts"]["blocked"] == 0, "过期 inflight 必须被 blocked 后自动 requeue"
    cell = next(item for item in recovered["cells"]
                if item["cell_id"] == assignment["cell_id"])
    assert cell["state"] == "queued"
    # 重启后状态仍在，不会永久卡死
    restarted = TaskMatrixRuntime(store=MatrixLedgerStore(path=path, clock=clock), clock=clock)
    restarted_status = restarted.status(TASK_ID)
    assert any(item["cell_id"] == assignment["cell_id"] and item["state"] == "queued"
               for item in restarted_status["cells"])


def test_matrix_budget_resize_persists_after_restart(tmp_path, monkeypatch):
    monkeypatch.delenv("AIAS_MATRIX_RUNTIME", raising=False)
    _seed_rich_asset(asset_service.get_asset_graph())
    path = tmp_path / "resize.sqlite3"
    runtime = TaskMatrixRuntime(store=MatrixLedgerStore(path=path))
    before = runtime.sync_task(TASK_ID, task_budget={"steps_limit": 100})
    assert before["budget_total"] == pytest.approx(matrix_budget(100))

    resized = runtime.resize_budget(
        TASK_ID, task_budget={"steps_limit": 200}, reason="operator appended step budget")
    assert resized["budget_total"] == pytest.approx(matrix_budget(200))
    assert str(resized["budget_source"]).startswith("resized:")
    assert resized["counts"] == before["counts"], "resize 不得重建/丢弃 cell"

    restarted = TaskMatrixRuntime(store=MatrixLedgerStore(path=path))
    after = restarted.status(TASK_ID)
    assert after["budget_total"] == pytest.approx(matrix_budget(200))
    assert after["spent"] == pytest.approx(before["spent"])


# --------------------------------------------------------------------------- 5 关闭/空资产
def test_disabled_or_empty_assets_yield_no_cells(tmp_path, monkeypatch):
    monkeypatch.setenv("AIAS_MATRIX_RUNTIME_DB", str(tmp_path / "disabled.sqlite3"))
    closed = TaskMatrixRuntime(
        store=MatrixLedgerStore(path=tmp_path / "disabled.sqlite3"), enabled=False)
    disabled = closed.sync_task(TASK_ID)
    assert disabled["enabled"] is False and disabled["cells"] == []
    assert closed.claim_next(TASK_ID) is None
    assert closed.status(TASK_ID)["cells"] == []

    monkeypatch.delenv("AIAS_MATRIX_RUNTIME", raising=False)
    empty = TaskMatrixRuntime(store=MatrixLedgerStore(path=tmp_path / "empty.sqlite3"))
    status = empty.sync_task(TASK_ID, task_budget={"steps_limit": 100})
    assert status["cells"] == [] and status["counts"]["queued"] == 0
    assert empty.claim_next(TASK_ID, task_budget={"steps_limit": 100}) is None
    assert empty.status(TASK_ID)["cells"] == []


def test_worker_empty_assets_adds_no_intent(monkeypatch, _isolated_graph_and_matrix):
    runtime = _isolated_graph_and_matrix
    graph = ExplorationGraph(clock=lambda: 100.0)
    worker = _worker_with_graph(runtime, graph, monkeypatch, concurrency=2)
    plan = _plan(worker)
    assert plan.serial is True
    assert plan.frontier == []
    assert graph.intent_count() == 0
    assert runtime.status(TASK_ID)["cells"] == []


# --------------------------------------------------------------------------- 6 worker 规划
@pytest.mark.parametrize("concurrency,parallel", [(1, False), (2, True)])
def test_worker_matrix_plan_creates_real_intents_with_asset_anchors(
        monkeypatch, _isolated_graph_and_matrix, concurrency, parallel):
    runtime = _isolated_graph_and_matrix
    _seed_rich_asset(asset_service.get_asset_graph())
    graph = ExplorationGraph(clock=lambda: 100.0)
    worker = _worker_with_graph(runtime, graph, monkeypatch, concurrency=concurrency)
    plan = _plan(worker)

    assert plan.serial is not parallel
    assert len(plan.frontier) == concurrency
    seen_cells: set[int] = set()
    for node in plan.frontier:
        cell = node.payload.get("matrix_cell")
        assert isinstance(cell, dict), "矩阵意图必须带 cell 指派"
        assert {"cell_id", "asset_key", "test_kind", "payload_ref", "summary"} <= set(cell)
        assert cell["cell_id"] not in seen_cells
        seen_cells.add(cell["cell_id"])
        assert node.anchors, "cell 意图必须 anchor 到资产节点"
        asset_node = graph.get_node(node.anchors[0])
        assert asset_node.kind is NodeKind.ASSET
        assert asset_node.payload.get("ref") == cell["asset_ref"]
    assert worker._first_frontier_intent_id(plan) is not None
    assert not worker.runtime.step_calls, "规划阶段不该执行任何 step"

    status = runtime.status(TASK_ID)
    assert status["spent"] == pytest.approx(sum(
        cell["budget_cost"] for cell in status["cells"]
        if cell["cell_id"] in seen_cells and cell["attempts"] == 1))
    assert all(cell["attempts"] == 1 for cell in status["cells"]
               if cell["cell_id"] in seen_cells)


def test_worker_does_not_stack_a_second_matrix_intent_while_one_is_queued(
        monkeypatch, _isolated_graph_and_matrix):
    runtime = _isolated_graph_and_matrix
    _seed_rich_asset(asset_service.get_asset_graph())
    graph = ExplorationGraph(clock=lambda: 100.0)
    worker = _worker_with_graph(runtime, graph, monkeypatch, concurrency=2)
    first = _plan(worker)
    assert len(first.frontier) == 2
    after_first = runtime.status(TASK_ID)["spent"]
    # 两个意图还在前沿（未执行）：下一次规划不得再认领新 cell
    second = _plan(worker)
    assert len(second.frontier) == 2
    assert runtime.status(TASK_ID)["spent"] == pytest.approx(after_first)
    assert graph.intent_count() == 2


def test_fanout_disabled_still_hands_matrix_intent_to_serial_step(
        monkeypatch, _isolated_graph_and_matrix):
    runtime = _isolated_graph_and_matrix
    _seed_rich_asset(asset_service.get_asset_graph())
    graph = ExplorationGraph(clock=lambda: 100.0)
    worker = _worker_with_graph(runtime, graph, monkeypatch, concurrency=2)
    monkeypatch.setenv("AIAS_FANOUT", "0")  # 显式旧行为开关
    plan = _plan(worker)
    assert plan.serial is True and plan.reason == "fanout_disabled"
    assert len(plan.frontier) == 1
    assert plan.frontier[0].payload["matrix_cell"]["cell_id"]
    assert worker._first_frontier_intent_id(plan) is not None
    assert runtime.status(TASK_ID)["spent"] > 0


# --------------------------------------------------------------------------- 7 service 端到端
def _service_setup(runtime, client=None, observation=None):
    from test_wiring_service import FakeClient, FakeExecutor, FakeLLM, FakeRouter

    client = client or FakeClient(TASK_ID)
    client.task = {"taskId": TASK_ID, "target": TARGET, "state": "running", "scope": {}}
    llm = FakeLLM("recon.http")
    service = ReasoningRuntime(
        reasoner=Reasoner(llm),
        router=FakeRouter("http_request"),
        executor=FakeExecutor(observation),
        client=client,
        matrix_runtime=runtime,
    )
    worker = RuntimeWorker(runtime=service, client=client, interval=0,
                           matrix_runtime=runtime)
    return service, worker, client, llm


def test_worker_plan_to_service_step_records_done_and_prompt_assignment(
        monkeypatch, _isolated_graph_and_matrix):
    runtime = _isolated_graph_and_matrix
    _seed_rich_asset(asset_service.get_asset_graph())
    monkeypatch.setenv("AIAS_ENGINE_TICK", "0")
    monkeypatch.setenv("AIAS_RUNTIME_MAX_CONCURRENT_TASKS", "1")
    monkeypatch.setenv("AIAS_FANOUT", "1")
    monkeypatch.setenv("AIAS_FANOUT_CONCURRENCY", "1")
    monkeypatch.delenv("RUNTIME_USER_INTENT", raising=False)
    service, worker, client, llm = _service_setup(runtime)

    state = {"steps": 0, "seconds": 0, "tokens": 0, "context": {}}
    plan = asyncio.run(worker._intent_plan(
        TASK_ID, state, limits=worker.budgets(), task_intent="检查订单接口"))
    intent_id = worker._first_frontier_intent_id(plan)
    assert intent_id is not None
    cell = service._graph_for(TASK_ID).get_intent(intent_id).payload["matrix_cell"]

    result = asyncio.run(service.step(
        TASK_ID, intent_id=intent_id, user_intent="检查订单接口", budget=plan.budget))
    prompt = llm.calls[0]["payload"]
    assert f"cell_id={cell['cell_id']}" in prompt["user_intent"]
    assert f"test_kind={cell['test_kind']}" in prompt["user_intent"]
    assert f"payload_ref={cell['payload_ref']}" in prompt["user_intent"]
    assert len(prompt["user_intent"]) <= 600, "有界：reasoner 只截 600 字也完整可见"
    assert result["exploration"]["intent_id"] == intent_id, "复用 worker 建的真实意图"

    assert result["matrix"]["state"] == "done"
    status = runtime.status(TASK_ID)
    row = next(item for item in status["cells"] if item["cell_id"] == cell["cell_id"])
    assert row["state"] == "done"
    assert row["evidence_refs"] == [item["id"] for item in client.evidence]
    assert row["evidence_refs"], "done 必须有 backend evidence id 支撑"


def test_service_step_without_backend_evidence_blocks_cell(
        monkeypatch, _isolated_graph_and_matrix):
    runtime = _isolated_graph_and_matrix
    _seed_rich_asset(asset_service.get_asset_graph())
    from test_wiring_service import FakeClient

    class _NoEvidenceClient(FakeClient):
        async def add_evidence(self, task_id, evidence_type, source, summary, payload=None):
            raise RuntimeError("backend evidence write failed")

    monkeypatch.setenv("AIAS_FANOUT", "1")
    monkeypatch.setenv("AIAS_FANOUT_CONCURRENCY", "1")
    monkeypatch.delenv("RUNTIME_USER_INTENT", raising=False)
    service, worker, client, llm = _service_setup(
        runtime, client=_NoEvidenceClient(TASK_ID))
    state = {"steps": 0, "seconds": 0, "tokens": 0, "context": {}}
    plan = asyncio.run(worker._intent_plan(
        TASK_ID, state, limits=worker.budgets(), task_intent="检查订单接口"))
    intent_id = worker._first_frontier_intent_id(plan)
    cell = service._graph_for(TASK_ID).get_intent(intent_id).payload["matrix_cell"]

    result = asyncio.run(service.step(TASK_ID, intent_id=intent_id,
                                     user_intent="检查订单接口", budget=plan.budget))
    assert result["matrix"]["state"] == "blocked"
    assert result["matrix"]["reason"], "blocked 必须说明为什么没有结论"
    status = runtime.status(TASK_ID)
    row = next(item for item in status["cells"] if item["cell_id"] == cell["cell_id"])
    assert row["state"] == "blocked" and row["evidence_ids"] == []
    assert status["counts"]["done"] == 0


def test_service_step_exception_blocks_cell(_isolated_graph_and_matrix):
    runtime = _isolated_graph_and_matrix
    _seed_rich_asset(asset_service.get_asset_graph())
    service, _worker, client, llm = _service_setup(runtime)
    assignment = runtime.claim_next(TASK_ID, task_budget={"steps_limit": 400})
    graph = service._graph_for(TASK_ID)
    intent_id = graph.add_intent({"summary": assignment["summary"],
                                  "task_id": TASK_ID, "matrix_cell": assignment},
                                 origin="matrix")

    async def _boom(*args, **kwargs):
        raise TimeoutError("llm call timed out")

    service._decide = _boom  # type: ignore[assignment]
    with pytest.raises(TimeoutError):
        asyncio.run(service.step(TASK_ID, intent_id=intent_id))
    row = next(item for item in runtime.status(TASK_ID)["cells"]
               if item["cell_id"] == assignment["cell_id"])
    assert row["state"] == "blocked"
    assert "TimeoutError" in row["reason"]


def test_parallel_step_many_delivers_each_cell_and_completes_both(
        monkeypatch, _isolated_graph_and_matrix):
    runtime = _isolated_graph_and_matrix
    _seed_rich_asset(asset_service.get_asset_graph())
    monkeypatch.setenv("AIAS_FANOUT", "1")
    monkeypatch.setenv("AIAS_FANOUT_CONCURRENCY", "2")
    monkeypatch.setenv("AIAS_ENGINE_TICK", "0")
    monkeypatch.setenv("AIAS_RUNTIME_MAX_CONCURRENT_TASKS", "1")
    monkeypatch.delenv("RUNTIME_USER_INTENT", raising=False)
    service, worker, client, llm = _service_setup(runtime)
    counter = {"n": 0}
    original = llm.chat_json

    async def _distinct_actions(system_prompt, user_payload):
        counter["n"] += 1
        frame = await original(system_prompt, user_payload)
        frame = dict(frame)
        frame["next_action"] = f"按矩阵指派执行第 {counter['n']} 个验证动作"
        return frame

    llm.chat_json = _distinct_actions  # type: ignore[assignment]
    state = {"steps": 0, "seconds": 0, "tokens": 0, "context": {}}
    plan = asyncio.run(worker._intent_plan(
        TASK_ID, state, limits=worker.budgets(), task_intent="检查订单接口"))
    assert plan.serial is False and len(plan.frontier) == 2
    cells = {node.payload["matrix_cell"]["cell_id"]: node.payload["matrix_cell"]
             for node in plan.frontier}

    out = asyncio.run(service.step_many(
        TASK_ID, intents=list(plan.frontier), concurrency=2,
        user_intent="检查订单接口", budget=plan.budget, budget_shares=list(plan.shares)))
    prompts = [call["payload"]["user_intent"] for call in llm.calls]
    assert len(prompts) >= 2
    for cell_id, cell in cells.items():
        assert any(f"cell_id={cell_id}" in text and f"test_kind={cell['test_kind']}" in text
                   for text in prompts), f"并行子步没收到 cell#{cell_id} 指派"
    status = runtime.status(TASK_ID)
    for cell_id in cells:
        row = next(item for item in status["cells"] if item["cell_id"] == cell_id)
        assert row["state"] == "done", row
        assert row["evidence_refs"]
    assert status["counts"]["done"] == 2
    assert out.get("results"), "并行结果应逐子步返回"
