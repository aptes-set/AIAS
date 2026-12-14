"""「扫描结果」子块的业务编排：证据 → finding、深化条目、复测结论写回。

这一层的存在理由是**判据复用**，不是重写判据：

- 证据 → finding：完全交给 ``app/services/finding_rules.py::evidence_to_findings``
  （status / severity / confidence / cwe / rationale 全是那边算的），这里只做
  「落库 + 幂等」；
- 复测结论 → finding 状态：完全交给 ``app/retest/retest_service.py::write_back``
  （fixed 改状态、confirmed 计数、inconclusive/error 不动状态），这里只做
  「内存快照 → SQLite 行」的搬运。

为什么要这么拆：这两处判据已经各自有一整套测试钉着（``tests/test_finding_rules.py``
/ ``tests/test_retest.py``）。再抄一份到持久化层，唯一的结果是两份判据慢慢分叉，
而分叉的那天没人能说清「哪份是对的」。

落库口径（一次写清，免得调用方猜）：

- ``DBFinding.vulnclass`` ← 规则层的 ``cwe``（没有就 ``unclassified``）；
- ``DBFinding.summary`` ← 规则层的 ``title``；
- ``DBFinding.evidence`` ← 规则层 finding 的完整 ``as_dict()`` JSON。**原始证据链**
  （refs / rationale / negative）必须整份留下来：被反驳的结论也要能审计，
  只写一句"没漏洞"的报告是不可复核的；
- ``DBFinding.status`` ← ``confirmed`` 落 ``confirmed``，``candidate`` / ``refuted``
  落 ``open``。``refuted`` **不**自动判成 ``false_positive``：那是人的分诊结论，
  规则层只能说"判据没成立"，替人下误报结论迟早会埋掉真问题。
"""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any, Iterable, Mapping

from app.db.conn import open_db
from app.findings import asset_tree as asset_tree_mod
from app.findings import evidence as evidence_mod
from app.findings import retest_store
from app.findings import store
from app.findings.models import (
    ActiveRetest,
    DBFinding,
    FindingAssetTree,
    FindingFilter,
    FindingGroup,
    FindingStats,
    Retest,
)
from app.findings.store import FindingStoreError
from app.retest.retest_service import (
    MemoryFindingStore,
    Retest as ServiceRetest,
    RetestService,
    RetestState,
    RetestVerdict,
    coerce_verdict,
)
from app.services.finding_rules import Finding, evidence_to_findings

__all__ = [
    "FindingsService",
    "deepen",
    "findings_from_evidence",
    "open_service",
    "write_back_verdict",
]

#: 规则状态 → 工作流状态（见模块头注释最后一条）。
_RULE_STATUS_TO_DB: dict[str, str] = {
    "confirmed": "confirmed",
    "candidate": "open",
    "refuted": "open",
}


def _now() -> float:
    return time.time()


# --------------------------------------------------------------- node_id 分配


def _node_id_of(finding_id: str) -> int:
    """规则层 finding id → 稳定的 ``node_id``。

    ``evidence_to_findings`` 给的 id 是 ``fnd_`` + sha256(task|baseline|payload)，
    跨进程稳定，所以拿它派生 node_id 才能让 ``(task_id, node_id)`` 的幂等 upsert
    真的幂等。取 31 位（去掉符号位，sqlite 的 INTEGER 再大也没问题，但 31 位能塞进
    前端的所有整型字段里）。
    """
    digest = hashlib.sha256(str(finding_id or "").encode("utf-8")).hexdigest()
    return int(digest[:8], 16) & 0x7FFFFFFF


def _collides(conn: Any, task_id: str, node_id: int, finding: Finding) -> bool:
    """同节点已落了一条**不同**的 finding？

    哈希派生 node_id 的概率性冲突虽然极小，但一旦发生，upsert 会把别人的
    finding 覆盖掉——那是静默的数据丢失。冲突时宁可放弃幂等键（``node_id=None``），
    多出一条记录也比丢一条好。
    """
    row = conn.execute(
        "SELECT vulnclass, name FROM findings WHERE task_id = ? AND node_id = ?",
        (str(task_id), int(node_id)),
    ).fetchone()
    if row is None:
        return False
    return str(row["vulnclass"] or "") != str(finding.cwe or "unclassified") or str(
        row["name"] or ""
    ) != str(finding.title or "")


# ------------------------------------------------------------------ 证据落库


