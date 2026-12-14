"""证据快照与 finding 的绑定层：``traffic_evidence_snapshots`` + ``finding_traffic_bindings``。

对齐 ARTEX ``db/finding_traffic.go``：一条 finding 的证据不是一句「我看到了异常」，
而是「这几张真实报文快照，按这个顺序」。两件事必须分开落库，理由都是可审计性：

1. **快照去重**（``traffic_evidence_snapshots``）：同一段请求/响应可能被多条
   finding 引用（越权发现和一个信息泄露看到的是同一次交互）。按内容哈希
   （``req_hash`` + ``resp_hash`` + ``url``）定 id，重复即复用——不按随机 id 插，
   否则证据库里会有 N 份一模一样的报文，报告里也无法说「这两条 finding 共享同一证据」。
2. **绑定有顺序和角色**（``finding_traffic_bindings``）：``position`` 决定报告里的
   排列（基线在前、载荷在后是阅读习惯也是判据顺序），``role`` 说明这张快照在这次
   结论里扮演什么；同一张快照在同一个 finding 下只有一条绑定（``UNIQUE``），
   重复绑定是幂等的，不是覆盖。

**清理**（``sweep_unreferenced``）：快照是孤儿的最大来源——finding 删了、绑定跟着
级联没了，快照还留着。这里分两步：先给「零引用」的快照打 ``unreferenced_at``，
再删掉过了宽限期的。分两步而不是直接删，是为了给「刚刚解绑、马上又绑回去」留
一个窗口——一步删掉就等于「解绑即丢证据」。
"""

from __future__ import annotations

import hashlib
import time
from typing import Any, Iterable, Mapping

from app.db.conn import transaction

__all__ = [
    "BINDING_ROLES",
    "EvidenceError",
    "bind_traffic",
    "edit_binding",
    "list_traffic",
    "put_snapshot",
    "sweep_unreferenced",
    "unbind",
]

#: 绑定角色白名单。默认 ``supporting``（旁证）；``baseline`` / ``payload`` 是
#: 差异判据的两侧，``poc`` 是复测可直接重跑的载荷，``reference`` 留给人放的第三方材料。
BINDING_ROLES: tuple[str, ...] = ("supporting", "baseline", "payload", "poc", "reference")

#: ``put_snapshot`` 落库的字段（与 DDL 列名逐字一致）。
_SNAPSHOT_FIELDS: tuple[str, ...] = (
    "source_traffic_id", "captured_at", "url", "method", "status", "content_type",
    "req_head", "resp_head", "req_hash", "resp_hash", "req_len", "resp_len",
)


class EvidenceError(ValueError):
    """证据层的业务错误（带 ``code``，HTTP 层按码映射）。"""

    SNAPSHOT_IDENTITY_MISSING = "snapshot_identity_missing"
    SNAPSHOT_NOT_FOUND = "snapshot_not_found"
    FINDING_NOT_FOUND = "finding_not_found"
    INVALID_ROLE = "invalid_role"
    BINDING_NOT_FOUND = "binding_not_found"

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = str(code)
        self.message = str(message)

    def as_dict(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message}


def _now() -> float:
    return time.time()


def _text(value: Any, default: str = "") -> str:
    if value is None:
        return default
    return str(value)


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _require_role(role: str) -> str:
    value = str(role or "").strip() or "supporting"
    if value not in BINDING_ROLES:
        raise EvidenceError(
            EvidenceError.INVALID_ROLE, f"role={role!r} 非法；允许 {list(BINDING_ROLES)}"
        )
    return value


def _snapshot_id(req_hash: str, resp_hash: str, url: str) -> str:
    """内容 id：``sha1(req_hash|resp_hash|url)`` 前 16 位。

    三个分量都要：只用响应哈希会让「同一个 200 页面被不同请求打到」合并成一张
    快照（把越权的另一侧吞掉）；只用 url 会漏掉「同 url 不同载荷」。
    """
    seed = "|".join((req_hash, resp_hash, url))
    return hashlib.sha1(seed.encode("utf-8")).hexdigest()[:16]


# -------------------------------------------------------------------- 快照写读


