"""planner 拓扑扩展策略（B2 并行 agent loop 的最后一块）：宽度 / 深度 / 预算 / 指纹 / 降级。

六条判据，每条都是**具体数字**（"看起来对"不算）：

1. 宽度上限：``max_width=3``、前沿 10 个候选 → 恰好新增 **3** 条；
2. 深度衰减：7 层血缘链 → 第 7 层不再长子节点，改成 **1** 条 ``deepen_probe``；
3. 预算节流：``B=100, c=80, width=3`` → 只产出 **1** 条且 ``budget_throttled=True``；
4. 指纹去重：同一候选提交两次 → 第二次 ``added=0, skipped_dup=1``；
5. 开关关闭：``AIAS_PLANNER_TOPOLOGY=0`` → ``added=0``，planner 走旧路径
   （旧函数调用 **1** 次、新函数 **0** 次）；
6. 图不可用（``graph=None`` / 读前沿抛 / ``add_intent`` 抛）→ ``added=0`` 且**不抛**。

另加三条接线判据：槽位（``slots``）只补差额、``planner_topology`` 事件确实落一条、
worker 的 ``_intent_plan`` 在**空前沿**上补完意图后真的能进并行轮（否则"并行"永远只有 1 条）。

全部在本地假件上跑：不打真模型、不连 redis。
"""
from __future__ import annotations

import asyncio

from reference.legacy import planner
from app.agent.tree import initial_tree
from app.runtime import topology
from app.runtime.exploration import ExplorationGraph
from app.runtime.worker import RuntimeWorker


# ------------------------------------------------------------------ 假件


def _config(**overrides) -> topology.TopologyConfig:
    """固定配置（不读环境变量）：用例之间互不污染。"""
    base = {"enabled": True, "max_width": 3, "max_depth": 6}
    base.update(overrides)
    return topology.TopologyConfig(**base)


def _graph(*summaries: str) -> ExplorationGraph:
    """造一张前沿里有 N 个 queued 意图的探索图（id 从 1 开始，与真实图一致）。"""
    graph = ExplorationGraph(clock=lambda: 100.0)
    for text in summaries:
        graph.add_intent({"summary": text})
    return graph


def _chain(levels: int) -> tuple[ExplorationGraph, int]:
    """造一条 ``levels`` 层的血缘链（``payload["parent_id"]`` 串起来），返回 (图, 叶子 id)。"""
    graph = ExplorationGraph(clock=lambda: 100.0)
    node_id = graph.add_intent({"summary": "L1", "parent_id": ""})
    for level in range(2, int(levels) + 1):
        node_id = graph.add_intent({"summary": f"L{level}", "parent_id": node_id})
    return graph, node_id


class _Client:
    """假 backend：只记事件（worker/planner 都只用 append_event）。"""

    def __init__(self) -> None:
        self.events: list[tuple[str, str, dict]] = []

    async def append_event(self, task_id: str, event_type: str, payload) -> dict:
        self.events.append((str(task_id), str(event_type), dict(payload or {})))
        return {"type": event_type}

    def rows(self, name: str) -> list[dict]:
        return [payload for _tid, event_type, payload in self.events if event_type == name]


# ------------------------------------------------------- 1) 宽度上限


def test_width_cap_adds_exactly_max_width_intents():
    graph = _graph(*[f"cand-{n}" for n in range(10)])
    before = graph.intent_count()

    decision = asyncio.run(topology.expand(
        graph=graph, task_id="t1", concurrency=10, config=_config(max_width=3)))

    assert (decision.width, decision.added) == (3, 3), \
        f"max_width=3 且前沿 10 个候选 → 恰好 3 条：{decision.as_dict()}"
    assert decision.candidates == 10, "候选池就是前沿那 10 条"
    assert graph.intent_count() == before + 3, "图里只多了 3 个意图"
    assert decision.reason == topology.REASON_EXPANDED
    assert decision.budget_throttled is False and decision.depth_limited == 0

    fresh = [node for node in graph.list_intents() if node.id > before]
    assert [node.payload["parent_id"] for node in fresh] == ["1", "2", "3"], \
        "父节点多时分散扩张（一条父节点一个子），不是全压在第一根上"
    assert all(node.payload["origin"] == "planner_topology" for node in fresh)
    assert all("probe" not in node.payload for node in fresh), "常规分支不是 deepen 探针"


