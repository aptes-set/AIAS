# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.dag。
# 对应能力现由 任务树改为 app/agent/tree.py + backend 存储；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""0.2 DAG 单测：环检测（insert + patch 双向）、CAS 领取、反向依赖、统计。"""

from __future__ import annotations

import unittest

from app.agents.dag import (
    ClaimRejected,
    CycleDetected,
    Dag,
    Node,
    NodeNotFound,
)


def fact(node_id: str, parents: list[str] | None = None) -> Node:
    return Node(node_id=node_id, node_type="fact", parent_ids=parents or [], content=f"{node_id} 观测")


def intent(node_id: str, parents: list[str] | None = None, **kw) -> Node:
    base = dict(node_id=node_id, node_type="intent", parent_ids=parents or [],
                content=f"{node_id} 假设")
    base.update(kw)
    return Node(**base)


class InsertCycleTest(unittest.TestCase):
    def test_add_ok(self) -> None:
        dag = Dag("t")
        dag.add(fact("fact-1"))
        dag.add(intent("intent-1", ["fact-1"]))
        self.assertEqual(len(dag), 2)
        self.assertEqual(dag.children_of("fact-1"), {"intent-1"})

    def test_self_parent_rejected(self) -> None:
        dag = Dag("t")
        with self.assertRaises(CycleDetected):
            dag.add(intent("intent-1", ["intent-1"]))

    def test_missing_parent_rejected(self) -> None:
        dag = Dag("t")
        with self.assertRaises(NodeNotFound):
            dag.add(intent("intent-1", ["fact-ghost"]))

    def test_two_node_cycle_rejected(self) -> None:
        dag = Dag("t")
        dag.add(Node(node_id="a", node_type="intent", parent_ids=[]))
        dag.add(Node(node_id="b", node_type="intent", parent_ids=["a"]))
        with self.assertRaises(CycleDetected):
            dag.add(Node(node_id="c", node_type="intent", parent_ids=["b"]))
            dag.patch("a", expected_version=0, parent_ids=["c"])

    def test_deep_cycle_rejected(self) -> None:
        dag = Dag("t")
        dag.add(Node(node_id="n0", node_type="fact"))
        for i in range(1, 5):
            dag.add(Node(node_id=f"n{i}", node_type="intent", parent_ids=[f"n{i-1}"]))
        with self.assertRaises(CycleDetected):
            # n0 <- n4 会闭合 n0→n1→n2→n3→n4→n0
            dag.patch("n0", expected_version=0, parent_ids=["n4"])

    def test_duplicate_id_rejected(self) -> None:
        dag = Dag("t")
        dag.add(fact("fact-1"))
        with self.assertRaises(ValueError):
            dag.add(fact("fact-1"))


class PatchCycleTest(unittest.TestCase):
    def test_patch_parents_without_cycle(self) -> None:
        dag = Dag("t")
        dag.add(fact("fact-1"))
        dag.add(fact("fact-2"))
        dag.add(intent("intent-1", ["fact-1"]))
        updated = dag.patch("intent-1", expected_version=0, parent_ids=["fact-1", "fact-2"])
        self.assertEqual(updated.parent_ids, ["fact-1", "fact-2"])
        self.assertEqual(updated.version, 1)
        self.assertIn("intent-1", dag.children_of("fact-2"))

    def test_patch_removes_stale_child_edge(self) -> None:
        dag = Dag("t")
        dag.add(fact("fact-1", []))
        dag.add(fact("fact-2", []))
        dag.add(intent("intent-1", ["fact-1"]))
        dag.patch("intent-1", expected_version=0, parent_ids=["fact-2"])
        self.assertNotIn("intent-1", dag.children_of("fact-1"))
        self.assertIn("intent-1", dag.children_of("fact-2"))

    def test_patch_cycle_rejected(self) -> None:
        dag = Dag("t")
        dag.add(Node(node_id="a", node_type="intent"))
        dag.add(Node(node_id="b", node_type="intent", parent_ids=["a"]))
        with self.assertRaises(CycleDetected):
            dag.patch("a", expected_version=0, parent_ids=["b"])

    def test_patch_version_conflict(self) -> None:
        dag = Dag("t")
        dag.add(fact("fact-1"))
        with self.assertRaises(ClaimRejected):
            dag.patch("fact-1", expected_version=5, parent_ids=[])


class ClaimTest(unittest.TestCase):
    def test_claim_increments(self) -> None:
        dag = Dag("t")
        dag.add(intent("intent-1"))
        claimed = dag.claim("intent-1")
        self.assertEqual(claimed.status, "verifying")
        self.assertEqual(claimed.attempts, 1)
        self.assertEqual(claimed.version, 1)

    def test_claim_exhausted(self) -> None:
        dag = Dag("t")
        dag.add(intent("intent-1", attempts=20, max_attempts=20))
        with self.assertRaises(ClaimRejected):
            dag.claim("intent-1")

    def test_claim_done_status_rejected(self) -> None:
        dag = Dag("t")
        dag.add(intent("intent-1", status="confirmed"))
        with self.assertRaises(ClaimRejected):
            dag.claim("intent-1")

    def test_only_one_of_two_claims_with_same_version_succeeds(self) -> None:
        dag = Dag("t")
        dag.add(intent("intent-1"))
        dag.claim("intent-1")
        # 第二次 claim 时版本已+1，模拟并发下另一个实例拿着旧快照
        with self.assertRaises(ClaimRejected):
            dag.patch("intent-1", expected_version=0, parent_ids=[])


class QueryTest(unittest.TestCase):
    def test_next_claimable_prefers_pending(self) -> None:
        dag = Dag("t")
        dag.add(intent("intent-a", status="verifying", attempts=1))
        dag.add(intent("intent-b"))
        self.assertEqual(dag.next_claimable().node_id, "intent-b")

    def test_next_claimable_none_when_done(self) -> None:
        dag = Dag("t")
        dag.add(intent("intent-a", status="confirmed"))
        self.assertIsNone(dag.next_claimable())

    def test_descendants(self) -> None:
        dag = Dag("t")
        dag.add(fact("fact-1"))
        dag.add(intent("intent-1", ["fact-1"]))
        dag.add(intent("intent-2", ["intent-1"]))
        self.assertEqual(dag.descendants("fact-1"), {"intent-1", "intent-2"})

    def test_stats(self) -> None:
        dag = Dag("t")
        dag.add(fact("fact-1"))
        dag.add(intent("intent-1", ["fact-1"]))
        dag.add(intent("intent-2", ["fact-1"], status="confirmed"))
        dag.add(intent("intent-3", ["fact-1"], status="needs_human"))
        stats = dag.stats()
        self.assertEqual(stats["total"], 3)
        self.assertEqual(stats["pending"], 1)
        self.assertEqual(stats["confirmed"], 1)
        self.assertEqual(stats["needs_human"], 1)


if __name__ == "__main__":
    unittest.main()