def put_snapshot(conn: Any, snapshot: Mapping[str, Any]) -> str:
    """写一张证据快照，返回它的 id；同内容重复写入复用同一行。

    「复用」不只是省空间：报告里说「这两条 finding 是同一份证据」时，绑定到的
    必须是同一行 id。所以冲突时只做一件事——把可能存在的 ``unreferenced_at``
    清掉（它现在又有引用了），内容不覆盖（快照是历史事实，不许被后来的写入改）。
    """
    if not isinstance(snapshot, Mapping):
        raise EvidenceError(
            EvidenceError.SNAPSHOT_IDENTITY_MISSING,
            f"快照必须是映射，收到 {type(snapshot).__name__}",
        )
    req_hash = _text(snapshot.get("req_hash"))
    resp_hash = _text(snapshot.get("resp_hash"))
    url = _text(snapshot.get("url"))
    if not (req_hash or resp_hash):
        raise EvidenceError(
            EvidenceError.SNAPSHOT_IDENTITY_MISSING,
            "快照必须有 req_hash 或 resp_hash：没有内容哈希就无法去重，也无法证明证据未变",
        )
    snapshot_id = _snapshot_id(req_hash, resp_hash, url)
    values = {
        "source_traffic_id": _text(snapshot.get("source_traffic_id")),
        "captured_at": _float(snapshot.get("captured_at"), _now()),
        "url": url,
        "method": _text(snapshot.get("method")),
        "status": _int(snapshot.get("status")),
        "content_type": _text(snapshot.get("content_type")),
        "req_head": _text(snapshot.get("req_head")),
        "resp_head": _text(snapshot.get("resp_head")),
        "req_hash": req_hash,
        "resp_hash": resp_hash,
        "req_len": _int(snapshot.get("req_len")),
        "resp_len": _int(snapshot.get("resp_len")),
    }
    columns = ", ".join(("id", *_SNAPSHOT_FIELDS))
    placeholders = ", ".join("?" for _ in range(len(_SNAPSHOT_FIELDS) + 1))
    with transaction(conn) as cur:
        cur.execute(
            f"INSERT INTO traffic_evidence_snapshots({columns}) VALUES ({placeholders}) "
            "ON CONFLICT(id) DO UPDATE SET unreferenced_at = NULL",
            (snapshot_id, *(values[field] for field in _SNAPSHOT_FIELDS)),
        )
    return snapshot_id


# -------------------------------------------------------------------- 绑定


def _snapshot_rows(conn: Any, snapshot_ids: Iterable[str]) -> dict[str, Any]:
    ids = [str(item) for item in snapshot_ids]
    if not ids:
        return {}
    placeholders = ",".join("?" for _ in ids)
    rows = conn.execute(
        f"SELECT * FROM traffic_evidence_snapshots WHERE id IN ({placeholders})", ids
    ).fetchall()
    return {str(row["id"]): row for row in rows}


def bind_traffic(
    conn: Any,
    finding_id: int,
    snapshot_ids: Iterable[str],
    role: str = "supporting",
    note: str = "",
) -> list[dict[str, Any]]:
    """把若干快照绑到 finding 上，返回该 finding **当前的完整绑定列表**。

    三个语义点：

    - ``position`` 按传入顺序追加：新绑定接在已有最大 position 之后，所以
      「先 bind 基线、再 bind 载荷」拿到的顺序与调用顺序一致；
    - 重复绑定**幂等**：同一 ``(finding_id, snapshot_id)`` 已存在时不改 role、
      不改 position（``DO NOTHING``）。改角色是 :func:`edit_binding` 的事，
      让 bind 顺手覆盖会让「重新绑定一次」意外改掉别人调好的报告顺序；
    - 返回全量列表而不是本次新增项：调用方 bind 完就要渲染，多查一次纯浪费。

    快照不存在直接拒（``snapshot_not_found``）：静默跳过会在报告里留下一个
    指向空气的 ``position``。
    """
    target = int(finding_id)
    if conn.execute("SELECT 1 FROM findings WHERE id = ?", (target,)).fetchone() is None:
        raise EvidenceError(EvidenceError.FINDING_NOT_FOUND, f"finding {target} 不存在")
    wanted_role = _require_role(role)
    unique_ids: list[str] = []
    for item in snapshot_ids or ():
        value = str(item).strip()
        if value and value not in unique_ids:
            unique_ids.append(value)
    if unique_ids:
        known = _snapshot_rows(conn, unique_ids)
        missing = [item for item in unique_ids if item not in known]
        if missing:
            raise EvidenceError(
                EvidenceError.SNAPSHOT_NOT_FOUND, f"快照不存在：{missing}"
            )
        now = _now()
        with transaction(conn) as cur:
            base = cur.execute(
                "SELECT COALESCE(MAX(position), -1) AS p FROM finding_traffic_bindings "
                "WHERE finding_id = ?",
                (target,),
            ).fetchone()["p"]
            position = int(base) + 1
            for snapshot_id in unique_ids:
                cur.execute(
                    "INSERT INTO finding_traffic_bindings(finding_id, snapshot_id, role, note, "
                    "position, created_at) VALUES (?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(finding_id, snapshot_id) DO NOTHING",
                    (target, snapshot_id, wanted_role, str(note or ""), position, now),
                )
                taken = cur.execute(
                    "SELECT 1 FROM finding_traffic_bindings WHERE finding_id = ? "
                    "AND snapshot_id = ? AND position = ?",
                    (target, snapshot_id, position),
                ).fetchone()
                if taken is not None:
                    # 只有真的插进去了才推进 position；被 DO NOTHING 吃掉的那条
                    # 保留它原来的位置，「重新绑定」不应该把顺序打乱。
                    position += 1
            placeholders = ",".join("?" for _ in unique_ids)
            cur.execute(
                f"UPDATE traffic_evidence_snapshots SET unreferenced_at = NULL "
                f"WHERE id IN ({placeholders})",
                unique_ids,
            )
    return list_traffic(conn, target)