def test_width_follows_concurrency_when_it_is_narrower_than_max_width():
    graph = _graph(*[f"cand-{n}" for n in range(10)])
    decision = asyncio.run(topology.expand(
        graph=graph, task_id="t1", concurrency=2, config=_config(max_width=8)))

    assert decision.width == 2, "width = min(max_width, 并发度)"
    assert decision.added == 2


def test_slots_gate_only_fills_the_free_capacity():
    graph = _graph("a", "b", "c")

    full = asyncio.run(topology.expand(
        graph=graph, task_id="t1", concurrency=3, slots=0, config=_config()))
    assert full.added == 0 and full.reason == topology.REASON_FRONTIER_FULL
    assert graph.intent_count() == 3, "槽位满了不许再往图里塞意图"

    one = asyncio.run(topology.expand(
        graph=graph, task_id="t1", concurrency=3, slots=1, config=_config()))
    assert (one.width, one.added) == (1, 1), "只剩 1 个空位就只补 1 条"


# ------------------------------------------------------- 2) 深度衰减


def test_depth_decay_turns_the_seventh_level_into_one_deepen_probe():
    graph, leaf_id = _chain(7)
    leaf = graph.get_intent(leaf_id)
    assert topology.node_depth(leaf, graph.get_intent) == 7, "血缘层级：根 = 1，链长 7 → 7"
    before = graph.intent_count()

    decision = asyncio.run(topology.expand(
        graph=graph, parents=[leaf], task_id="t1", concurrency=3, config=_config(max_depth=6)))

    assert decision.added == 1, "到顶不再长子节点，但必须产出 1 条验证意图"
    assert decision.deepen == 1
    assert decision.depth_limited == decision.candidates, "该父节点的候选全被层级挡住"
    assert decision.reason == topology.REASON_DEPTH_LIMITED

    fresh = [node for node in graph.list_intents() if node.id > before]
    assert len(fresh) == 1
    assert fresh[0].payload["probe"] == topology.DEEPEN_PROBE
    assert fresh[0].payload["parent_id"] == str(leaf_id), "验证意图挂在到顶的那个节点上"
    assert fresh[0].payload.get("branch") is None, "deepen 不是「并行分支」"


def test_depth_below_the_cap_still_expands_children():
    graph, leaf_id = _chain(5)
    leaf = graph.get_intent(leaf_id)
    assert topology.node_depth(leaf, graph.get_intent) == 5

    decision = asyncio.run(topology.expand(
        graph=graph, parents=[leaf], task_id="t1", concurrency=3, config=_config(max_depth=6)))

    assert decision.deepen == 0 and decision.depth_limited == 0
    assert decision.added == 3, "没到顶就正常长分支（子节点层级 6 <= 6）"


def test_depth_at_the_cap_is_not_yet_over_it():
    """边界：层级 6 没有"超过" max_depth=6，仍可再扩一层；7 才到顶（见上一条）。"""
    graph, leaf_id = _chain(6)
    leaf = graph.get_intent(leaf_id)
    assert topology.node_depth(leaf, graph.get_intent) == 6

    decision = asyncio.run(topology.expand(
        graph=graph, parents=[leaf], task_id="t1", concurrency=1, config=_config(max_depth=6)))

    assert decision.deepen == 0 and decision.depth_limited == 0
    assert decision.added == 1, "6 层 > 6 不成立 → 还能扩一条子节点（层级 7）"