def findings_from_evidence(
    groups: Iterable[Any],
    *,
    task_id: str,
    conn: Any,
    worker: str = "",
) -> list[int]:
    """证据组 → 落库的 findings，返回 id 列表（顺序 = 规则层去重后的顺序）。

    幂等键是 ``(task_id, node_id)``：同一批证据跑两遍不会让 findings 翻倍，
    第二次只更新内容并在证据变化时推进 ``evidence_version``（报告过期判定依赖它）。
    规则层的去重（``baseline_ref+payload_ref``）在 ``evidence_to_findings`` 里完成，
    这里不再去第二次——两处去重标准不同步就是灾难。
    """
    task = str(task_id or "").strip()
    produced = evidence_to_findings(groups, task_id=task)
    ids: list[int] = []
    for finding in produced:
        node_id = _node_id_of(finding.id)
        if _collides(conn, task, node_id, finding):
            node_id = None  # 见 _collides 的 docstring：宁可多一条，不可覆盖
        payload = json.dumps(finding.as_dict(), ensure_ascii=False, sort_keys=True)
        finding_id = store.add_finding(
            conn,
            task,
            node_id=node_id,
            vulnclass=str(finding.cwe or "unclassified"),
            name=str(finding.title or ""),
            severity=str(finding.severity or "info"),
            summary=str(finding.title or ""),
            evidence=payload,
            worker=str(worker or ""),
        )
        target_status = _RULE_STATUS_TO_DB.get(str(finding.status), "open")
        if target_status != "open":
            store.set_finding_status(conn, finding_id, target_status)
        ids.append(finding_id)
    return ids


# -------------------------------------------------------------------- 深化


def deepen(conn: Any, finding_id: int, description: str = "") -> int:
    """为一条 finding 建「深化」跟进条目，返回**新建或已有**的 id。

    语义（对齐 ARTEX ``deepenFinding`` 的意图）：深化不是复制，而是「这个问题
    值得再挖一层」的可审计动作。落成一条独立 finding，好处是它能自己带证据、
    自己的状态、自己的复测历史，同时通过 ``evidence`` 末尾的
    ``[deepen_of:<父 id>]`` 标记与父条目连起来（``GET /{id}/lineage`` 就靠这个标记
    反查子条目）。

    三个写死的规则：

    - ``node_id`` 递增（取该 task 现有最大值 +1，且不小于父节点 +1），保证新条目
      在节点维度上排在父条目之后；
    - **幂等**：同一父条目已有深化条目时直接返回它的 id——「点两次深化」不该
      造出两条一模一样的跟进项；
    - 严重度继承父条目（深化不改变风险等级，只是把面铺开），状态落 ``open``
      （深化本身是一次待办）。
    """
    parent = store.get_finding(conn, int(finding_id))
    if parent is None:
        raise FindingStoreError(
            FindingStoreError.NOT_FOUND, f"finding {finding_id} 不存在，无法深化"
        )
    marker = f"[deepen_of:{parent.id}]"
    existing = conn.execute(
        "SELECT id FROM findings WHERE task_id = ? AND evidence LIKE ? ESCAPE '\\' "
        "ORDER BY id ASC LIMIT 1",
        (parent.task_id, f"%{store._like_escape(marker)}%"),
    ).fetchone()
    if existing is not None:
        return int(existing["id"])

    max_node = conn.execute(
        "SELECT COALESCE(MAX(node_id), 0) AS n FROM findings WHERE task_id = ?",
        (parent.task_id,),
    ).fetchone()["n"]
    base = int(parent.node_id) + 1 if parent.node_id is not None else int(max_node or 0) + 1
    node_id = max(int(max_node or 0) + 1, base)
    note = str(description or "").strip()
    lines = [f"深化自 finding #{parent.id}"] + ([f"深化说明：{note}"] if note else [])
    evidence = "\n".join([*lines, marker, parent.evidence]).strip()
    summary = f"{parent.summary}\n[深化] {note}" if note else parent.summary
    return store.add_finding(
        conn,
        parent.task_id,
        node_id=node_id,
        vulnclass=parent.vulnclass,
        name=(f"{parent.name}（深化）" if parent.name else f"finding #{parent.id} 深化"),
        severity=parent.severity,
        summary=summary,
        evidence=evidence,
        worker=parent.worker,
        asset_ids=parent.asset_ids,
    )


# ---------------------------------------------------------------- 复测写回