def list_traffic(conn: Any, finding_id: int) -> list[dict[str, Any]]:
    """该 finding 的证据绑定（``position`` 升序），每条带快照内容摘要。"""
    rows = conn.execute(
        "SELECT b.id AS binding_id, b.finding_id, b.snapshot_id, b.role, b.note, "
        "b.position, b.created_at, s.url, s.method, s.status AS http_status, "
        "s.content_type, s.req_hash, s.resp_hash, s.req_len, s.resp_len, "
        "s.captured_at, s.source_traffic_id "
        "FROM finding_traffic_bindings b "
        "JOIN traffic_evidence_snapshots s ON s.id = b.snapshot_id "
        "WHERE b.finding_id = ? ORDER BY b.position ASC, b.id ASC",
        (int(finding_id),),
    ).fetchall()
    return [
        {
            "binding_id": int(row["binding_id"]),
            "finding_id": int(row["finding_id"]),
            "snapshot_id": str(row["snapshot_id"]),
            "role": str(row["role"]),
            "note": str(row["note"]),
            "position": int(row["position"]),
            "created_at": float(row["created_at"] or 0.0),
            "url": str(row["url"] or ""),
            "method": str(row["method"] or ""),
            "http_status": int(row["http_status"] or 0),
            "content_type": str(row["content_type"] or ""),
            "req_hash": str(row["req_hash"] or ""),
            "resp_hash": str(row["resp_hash"] or ""),
            "req_len": int(row["req_len"] or 0),
            "resp_len": int(row["resp_len"] or 0),
            "captured_at": float(row["captured_at"] or 0.0),
            "source_traffic_id": str(row["source_traffic_id"] or ""),
        }
        for row in rows
    ]


def edit_binding(
    conn: Any,
    finding_id: int,
    binding_id: int,
    *,
    role: str | None = None,
    note: str | None = None,
) -> dict[str, Any] | None:
    """改一条绑定的角色/备注，返回改后的那条（找不到返回 ``None``）。

    只允许改 ``role`` / ``note``：``position`` 由 bind 的追加顺序决定，
    ``snapshot_id`` 是绑定身份。允许它们被随手改，等于让「证据顺序」失去意义。
    """
    target = int(finding_id)
    row = conn.execute(
        "SELECT b.id, b.snapshot_id FROM finding_traffic_bindings b "
        "WHERE b.id = ? AND b.finding_id = ?",
        (int(binding_id), target),
    ).fetchone()
    if row is None:
        raise EvidenceError(
            EvidenceError.BINDING_NOT_FOUND,
            f"finding {target} 下没有绑定 {binding_id}",
        )
    sets: list[str] = []
    params: list[Any] = []
    if role is not None:
        sets.append("role = ?")
        params.append(_require_role(role))
    if note is not None:
        sets.append("note = ?")
        params.append(str(note))
    if sets:
        with transaction(conn) as cur:
            cur.execute(
                f"UPDATE finding_traffic_bindings SET {', '.join(sets)} WHERE id = ?",
                [*params, int(binding_id)],
            )
    for item in list_traffic(conn, target):
        if item["binding_id"] == int(binding_id):
            return item
    return None


def unbind(conn: Any, finding_id: int, binding_id: int) -> int:
    """解绑一条，返回受影响行数（0 = 本来就没有）。

    只删绑定不删快照：快照可能还被别的 finding 引用，而且「解绑」不是
    「这份证据是假的」。真要回收走 :func:`sweep_unreferenced`。
    """
    with transaction(conn) as cur:
        cur.execute(
            "DELETE FROM finding_traffic_bindings WHERE id = ? AND finding_id = ?",
            (int(binding_id), int(finding_id)),
        )
        return int(cur.rowcount or 0)


def sweep_unreferenced(conn: Any, older_than_s: float = 0.0) -> int:
    """回收零引用快照，返回**删除**条数。

    两步（见模块头注释）：第一次路过给零引用快照打 ``unreferenced_at``；
    第二次路过删掉 ``unreferenced_at`` 早于 ``now - older_than_s`` 的那些。
    ``older_than_s=0`` 等于「打标即删」，用于手工清理；定时任务应该给一个
    正数宽限期（例如 3600），否则刚解绑又被重新绑定的那张会丢证据。
    """
    now = _now()
    with transaction(conn) as cur:
        cur.execute(
            "UPDATE traffic_evidence_snapshots SET unreferenced_at = ? "
            "WHERE unreferenced_at IS NULL AND id NOT IN "
            "(SELECT snapshot_id FROM finding_traffic_bindings)",
            (now,),
        )
        cutoff = now - float(older_than_s or 0.0)
        cur.execute(
            "DELETE FROM traffic_evidence_snapshots WHERE unreferenced_at IS NOT NULL "
            "AND unreferenced_at <= ? AND id NOT IN "
            "(SELECT snapshot_id FROM finding_traffic_bindings)",
            (cutoff,),
        )
        return int(cur.rowcount or 0)