def test_depth_is_computed_from_lineage_only():
    graph, leaf_id = _chain(3)
    leaf = graph.get_intent(leaf_id)
    assert topology.node_depth(leaf, graph.get_intent) == 3
    shallow = graph.get_intent(1)
    assert topology.node_depth(shallow, graph.get_intent) == 1


# ------------------------------------------------------- 3) 预算节流


def test_budget_throttle_keeps_one_intent_and_flags_it():
    graph = _graph("a", "b", "c")

    decision = asyncio.run(topology.expand(
        graph=graph, task_id="t1", concurrency=3, remaining_budget=100, cost=80,
        config=_config(max_width=3)))

    assert decision.width == 3, "宽度本身没被预算改：改的是这一轮真扩几条"
    assert decision.budget_throttled is True
    assert decision.added == 1, "B=100 装不下 80×3 → 只产出 1 条"
    assert decision.cost == 80
    assert graph.intent_count() == 3 + 1, "3 个候选父节点 + 只扩出来的那 1 条"
    assert decision.reason == topology.REASON_BUDGET_THROTTLED


def test_budget_that_covers_the_whole_width_does_not_throttle():
    graph = _graph("a", "b", "c")

    decision = asyncio.run(topology.expand(
        graph=graph, task_id="t1", concurrency=3, remaining_budget=1000, cost=80,
        config=_config(max_width=3)))

    assert decision.budget_throttled is False
    assert decision.added == 3, "1000 >= 80×3 → 整宽照扩"


def test_default_cost_uses_the_budget_shares_caliber():
    assert topology.intent_cost(300, 3) == 100, "c = B // width（intent_parallel.budget_shares）"
    assert topology.intent_cost(0, 3) == 0
    assert topology.budget_allows(300, 100, 3) is True
    assert topology.budget_allows(299, 100, 3) is False


# ------------------------------------------------------- 4) 指纹去重


def test_identical_candidate_is_skipped_by_fingerprint():
    graph = ExplorationGraph(clock=lambda: 100.0)
    candidate = {"tool": "http_probe", "args": {"url": "http://t/one"}, "target": "http://t"}

    first = asyncio.run(topology.expand(
        graph=graph, task_id="t1", candidates=[candidate], concurrency=1, config=_config()))
    assert (first.added, first.skipped_dup) == (1, 0)

    second = asyncio.run(topology.expand(
        graph=graph, task_id="t1", candidates=[candidate], concurrency=1, config=_config()))
    assert second.added == 0 and second.skipped_dup == 1, \
        f"同指纹第二次必须被挡掉：{second.as_dict()}"
    assert second.reason == topology.REASON_DUPLICATES_ONLY
    assert graph.intent_count() == 1, "图里只留第一次那一条"


def test_text_candidates_are_deduped_by_content_fingerprint():
    graph = ExplorationGraph(clock=lambda: 100.0)
    # 纯文本候选没有 tool/args → fingerprint_intent 给空串，退回「摘要 + 父节点」口径；
    # 连摘要都没有的候选不给指纹（不参与去重，别把不同分支折成一条）。
    assert topology.fingerprint_of({"summary": "验一次 /login"}).startswith("content:")
    assert topology.fingerprint_of({"summary": ""}) == ""

    twice = asyncio.run(topology.expand(
        graph=graph, task_id="t1",
        candidates=[{"summary": "验一次 /login 的 JWT 校验", "parent_id": "1"},
                    {"summary": "验一次 /login 的 JWT 校验", "parent_id": "1"}],
        concurrency=3, config=_config()))
    assert (twice.added, twice.skipped_dup) == (1, 1), "同一批里的重复也只留一条"


# ---------------------------------------------- 5) 开关关闭 / 打开两条路径