def write_back_verdict(conn: Any, retest: Retest | Mapping[str, Any]) -> dict[str, Any] | None:
    """把一条复测的结论写回 finding，返回写回前后的对照；无结论/无 finding 返回 ``None``。

    判据**完全**走 ``RetestService.write_back``：把 finding 做成一条内存快照喂给
    它，拿回它算好的新状态，再落到 SQLite 行上。这样「fixed 改状态、confirmed 只
    计数、inconclusive/error 一律不动状态」这条规则永远只有一份实现——复测最贵的
    错误就是把「判不了」写成「修好了」，那条规则不许有第二个副本。

    返回 ``None`` 的两种情况都是**正常**的：finding 已被删（结论无处可写），
    或复测还没有 verdict（进程在 record_result 之前就挂了）。
    """
    record = retest if isinstance(retest, Retest) else Retest.from_row(retest)
    raw_verdict = str(record.verdict or "").strip()
    if not raw_verdict:
        return None
    finding = store.get_finding(conn, int(record.finding_id))
    if finding is None:
        return None
    judge = coerce_verdict(raw_verdict)

    snapshot: dict[str, Any] = {
        "id": str(finding.id),
        "task_id": finding.task_id,
        "status": finding.status,
        "vuln_type": finding.vulnclass,
        "title": finding.name,
        "evidence_ref": str(record.evidence or ""),
        "url": "",
    }
    memory = MemoryFindingStore()
    memory.put(snapshot, fingerprint=f"fp_finding_{finding.id}")
    service = RetestService(findings=memory)
    service_retest = ServiceRetest(
        retest_id=f"rts_{record.id}",
        finding_id=str(finding.id),
        task_id=finding.task_id,
        attempt=int(record.id),
        state=(RetestState.ERROR.value if judge is RetestVerdict.ERROR
               else RetestState.DONE.value),
        verdict=judge.value,
        finished_at=record.finished_at if record.finished_at is not None else _now(),
        evidence_ref=str(record.evidence or ""),
        error=str(record.error or ""),
    )
    updated = service.write_back(service_retest)
    after = str(updated.get("status") or finding.status)
    changed = after != finding.status
    if changed:
        store.set_finding_status(conn, finding.id, after)
    return {
        "finding_id": finding.id,
        "retest_id": record.id,
        "verdict": judge.value,
        "before_status": finding.status,
        "after_status": after,
        "changed": changed,
        "confirmed_count": int(updated.get("confirmed_count") or 0),
        "partial_count": int(updated.get("partial_count") or 0),
        "last_retest_verdict": str(updated.get("last_retest_verdict") or ""),
    }


# ------------------------------------------------------------------ 服务门面


