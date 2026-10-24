"""0.2 Fact-Intent DAG：环检测、CAS 领取、反向依赖。

为什么单独成模块：v1.1 只在"插入时"做环检测，而 PATCH ``parent_ids`` 同样能造环
——运行期造出的环让 Exploit 无限消费 token，且不报错。所以 insert 与 patch 必须
走**同一个**校验函数。

内存实现只用于单测与本地推演；生产走仓库层，SQL 语句以本模块常量为唯一来源，
避免"文档写一套、代码写另一套"。
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Iterable, Mapping

MAX_DEPTH = 100


class CycleDetected(ValueError):
    def __init__(self, node_id: str, via: str) -> None:
        super().__init__(f"cycle detected: {node_id} depends on {via}")
        self.node_id = node_id
        self.via = via


class NodeNotFound(KeyError):
    pass


class ClaimRejected(RuntimeError):
    """CAS 失败：已被他人领走、版本过期、或 attempts 已耗尽。"""


#: claim 的原子 SQL（P1-1）。affected_rows == 0 即 409。
SQL_CLAIM = """
UPDATE attack_state
   SET status = 'verifying', attempts = attempts + 1, version = version + 1
 WHERE task_id = :task_id AND node_id = :node_id
   AND status IN ('pending','verifying')
   AND version = :version AND attempts < max_attempts
"""

#: 僵死回收（§3.6）。阈值 900s > 最长工具 timeout 600s。
SQL_REAP = """
UPDATE attack_state
   SET status = 'needs_human',
       content = CONCAT(IFNULL(content,''), '\\n[reaped: no progress for 900s]'),
       version = version + 1
 WHERE node_type = 'intent' AND status = 'verifying'
   AND update_time < NOW() - INTERVAL 900 SECOND
"""


@dataclass(slots=True)
class Node:
    node_id: str
    node_type: str
    parent_ids: list[str] = field(default_factory=list)
    status: str = "pending"
    attempts: int = 0
    max_attempts: int = 20
    content: str = ""
    version: int = 0

    def is_claimable(self) -> bool:
        return self.status in ("pending", "verifying") and self.attempts < self.max_attempts


class Dag:
    """任务内的 Fact-Intent 图。一个实例对应一个 task_id。"""

    def __init__(self, task_id: str, *, max_depth: int = MAX_DEPTH) -> None:
        self.task_id = task_id
        self.max_depth = max_depth
        self._nodes: dict[str, Node] = {}
        self._children: dict[str, set[str]] = {}

    # -- 读 ---------------------------------------------------------------
    def __len__(self) -> int:
        return len(self._nodes)

    def get(self, node_id: str) -> Node:
        try:
            return self._nodes[node_id]
        except KeyError as exc:
            raise NodeNotFound(node_id) from exc

    def ancestors(self, node_id: str) -> set[str]:
        """沿 parent_ids 向上，带深度上限（防脏数据造成无限循环）。"""
        seen: set[str] = set()
        stack = list(self._nodes.get(node_id, Node(node_id, "")).parent_ids)
        depth = 0
        while stack:
            depth += 1
            if depth > self.max_depth:
                raise RecursionError(f"ancestor depth exceeded {self.max_depth} at {node_id}")
            current = stack.pop()
            if current in seen:
                continue
            seen.add(current)
            node = self._nodes.get(current)
            if node:
                stack.extend(node.parent_ids)
        return seen

    def descendants(self, node_id: str) -> set[str]:
        """反向遍历：谁依赖这个节点（`children_of` 的传递闭包）。"""
        seen: set[str] = set()
        stack = list(self._children.get(node_id, ()))
        while stack:
            current = stack.pop()
            if current in seen:
                continue
            seen.add(current)
            stack.extend(self._children.get(current, ()))
        return seen

    def children_of(self, node_id: str) -> set[str]:
        return set(self._children.get(node_id, ()))

    # -- 写 ---------------------------------------------------------------
    def add(self, node: Node) -> Node:
        if node.node_id in self._nodes:
            raise ValueError(f"duplicate node_id: {node.node_id}")
        self._check_parents(node.node_id, node.parent_ids)
        stored = replace(node, version=0)
        self._nodes[stored.node_id] = stored
        for parent in stored.parent_ids:
            self._children.setdefault(parent, set()).add(stored.node_id)
        return stored

    def patch(self, node_id: str, *, expected_version: int, parent_ids: list[str] | None = None,
              **changes) -> Node:
        """更新节点。**运行期改 parent_ids 必须重跑环检测**（v1.1 的漏洞就在这）。"""
        current = self.get(node_id)
        if current.version != expected_version:
            raise ClaimRejected(f"version mismatch: expected {expected_version}, actual {current.version}")
        if parent_ids is not None:
            self._check_parents(node_id, parent_ids, allow_existing=True)
        updated = replace(current, **changes, version=current.version + 1)
        if parent_ids is not None:
            updated.parent_ids = list(parent_ids)
            for parent in list(current.parent_ids):
                children = self._children.get(parent)
                if children:
                    children.discard(node_id)
            for parent in parent_ids:
                self._children.setdefault(parent, set()).add(node_id)
        self._nodes[node_id] = updated
        return updated

    def claim(self, node_id: str) -> Node:
        """等价于 SQL_CLAIM 的 CAS：成功则 status=verifying, attempts+1, version+1。"""
        node = self.get(node_id)
        if not node.is_claimable():
            raise ClaimRejected(
                f"{node_id} not claimable (status={node.status}, attempts={node.attempts}/{node.max_attempts})"
            )
        updated = replace(node, status="verifying", attempts=node.attempts + 1,
                          version=node.version + 1)
        self._nodes[node_id] = updated
        return updated

    def next_claimable(self) -> Node | None:
        """pending 优先，其次 verifying（断点恢复时把在飞的先捡回来）。"""
        for status in ("pending", "verifying"):
            for node in sorted(self._nodes.values(), key=lambda n: n.node_id):
                if node.node_type == "intent" and node.status == status and node.is_claimable():
                    return node
        return None

    def stats(self) -> dict[str, int]:
        base = {"total": 0, "pending": 0, "verifying": 0, "confirmed": 0,
                "rejected": 0, "needs_human": 0}
        for node in self._nodes.values():
            if node.node_type != "intent":
                continue
            base["total"] += 1
            if node.status in base:
                base[node.status] += 1
        return base

    # -- 校验 -------------------------------------------------------------
    def _check_parents(self, node_id: str, parent_ids: Iterable[str], *,
                       allow_existing: bool = False) -> None:
        parents = list(parent_ids)
        if node_id in parents:
            raise CycleDetected(node_id, node_id)
        for parent in parents:
            if parent not in self._nodes:
                raise NodeNotFound(parent)
            # 边 parent -> node。若 node 已是 parent 的祖先，则新增这条边闭合出环。
            if node_id in self.ancestors(parent) or node_id == parent:
                raise CycleDetected(node_id, parent)
            # 反向也要查：parent 若是 node 的后代，同样闭合
            if parent in self.descendants(node_id):
                raise CycleDetected(node_id, parent)


def build(*nodes: Node) -> Dag:
    dag = Dag(task_id="t")
    for node in nodes:
        dag.add(node)
    return dag


def intent_edges(intents: Mapping[str, Iterable[str]]) -> dict[str, set[str]]:
    """把 intent -> parents 映射成 fact/intent -> children 的反向索引（调试用）。"""
    out: dict[str, set[str]] = {}
    for child, parents in intents.items():
        for parent in parents:
            out.setdefault(parent, set()).add(child)
    return out