def test_switch_off_keeps_the_legacy_strategy_and_never_calls_topology(monkeypatch):
    monkeypatch.setenv(topology.ENV_TOPOLOGY, "0")
    calls = {"legacy": 0, "topology": 0}
    real_legacy = planner._expand_next_step_legacy

    def _legacy(tree):
        calls["legacy"] += 1
        return real_legacy(tree)

    async def _topology(tree, **kwargs):
        calls["topology"] += 1
        raise AssertionError("AIAS_PLANNER_TOPOLOGY=0 时不许走拓扑路径")

    monkeypatch.setattr(planner, "_expand_next_step_legacy", _legacy)
    monkeypatch.setattr(planner, "_expand_next_step_topology", _topology)

    tree = initial_tree("https://app.example")
    for item in tree["hypotheses"]:
        item["status"] = "exhausted"

    active, decision = asyncio.run(planner._next_step_expansion(tree, step=3, budget=20))

    assert calls == {"legacy": 1, "topology": 0}, f"旧路径 1 次、新路径 0 次：{calls}"
    assert decision.added == 0 and decision.enabled is False
    assert decision.changed is True, "旧路径加了 pivot 假设 → 调用方照旧推一次树"
    assert active["claim"] == planner.LEGACY_PIVOT_CLAIM, "关闭时假设内容逐字不变"
    assert [item["status"] for item in tree["hypotheses"]].count("open") == 1


def test_switch_off_matches_the_literal_legacy_snippet(monkeypatch):
    """零差异的结构证据：关闭开关时，扩出来的假设与**改动前那三行**逐字等价。

    参照物是把改动前的原文抄一遍（``_legacy_reference``）：同一棵树跑两遍，
    假设的 id / claim / parent_id / 状态顺序必须完全一致（``created_at`` 是墙钟，
    不参与比较）。
    """
    monkeypatch.setenv(topology.ENV_TOPOLOGY, "0")

    def _legacy_reference(tree):
        from app.agent.tree import add_hypothesis, next_hypothesis

        active = next_hypothesis(tree)
        if active is None:
            active = add_hypothesis(
                tree,
                "当前 open 假设已耗尽；从尚未验证的攻击面提出一个新的可验证假设",
                dimension="pivot",
            )
        return active

    def _shape(tree):
        return [(item["id"], item["claim"], item["parent_id"], item["status"], item["dimension"])
                for item in tree["hypotheses"]]

    reference_tree = initial_tree("https://app.example")
    real_tree = initial_tree("https://app.example")
    for item in reference_tree["hypotheses"] + real_tree["hypotheses"]:
        item["status"] = "exhausted"          # 逼到"没有 open 假设"那条分支
    assert _shape(reference_tree) == _shape(real_tree)

    reference_active = _legacy_reference(reference_tree)
    real_active, decision = asyncio.run(planner._next_step_expansion(real_tree, step=2, budget=10))

    assert _shape(real_tree) == _shape(reference_tree), "关闭时假设树必须与旧代码逐字相同"
    assert (real_active["id"], real_active["claim"]) == (reference_active["id"],
                                                          reference_active["claim"])
    assert decision.changed is True and decision.added == 0


def test_switch_on_expands_up_to_width_hypotheses(monkeypatch):
    monkeypatch.setenv(topology.ENV_TOPOLOGY, "1")
    monkeypatch.setenv(topology.ENV_MAX_WIDTH, "3")
    monkeypatch.delenv("AIAS_FANOUT_CONCURRENCY", raising=False)

    tree = initial_tree("https://app.example")
    for item in tree["hypotheses"]:
        item["status"] = "exhausted"

    active, decision = asyncio.run(planner._next_step_expansion(tree))

    assert decision.added == 3, f"宽度 = min(3, 并发度 3)：{decision.as_dict()}"
    assert len(tree["hypotheses"]) == 1 + 3
    assert all(item["parent_id"] == "H1" for item in tree["hypotheses"][1:])
    assert active["status"] == "open" and active["id"] in {"H2", "H3", "H4"}


def test_switch_on_keeps_a_single_active_hypothesis_untouched(monkeypatch):
    monkeypatch.setenv(topology.ENV_TOPOLOGY, "1")
    tree = initial_tree("https://app.example")
    before = len(tree["hypotheses"])

    active, decision = asyncio.run(planner._next_step_expansion(tree, step=1, budget=0))

    assert active["id"] == "H1", "有 open 假设时只认它（与改动前一致）"
    assert decision.added == 0 and decision.reason == topology.REASON_READY
    assert len(tree["hypotheses"]) == before, "不需要扩的时候一条都不许加"