class FindingsService:
    """把 store / retest_store / evidence / asset_tree 收成一个对象，供 HTTP 层注入。

    为什么要有门面：路由的每个端点都要「一个连接 + 一组模块函数」，如果每个端点
    自己 ``open_db()``，一次请求链上会开出十几个连接（``:memory:`` 下更是十几个
    互不相通的库）。门面持有一个连接，``close()`` 只管这一个。

    连接是 ``app.db.open_db``（``AIAS_DB_PATH`` 可覆盖，默认 ``:memory:``），
    与 ``app/db/conn.py`` 的唯一入口保持一致——不在这里另写 ``sqlite3.connect``。
    """

    def __init__(self, conn: Any, *, path: str | None = None,
                 retest_timeout_s: float | None = None) -> None:
        self._conn = conn
        self._path = path
        self._retest_timeout_s = (
            retest_store.RETEST_TIMEOUT_S if retest_timeout_s is None else float(retest_timeout_s)
        )

    @property
    def conn(self) -> Any:
        return self._conn

    @classmethod
    def open(cls, path: str | None = None, **kwargs: Any) -> "FindingsService":
        """按路径开一个服务（``None`` = 走 ``AIAS_DB_PATH`` / 内存库）。"""
        return cls(open_db(path), path=path, **kwargs)

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:  # noqa: BLE001 - 关连接失败不该盖住真正的异常
            pass

    # ------------------------------------------------------------------ finding

    def add(self, task_id: str, **kwargs: Any) -> int:
        return store.add_finding(self._conn, task_id, **kwargs)

    def get(self, finding_id: int) -> DBFinding | None:
        return store.get_finding(self._conn, int(finding_id))

    def list_page(self, f: FindingFilter) -> tuple[list[DBFinding], int]:
        return store.list_findings_page(self._conn, f)

    def groups(self, f: FindingFilter, *, group_by: str = "task") -> tuple[list[FindingGroup], int, int]:
        return store.list_finding_groups(self._conn, f, group_by=group_by)

    def stats(self) -> FindingStats:
        return store.finding_stats(self._conn)

    def export(self, f: FindingFilter, ids: list[int] | None = None) -> list[DBFinding]:
        return store.list_findings_for_export(self._conn, f, ids)

    def deepen(self, finding_id: int, description: str = "") -> int:
        return deepen(self._conn, finding_id, description)

    def lineage(self, finding_id: int) -> dict[str, Any] | None:
        """血缘：自己 + 父链（按 ``[deepen_of:]`` 逐级上溯）+ 子条目。

        为什么按标记上溯而不是加 parent_id 列：DDL 已定稿（九张表、列名照抄），
        加列就破坏了「DDL 是唯一来源」。标记法的代价是每层一次 LIKE 查询，
        深度实际不超过几层，可以接受。
        """
        target = store.get_finding(self._conn, int(finding_id))
        if target is None:
            return None
        ancestors: list[dict[str, Any]] = []
        seen = {int(target.id)}
        cursor = target
        while True:
            parent_id = _parent_of(cursor)
            if parent_id is None or parent_id in seen:
                break
            parent = store.get_finding(self._conn, parent_id)
            if parent is None:
                break
            ancestors.append(parent.to_dict())
            seen.add(parent_id)
            cursor = parent
        children = [item.to_dict() for item in store.deepen_children(self._conn, target.id)]
        return {
            "finding": target.to_dict(),
            "ancestors": list(reversed(ancestors)),
            "children": children,
            "depth": len(ancestors),
        }

    def patch(self, finding_id: int, changes: Mapping[str, Any]) -> dict[str, Any] | None:
        """白名单字段更新（status / severity / name / vulnclass）。

        白名单在调用方（路由）也做了一次：这里再确认一遍是因为「以后有人从
        worker 里直接调 service」的可能性永远存在，而改动 finding 的状态是
        业务上最需要审计的动作之一。
        """
        allowed = ("status", "severity", "name", "vulnclass")
        unknown = [key for key in changes if key not in allowed]
        if unknown:
            raise FindingStoreError(
                FindingStoreError.INVALID_NAME, f"不支持的字段：{unknown}；允许 {list(allowed)}"
            )
        target = store.get_finding(self._conn, int(finding_id))
        if target is None:
            return None
        applied: dict[str, Any] = {}
        for key, value in changes.items():
            if value is None:
                continue
            if key == "status":
                store.set_finding_status(self._conn, target.id, str(value))
            elif key == "severity":
                store.set_finding_severity(self._conn, target.id, str(value))
            elif key == "name":
                store.set_finding_name(self._conn, target.id, str(value))
            else:
                store.set_finding_vulnclass(self._conn, target.id, str(value))
            applied[key] = str(value)
        fresh = store.get_finding(self._conn, target.id)
        return {"applied": applied, "finding": fresh.to_dict() if fresh else None}

    def delete(self, finding_id: int) -> int:
        return store.delete_finding(self._conn, int(finding_id))

    def delete_by_task(self, task_id: str) -> int:
        return store.delete_findings_by_task(self._conn, task_id)

    def meta_by_node_id(self, task_id: str) -> dict[int, Any]:
        return store.finding_meta_by_node_id(self._conn, task_id)

    # ------------------------------------------------------------------- 复测

    def list_retests(self, finding_id: int) -> list[Retest]:
        return retest_store.list_retests(self._conn, int(finding_id))

    def create_retest(self, finding_id: int, notes: str = "") -> tuple[Retest, bool]:
        return retest_store.create_retest(self._conn, int(finding_id), notes)

    def active_retests(self) -> list[ActiveRetest]:
        return retest_store.list_active_retests(self._conn)

    def start_retest(self, retest_id: int) -> bool:
        return retest_store.start_retest(self._conn, int(retest_id))

    def finish_retest(self, retest_id: int, status: str, reason: str = "") -> None:
        retest_store.finish_retest(self._conn, int(retest_id), status, reason)

    def record_result(self, conversation_id: str, verdict: Any, summary: str = "",
                      evidence: str = "") -> int:
        return retest_store.record_result(
            self._conn, conversation_id, verdict, summary=summary, evidence=evidence
        )

    def write_back_verdict(self, retest: Retest | Mapping[str, Any]) -> dict[str, Any] | None:
        return write_back_verdict(self._conn, retest)

    def recover_retests(self) -> int:
        return retest_store.recover_retests(self._conn, timeout_s=self._retest_timeout_s)

    # ------------------------------------------------------------------- 证据

    def put_snapshot(self, snapshot: Mapping[str, Any]) -> str:
        return evidence_mod.put_snapshot(self._conn, snapshot)

    def put_exchange_snapshot(self, exchange: Any) -> str:
        """A5-01：把一条 HttpExchange 转成证据快照（内容哈希去重，source_traffic_id 留 id）。"""
        from app.traffic.traffic_record import body_bytes

        def _head(headers: Any) -> str:
            rows = [f"{k}: {v}" for k, v in dict(headers or {}).items()]
            return "\n".join(rows[:60])[:8000]

        req_body = body_bytes(getattr(exchange, "req_body", b""))
        resp_body = body_bytes(getattr(exchange, "resp_body", b""))
        snapshot = {
            "source_traffic_id": str(getattr(exchange, "id", "") or ""),
            "captured_at": float(getattr(exchange, "ts", 0.0) or 0.0),
            "url": str(getattr(exchange, "url", "") or ""),
            "method": str(getattr(exchange, "method", "") or "").upper(),
            "status": int(getattr(exchange, "resp_status", 0) or 0),
            "content_type": (str(getattr(exchange, "content_type", "") or "")
                             or str((getattr(exchange, "resp_headers", {}) or {}).get(
                                 "content-type", "")).split(";")[0]),
            "req_head": _head(getattr(exchange, "headers", {})),
            "resp_head": _head(getattr(exchange, "resp_headers", {})),
            "req_hash": hashlib.sha256(req_body).hexdigest(),
            "resp_hash": hashlib.sha256(resp_body).hexdigest(),
            "req_len": len(req_body),
            "resp_len": len(resp_body),
        }
        return evidence_mod.put_snapshot(self._conn, snapshot)

    def bind_exchange(self, finding_id: int, exchange: Any, *,
                      role: str = "supporting", note: str = "") -> dict[str, Any]:
        """A5-01：exchange → snapshot → finding 绑定（幂等返回完整绑定）。"""
        snapshot_id = self.put_exchange_snapshot(exchange)
        before = {str(item.get("snapshot_id"))
                  for item in self.list_traffic(finding_id)}
        bindings = self.bind_traffic(finding_id, [snapshot_id], role=role, note=note)
        return {"snapshot_id": snapshot_id,
                "bindings": bindings,
                "created": snapshot_id not in before}

    def bind_traffic(self, finding_id: int, snapshot_ids: Iterable[str],
                     role: str = "supporting", note: str = "") -> list[dict[str, Any]]:
        return evidence_mod.bind_traffic(
            self._conn, int(finding_id), snapshot_ids, role=role, note=note
        )

    def list_traffic(self, finding_id: int) -> list[dict[str, Any]]:
        return evidence_mod.list_traffic(self._conn, int(finding_id))

    def edit_binding(self, finding_id: int, binding_id: int, *, role: str | None = None,
                     note: str | None = None) -> dict[str, Any] | None:
        return evidence_mod.edit_binding(
            self._conn, int(finding_id), int(binding_id), role=role, note=note
        )

    def unbind(self, finding_id: int, binding_id: int) -> int:
        return evidence_mod.unbind(self._conn, int(finding_id), int(binding_id))

    def sweep_unreferenced(self, older_than_s: float = 0.0) -> int:
        return evidence_mod.sweep_unreferenced(self._conn, older_than_s)

    # ------------------------------------------------------------------- 资产

    def asset_tree(self, f: FindingFilter, max_nodes: int = asset_tree_mod.DEFAULT_MAX_NODES
                   ) -> FindingAssetTree:
        tree = asset_tree_mod.build_finding_asset_tree(self._conn, f, max_nodes=max_nodes)
        return asset_tree_mod.attach_company_nodes(self._conn, tree)


def _parent_of(finding: DBFinding) -> int | None:
    """从 evidence 里读父 id（``[deepen_of:<id>]``）；没有标记返回 ``None``。"""
    text = str(finding.evidence or "")
    marker = "[deepen_of:"
    index = text.find(marker)
    if index < 0:
        return None
    tail = text[index + len(marker):]
    digits = ""
    for char in tail:
        if char.isdigit():
            digits += char
            continue
        break
    if not digits:
        return None
    try:
        return int(digits)
    except ValueError:  # pragma: no cover - 全是数字才走到这里
        return None


def open_service(path: str | None = None, **kwargs: Any) -> FindingsService:
    """模块级便捷入口（``open_service()`` = 内存库服务）。"""
    return FindingsService.open(path, **kwargs)