# ------------------------------------------------------- 6) 图不可用不抛


def test_graph_unavailable_returns_zero_and_never_raises():
    none_decision = asyncio.run(topology.expand(
        graph=None, task_id="t1", concurrency=3, config=_config()))
    assert none_decision.added == 0
    assert none_decision.reason == topology.REASON_GRAPH_UNAVAILABLE
    assert none_decision.gained == []

    class _BrokenReads:
        def frontier(self, limit=50, include_stale=False):
            raise RuntimeError("frontier exploded")

        def list_intents(self, *args, **kwargs):
            raise RuntimeError("intents exploded")

    broken = asyncio.run(topology.expand(
        graph=_BrokenReads(), task_id="t1", concurrency=3, config=_config()))
    assert broken.added == 0 and broken.degraded == ""   # 读不到 = 没候选，不是写失败
    assert broken.reason == topology.REASON_NO_CANDIDATES

    class _BrokenWrite(_BrokenReads):
        def frontier(self, limit=50, include_stale=False):
            return []

        def list_intents(self, *args, **kwargs):
            return [{"id": 1, "payload": {"summary": "唯一父节点"}}]

        def add_intent(self, *args, **kwargs):
            raise RuntimeError("add_intent exploded")

    failed = asyncio.run(topology.expand(
        graph=_BrokenWrite(), task_id="t1", concurrency=3, config=_config()))
    assert failed.added == 0
    assert failed.degraded.startswith("add_intent: RuntimeError"), failed.degraded


def test_disabled_returns_zero_without_touching_the_graph():
    graph = _graph("a", "b", "c")
    decision = asyncio.run(topology.expand(
        graph=graph, task_id="t1", concurrency=3, config=_config(enabled=False)))
    assert decision.added == 0 and decision.reason == topology.REASON_DISABLED
    assert graph.intent_count() == 3


# ------------------------------------------------------- 观测：事件


def test_expansion_emits_one_planner_topology_event():
    client = _Client()
    graph = _graph("a", "b", "c")

    decision = asyncio.run(topology.expand(
        graph=graph, task_id="t1", concurrency=3, client=client, config=_config()))

    rows = client.rows(topology.EVENT_NAME)
    assert len(rows) == 1, f"一次扩展只落一条事件：{client.events}"
    assert rows[0]["added"] == 3 and decision.added == 3
    assert rows[0]["width"] == 3 and rows[0]["depth_max"] == 6
    assert rows[0]["budget_throttled"] is False and rows[0]["reason"] == topology.REASON_EXPANDED
    assert rows[0]["gained"] == decision.gained, "事件里的意图 id 与返回值一致"


def test_audit_failure_never_breaks_the_expansion():
    class _BrokenClient:
        async def append_event(self, *args, **kwargs):
            raise RuntimeError("audit backend down")

    graph = _graph("x", "y", "z")
    decision = asyncio.run(topology.expand(
        graph=graph, task_id="t1", concurrency=3, client=_BrokenClient(), config=_config()))
    assert decision.added == 3, "审计写失败只影响可观测性，不影响扩展"


# ------------------------------------------------------- 接线：worker 补前沿


def test_worker_intent_plan_fills_the_parallel_round_from_an_empty_frontier(monkeypatch,
                                                                           tmp_path):
    monkeypatch.setenv("AIAS_FANOUT", "1")
    monkeypatch.setenv("AIAS_FANOUT_CONCURRENCY", "3")
    monkeypatch.setenv(topology.ENV_MAX_WIDTH, "3")
    monkeypatch.setenv("RUNTIME_PAUSE_FILE", str(tmp_path / "runtime.pause"))
    monkeypatch.delenv("REDIS_URL", raising=False)

    graph = ExplorationGraph(clock=lambda: 100.0)
    done = graph.add_intent({"summary": "上一步已经做完的意图"})
    graph.claim_intent(done, owner="runtime:t1", lease_seconds=30)
    graph.release_lease(done, owner="runtime:t1", outcome="done")
    assert graph.frontier(limit=3) == [], "起点是空前沿（并行轮本来没意图可跑）"

    class _Runtime:
        async def graph_for(self, task_id):
            return graph

        async def step(self, *args, **kwargs):   # 不许走旧单步
            raise AssertionError("前沿补完之后不该再退化成串行")

    client = _Client()
    worker = RuntimeWorker(client=client, runtime=_Runtime(), interval=0)
    state = {"steps": 0, "seconds": 0, "tokens": 0, "context": {}}
    plan = asyncio.run(worker._intent_plan("t1", state, hint="", limits={"tokens": 1000}))

    assert plan.serial is False, f"补完前沿必须能进并行轮：{plan.reason or plan.degraded}"
    assert len(plan.frontier) == 3
    assert graph.intent_count() == 4, "1 条已完成的 + 3 条新补的"
    rows = client.rows(topology.EVENT_NAME)
    assert len(rows) == 1 and rows[0]["added"] == 3

    again = asyncio.run(worker._intent_plan("t1", state, hint="", limits={"tokens": 1000}))
    assert len(again.frontier) == 3, "槽位已满 → 不再扩（前沿还是 3 条）"
    assert graph.intent_count() == 4


def test_worker_never_refills_a_frontier_that_already_runs_in_parallel(monkeypatch,
                                                                      tmp_path):
    """前沿已经有 ≥2 条 → build_plan 已经能进并行轮，拓扑层一条都不许补。

    这条锁的是既有口径（``tests/test_worker_step_cost.py``）：步数按**真正派发出去**
    的意图数收，不按并发上限收；补满前沿等于偷偷把一轮 2 步变成 3 步。
    """
    monkeypatch.setenv("AIAS_FANOUT", "1")
    monkeypatch.setenv("AIAS_FANOUT_CONCURRENCY", "3")
    monkeypatch.setenv("RUNTIME_PAUSE_FILE", str(tmp_path / "runtime.pause"))
    monkeypatch.delenv("REDIS_URL", raising=False)

    graph = _graph("alpha", "beta")
    client = _Client()

    class _Runtime:
        async def graph_for(self, task_id):
            return graph

    worker = RuntimeWorker(client=client, runtime=_Runtime(), interval=0)
    state = {"steps": 0, "seconds": 0, "tokens": 0, "context": {}}
    plan = asyncio.run(worker._intent_plan("t1", state, hint="", limits={"tokens": 1000}))

    assert plan.serial is False and len(plan.frontier) == 2
    assert graph.intent_count() == 2, "已经够并行就不许再扩"
    assert client.rows(topology.EVENT_NAME) == [], "没尝试扩展就没有 planner_topology 事件"


def test_worker_intent_plan_leaves_the_graph_alone_when_fanout_is_off(monkeypatch,
                                                                      tmp_path):
    monkeypatch.setenv("AIAS_FANOUT", "0")
    monkeypatch.setenv("RUNTIME_PAUSE_FILE", str(tmp_path / "runtime.pause"))
    monkeypatch.delenv("REDIS_URL", raising=False)

    graph = _graph("only")
    before = graph.intent_count()

    class _Runtime:
        async def graph_for(self, task_id):
            return graph

    worker = RuntimeWorker(client=_Client(), runtime=_Runtime(), interval=0)
    state = {"steps": 0, "seconds": 0, "tokens": 0, "context": {}}
    plan = asyncio.run(worker._intent_plan("t1", state, hint="", limits={"tokens": 1000}))

    assert plan.serial is True and plan.reason == "fanout_disabled"
    assert graph.intent_count() == before, "AIAS_FANOUT=0 时一条意图都不许补"


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(0)
