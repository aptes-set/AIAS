"""S5-02 攻击矩阵：**账本，不是执行器**。

矩阵只回答三件事：哪些 cell 值得看（资产驱动）、先看哪个（前沿顺序）、还剩多少预算。
它自己不发包、不登录、不写 finding——真正干活的是 worker / executor。

四条硬语义（``docs/PROMPT-FINAL-2026-12-14.md`` §5 批 2）：

1. **资产驱动**：cell 只能从已有资产长出来。缺 host / port / param / identity 等前置条件
   的资产不生成 cell（``cell_eligible`` 返回 False 并给出理由）——没有资产就没有 cell。
2. **预算 ≤ intent 预算的 20%**（``matrix_budget`` / ``fallback_budget``）：矩阵是补充手段，
   不许吃穿 intent 配额；预算耗尽后 ``next_cell()`` 返回 None，但**不把没跑过的 cell 记成
   done**——那等于把"没证据"伪装成"已排除"。
3. **4 态且没有"死"态**：queued / done / blocked / abandoned。跑不动叫 blocked（可 requeue
   回前沿），判据不成立叫 abandoned（reason 必填，事后要能回答"凭什么放弃"）。
4. **终止条件 = 前沿为空**（``frontier_empty``）：预算用完只是暂停
   （``stop_reason == "budget_exhausted"``），前沿空才是终结。

只用标准库，且**不 import asset_graph**：``Asset`` 走鸭子类型（对象属性或 Mapping），避免
循环导入；桥接写在 asset_graph 末尾的「矩阵账本桥接」（``MatrixBridge``）。
"""
from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Iterable, Mapping, Sequence
from urllib.parse import urlsplit

__all__ = [
    "FALLBACK_MATRIX_BUDGET", "KINDS_ORDER", "KIND_COSTS", "KIND_LABELS",
    "KIND_PAYLOAD_REF", "KIND_REQUIREMENTS", "MATRIX_BUDGET_FRACTION",
    "BudgetExhausted", "CellState", "IllegalCellTransition", "MatrixCell",
    "MatrixError", "MatrixLedger", "TestKind", "cell_eligible", "cell_key",
    "coerce_kind", "fallback_budget", "generate_cells", "matrix_budget",
]

#: 矩阵预算占 intent 预算的比例上限（20% 是天花板，不是目标）
MATRIX_BUDGET_FRACTION: float = 0.2
#: intent 预算拿不到时的兜底小预算（≈12 个注入 cell）
FALLBACK_MATRIX_BUDGET: float = 12.0


# --------------------------------------------------------------------- 异常
class MatrixError(Exception):
    """矩阵账本基类异常：非法入参、未知 kind、未登记的 cell。"""


class IllegalCellTransition(MatrixError):
    """状态迁移不被允许（没领过尝试就 done、给 abandoned 不给理由等）。"""


class BudgetExhausted(MatrixError):
    """预算不够再领一个 cell；``next_cell()`` 内部用它记账，不抛给调用方。"""


# --------------------------------------------------------------------- 枚举
class CellState(str, Enum):
    """cell 的 4 个状态。**没有第 5 个**：跑不动是 blocked（可再来），
    判据不成立是 abandoned（有理由）。"""

    QUEUED = "queued"
    DONE = "done"
    BLOCKED = "blocked"
    ABANDONED = "abandoned"

    def __str__(self) -> str:  # pragma: no cover - 日志/断言友好
        return self.value

    @property
    def is_terminal(self) -> bool:
        return self in (CellState.DONE, CellState.BLOCKED, CellState.ABANDONED)


class TestKind(str, Enum):
    """cell 的测试族，与 ``ALLOWED_FAMILIES`` 对得上，不新造族名。"""

    INJECTION = "injection"   # 注入（sqli / xss / ssrf / cmd …）
    AUTH = "auth"             # 认证（弱口令 / 令牌 / 会话）
    AUTHZ = "authz"           # 授权（水平 / 垂直越权）
    STATE = "state"           # 状态（业务流跳步 / 重放 / 竞态）
    INFRA = "infra"           # 基础设施（端口 / 配置 / 暴露面）
    OOB = "oob"               # 带外（DNS / HTTP 回连验证）

    def __str__(self) -> str:  # pragma: no cover
        return self.value


KINDS_ORDER: tuple[str, ...] = tuple(k.value for k in TestKind)

KIND_LABELS: dict[str, str] = {
    TestKind.INJECTION.value: "注入", TestKind.AUTH.value: "认证",
    TestKind.AUTHZ.value: "授权", TestKind.STATE.value: "状态",
    TestKind.INFRA.value: "基础设施", TestKind.OOB.value: "带外",
}

#: 每个族必需的前置条件（资产里真有的东西，不是猜的）。缺一个就不生成 cell。
KIND_REQUIREMENTS: dict[str, tuple[str, ...]] = {
    TestKind.INJECTION.value: ("host", "param"),
    TestKind.AUTH.value: ("host", "auth_surface"),
    TestKind.AUTHZ.value: ("host", "identity", "param"),
    TestKind.STATE.value: ("host", "state_hint"),
    TestKind.INFRA.value: ("host", "port"),
    TestKind.OOB.value: ("host",),
}

#: 预算成本权重：越权/状态要两步以上，带外要等回连，都比单发注入贵。
KIND_COSTS: dict[str, float] = {
    TestKind.INJECTION.value: 1.0, TestKind.AUTH.value: 1.0, TestKind.AUTHZ.value: 2.0,
    TestKind.STATE.value: 2.0, TestKind.INFRA.value: 1.0, TestKind.OOB.value: 1.5,
}

#: payload 只记引用，不内联样本（挑 payload 字节是 payload_index 的事）
KIND_PAYLOAD_REF: dict[str, str] = {
    TestKind.INJECTION.value: "payload_index:injection",
    TestKind.AUTH.value: "payload_index:auth",
    TestKind.AUTHZ.value: "payload_index:authz",
    TestKind.STATE.value: "payload_index:state",
    TestKind.INFRA.value: "payload_index:infra",
    TestKind.OOB.value: "oob:callback",
}

REQUIREMENT_LABELS: dict[str, str] = {
    "host": "可达主机（domain/ip/url 至少一个）",
    "port": "端口或 open_ports（或 URL 带 scheme 的缺省端口）",
    "param": "可替换参数（params/query/injection_points）",
    "identity": "身份凭证或角色（auth/extra.roles）",
    "auth_surface": "认证入口（auth 条目或登录类路径）",
    "state_hint": "状态/流程线索（precondition_ref=state:* 或 extra.state_machine）",
}


# --------------------------------------------------------------------- 工具
def coerce_kind(kind: Any) -> str:
    """TestKind / 字符串 / 别名 → 族名字符串；不认识就报错，不猜。"""
    if isinstance(kind, TestKind):
        return kind.value
    raw = str(kind or "").strip().lower()
    alias = {
        "authn": "auth", "authentication": "auth", "authorization": "authz",
        "stateful": "state", "infrastructure": "infra", "out_of_band": "oob",
        "inject": "injection",
    }
    raw = alias.get(raw, raw)
    if raw not in KIND_REQUIREMENTS:
        raise MatrixError(f"未知 test_kind {kind!r}，合法值：{list(KINDS_ORDER)}")
    return raw


def _attr(asset: Any, name: str, default: Any = None) -> Any:
    """鸭子类型取值：既能读对象属性，也能读 Mapping（资产还没进图时）。"""
    if isinstance(asset, Mapping):
        return asset.get(name, default)
    return getattr(asset, name, default)


def _asset_ref(asset: Any) -> str:
    """资产引用串：优先用资产自己的 ``ref()``，没有就按 type/id 拼稳定串。"""
    if asset is None:
        return ""
    ref_fn = getattr(asset, "ref", None)
    if callable(ref_fn):
        text = str(ref_fn() or "")
        if text:
            return text
    if isinstance(asset, Mapping):
        explicit = str(asset.get("ref") or asset.get("asset_ref") or "")
        if explicit:
            return explicit
    typ = _attr(asset, "type", "") or "asset"
    return f"{getattr(typ, 'value', typ)}:{_attr(asset, 'id', 0)}"


def cell_key(asset_ref: str, kind: Any) -> tuple[str, str]:
    """cell 去重键：同资产同族只出一个 cell（换 payload 不换 cell）。"""
    return (str(asset_ref or ""), coerce_kind(kind))


def _param_field(param: Any, name: str) -> str:
    if isinstance(param, Mapping):
        return str(param.get(name) or "")
    return str(getattr(param, name, "") or "")


# ----------------------------------------------------------- 前置条件判定
def _has_host(asset: Any) -> bool:
    if any(str(_attr(asset, n, "") or "").strip() for n in ("domain", "ip", "url")):
        return True
    host_fn = getattr(asset, "host", None)
    if callable(host_fn) and str(host_fn() or "").strip():
        return True
    # Mapping 形态（资产还没进图）允许直接给 host 字段；对象形态到此已无 host 可言
    return bool(str(asset.get("host") or "").strip()) if isinstance(asset, Mapping) else False


def _has_port(asset: Any) -> bool:
    if _attr(asset, "port") not in (None, "", 0) or _attr(asset, "open_ports"):
        return True
    url = str(_attr(asset, "url", "") or "").strip()
    if not url:
        return False
    try:
        parts = urlsplit(url)
    except ValueError:  # pragma: no cover - 畸形 URL 当"端口不明"
        return False
    try:
        if parts.port:
            return True
    except ValueError:
        return False
    # http/https 的缺省端口是确定值（80/443），算已知端口而不是猜
    return parts.scheme.lower() in ("http", "https")


def _has_param(asset: Any) -> bool:
    if any(_param_field(p, "name") for p in (_attr(asset, "params") or ())):
        return True
    if _attr(asset, "injection_points"):
        return True
    url = str(_attr(asset, "url", "") or "")
    return "?" in url and bool(url.split("?", 1)[1].strip())


def _has_identity(asset: Any) -> bool:
    if _attr(asset, "auth"):
        return True
    extra = _attr(asset, "extra", {}) or {}
    return bool(isinstance(extra, Mapping)
                and (extra.get("roles") or extra.get("identities") or extra.get("identity")))


_AUTH_PATH_MARKERS: tuple[str, ...] = (
    "login", "signin", "sign-in", "sign_in", "oauth", "openid", "sso", "token", "session",
)


def _has_auth_surface(asset: Any) -> bool:
    if _attr(asset, "auth"):
        return True
    extra = _attr(asset, "extra", {}) or {}
    if isinstance(extra, Mapping) and extra.get("auth_surface"):
        return True
    url = str(_attr(asset, "url", "") or "").lower()
    return any(marker in url for marker in _AUTH_PATH_MARKERS)


def _has_state_hint(asset: Any) -> bool:
    extra = _attr(asset, "extra", {}) or {}
    if isinstance(extra, Mapping) and (extra.get("state_machine") or extra.get("flow")
                                       or extra.get("steps")):
        return True
    return any(_param_field(p, "precondition_ref").startswith("state:")
               for p in (_attr(asset, "params") or ()))


#: 前置条件名 → 判定函数（每个都必须在资产上"看见"证据，不靠缺省）
_REQUIREMENT_CHECKS: dict[str, Callable[[Any], bool]] = {
    "host": _has_host, "port": _has_port, "param": _has_param,
    "identity": _has_identity, "auth_surface": _has_auth_surface,
    "state_hint": _has_state_hint,
}


def cell_eligible(asset: Any, kind: Any) -> tuple[bool, str]:
    """资产驱动判定：这条资产够不够养出这个族的 cell。

    返回 ``(True, 说明)`` 或 ``(False, 缺什么)``；不适格是常态、不抛异常，
    只有 kind 本身非法才抛 ``MatrixError``。
    """
    kind_id = coerce_kind(kind)
    if asset is None:
        return False, "无资产：矩阵不盲扫，没有资产就没有 cell"
    ref = _asset_ref(asset)
    missing = [req for req in KIND_REQUIREMENTS[kind_id]
               if not _REQUIREMENT_CHECKS[req](asset)]
    if missing:
        detail = "、".join(f"{req}({REQUIREMENT_LABELS[req]})" for req in missing)
        return False, f"{ref} 缺前置条件：{detail}；{KIND_LABELS[kind_id]} cell 不生成"
    return True, f"{ref} 前置齐备（{'/'.join(KIND_REQUIREMENTS[kind_id])}），" \
                 f"可生成{KIND_LABELS[kind_id]} cell"


# --------------------------------------------------------------------- cell
@dataclass
class MatrixCell:
    """矩阵里的一个格：一条资产 × 一个测试族的账本行。

    ``attempts`` 是真尝试计数（领 cell 时 +1），所以 ``queued → done`` 至少要有 1 次尝试，
    "没跑就 done"在账本层面写不进去；``budget_cost`` 是这次尝试记多少预算。
    """

    cell_id: int = 0
    asset_ref: str = ""
    test_kind: str = TestKind.INJECTION.value
    payload_ref: str = ""
    evidence_ids: list[int] = field(default_factory=list)
    state: CellState = CellState.QUEUED
    reason: str = ""
    attempts: int = 0
    budget_cost: float = 1.0
    created_ts: float = 0.0

    def __post_init__(self) -> None:
        self.test_kind = coerce_kind(self.test_kind)
        self.state = CellState(self.state)  # 字符串也认，非法值直接报错
        cost = KIND_COSTS[self.test_kind] if self.budget_cost is None else self.budget_cost
        self.budget_cost = float(cost)
        if self.budget_cost <= 0:
            raise MatrixError(f"budget_cost 必须为正：{self.budget_cost!r}")

    def key(self) -> tuple[str, str]:
        return (self.asset_ref, self.test_kind)

    def is_terminal(self) -> bool:
        return self.state.is_terminal

    def as_dict(self) -> dict[str, Any]:
        return {"cell_id": int(self.cell_id), "asset_ref": self.asset_ref,
                "test_kind": self.test_kind, "payload_ref": self.payload_ref,
                "evidence_ids": [int(v) for v in self.evidence_ids],
                "state": self.state.value, "reason": self.reason,
                "attempts": int(self.attempts),
                "budget_cost": round(self.budget_cost, 6),
                "created_ts": round(float(self.created_ts), 6)}

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "MatrixCell":
        kind = coerce_kind(raw.get("test_kind") or TestKind.INJECTION.value)
        cost = raw.get("budget_cost")
        return cls(cell_id=int(raw.get("cell_id") or 0),
                   asset_ref=str(raw.get("asset_ref") or ""), test_kind=kind,
                   payload_ref=str(raw.get("payload_ref") or ""),
                   evidence_ids=[int(v) for v in (raw.get("evidence_ids") or [])],
                   state=CellState(str(raw.get("state") or CellState.QUEUED.value)),
                   reason=str(raw.get("reason") or ""),
                   attempts=int(raw.get("attempts") or 0),
                   budget_cost=float(cost) if cost not in (None, "") else KIND_COSTS[kind],
                   created_ts=float(raw.get("created_ts") or 0.0))


# ------------------------------------------------------------------- 生成
def _iter_assets(assets: Any) -> list[Any]:
    """接受 ``AssetGraph``（iter_assets）/ 资产列表 / 单条资产 / None。"""
    if assets is None:
        return []
    iter_fn = getattr(assets, "iter_assets", None)
    if callable(iter_fn):
        return list(iter_fn())
    if isinstance(assets, Mapping):
        return [assets]
    if isinstance(assets, (str, bytes)):
        raise MatrixError("generate_cells 需要资产集合，不是字符串")
    try:
        return list(assets)
    except TypeError:
        return [assets]


def generate_cells(assets: Any, *, budget: float | None = None) -> list[MatrixCell]:
    """资产 → cell 集合，去重键 ``(asset_ref, test_kind)``：同资产同族只出一个。

    ``budget`` 不为 None 时按成本截断（账本默认给 20%）：贵的放不下就不再生成，便宜的仍可
    进——截断的是钱，不是判据。
    """
    cells: list[MatrixCell] = []
    seen: set[tuple[str, str]] = set()
    spent, next_id, now = 0.0, 1, time.time()
    for asset in _iter_assets(assets):
        ref = _asset_ref(asset)
        if not ref:
            continue
        for kind in KINDS_ORDER:
            if not cell_eligible(asset, kind)[0]:
                continue
            key = cell_key(ref, kind)
            if key in seen:
                continue
            cost = KIND_COSTS[kind]
            if budget is not None and spent + cost > float(budget) + 1e-9:
                continue
            seen.add(key)
            cells.append(MatrixCell(cell_id=next_id, asset_ref=ref, test_kind=kind,
                                    payload_ref=KIND_PAYLOAD_REF[kind], budget_cost=cost,
                                    created_ts=now))
            next_id += 1
            spent += cost
    return cells


# ------------------------------------------------------------------- 预算
def matrix_budget(intent_budget: Any) -> float:
    """矩阵预算 = intent 预算 × 20%（``<= 0.2`` 是上限比例）。

    预算缺失请显式用 ``fallback_budget()``：这里不偷偷补数，免得调用方以为
    "20% 政策生效了"其实用的是兜底。
    """
    if intent_budget in (None, ""):
        raise MatrixError("matrix_budget 需要 intent 预算；拿不到请用 fallback_budget()")
    try:
        base = float(intent_budget)
    except (TypeError, ValueError) as exc:
        raise MatrixError(f"intent 预算不是数字：{intent_budget!r}") from exc
    return base * MATRIX_BUDGET_FRACTION if base > 0 else 0.0


def fallback_budget(intent_budget: Any = None,
                    *, fallback: float = FALLBACK_MATRIX_BUDGET) -> float:
    """兜底预算：intent 预算合法就等价 ``matrix_budget``，缺失/非法给固定小额。"""
    try:
        return matrix_budget(intent_budget)
    except MatrixError:
        return float(fallback)


# ------------------------------------------------------------------- 账本
class MatrixLedger:
    """矩阵账本：前沿 + 状态迁移 + 预算记账 + 可序列化。

    ``threading.RLock`` 保证 ``next_cell()`` / ``claim()`` 是 CAS 语义：并发抢同一个 cell
    只有一次成功，不会两个 worker 跑同一格。
    """

    def __init__(self, *, budget: float | None = None, intent_budget: Any = None,
                 clock: Callable[[], float] | None = None) -> None:
        if budget is None:
            budget = (matrix_budget(intent_budget) if intent_budget is not None
                      else fallback_budget())
        self.budget_total: float = max(float(budget), 0.0)
        self.spent: float = 0.0
        self._cells: dict[int, MatrixCell] = {}
        self._keys: dict[tuple[str, str], int] = {}
        self._order: list[int] = []
        self._inflight: set[int] = set()
        self._seq: int = 0
        self._lock = threading.RLock()
        self._clock = clock or time.time

    # -------------------------------------------------------------- 登记
    def add_cells(self, cells: Iterable[Any]) -> list[MatrixCell]:
        """登记 cell（按 ``(asset_ref, kind)`` 去重），返回真正新进的那些。"""
        added: list[MatrixCell] = []
        with self._lock:
            for raw in cells:
                cell = raw if isinstance(raw, MatrixCell) else MatrixCell.from_dict(raw)
                if cell.key() in self._keys:
                    continue
                fresh = MatrixCell.from_dict(cell.as_dict())
                if fresh.cell_id <= 0 or fresh.cell_id in self._cells:
                    self._seq += 1
                    fresh.cell_id = self._seq
                else:
                    self._seq = max(self._seq, fresh.cell_id)
                self._cells[fresh.cell_id] = fresh
                self._keys[fresh.key()] = fresh.cell_id
                self._order.append(fresh.cell_id)
                added.append(fresh)
        return added

    @classmethod
    def from_assets(cls, assets: Any, *, intent_budget: Any = None,
                    budget: float | None = None) -> "MatrixLedger":
        """一步到位：预算（20% 或兜底）→ 生成 cell → 登记。"""
        total = budget if budget is not None else (
            matrix_budget(intent_budget) if intent_budget is not None else fallback_budget())
        ledger = cls(budget=total)
        ledger.add_cells(generate_cells(assets, budget=total))
        return ledger

    # ---------------------------------------------------------------- 读
    def __len__(self) -> int:
        return len(self._cells)

    def get(self, cell_id: int) -> MatrixCell | None:
        return self._cells.get(int(cell_id))

    def cells(self) -> list[MatrixCell]:
        return [self._cells[cid] for cid in sorted(self._cells)]

    def cell_ids_for(self, asset_ref: str) -> list[int]:
        return [c.cell_id for c in self.cells() if c.asset_ref == str(asset_ref)]

    def counts(self) -> dict[str, int]:
        out = {state.value: 0 for state in CellState}
        for cell in self.cells():
            out[cell.state.value] += 1
        return out

    @property
    def remaining(self) -> float:
        return max(self.budget_total - self.spent, 0.0)

    def resize(self, new_total: float, reason: str = "") -> "MatrixLedger":
        """显式调整任务级预算（任务预算追加后的唯一入口）。

        允许提高预算继续跑，也允许调低到不低于已花预算；低于 spent 会破坏账本
        守恒，直接拒绝。状态/attempts/inflight 全部保持不变，只改持久化的
        ``budget_total``。
        """
        with self._lock:
            try:
                value = float(new_total)
            except (TypeError, ValueError) as exc:
                raise MatrixError(f"budget_total 不是数字：{new_total!r}") from exc
            if value < 0:
                raise MatrixError(f"budget_total 不能为负：{value}")
            if value + 1e-9 < self.spent:
                raise MatrixError(
                    f"budget_total={value} 低于已花费 {self.spent}，拒绝缩小到破坏守恒")
            self.budget_total = value
            return self

    @property
    def frontier_empty(self) -> bool:
        """终止判定：没有 queued 就是前沿空（inflight 仍算 queued，等它落结论）。"""
        with self._lock:
            return not any(c.state is CellState.QUEUED for c in self._cells.values())

    @property
    def budget_exhausted(self) -> bool:
        """还有可跑的 queued，但一个都买不起 → 暂停（不是终结）。"""
        with self._lock:
            queued = [c for c in self._cells.values()
                      if c.state is CellState.QUEUED and c.cell_id not in self._inflight]
            return bool(queued) and not any(self._affordable(c) for c in queued)

    @property
    def stop_reason(self) -> str:
        """``frontier_empty`` / ``budget_exhausted`` / ``running``。"""
        if self.frontier_empty:
            return "frontier_empty"
        return "budget_exhausted" if self.budget_exhausted else "running"

    # ------------------------------------------------------------- 领 cell
    def _affordable(self, cell: MatrixCell) -> bool:
        return self.spent + cell.budget_cost <= self.budget_total + 1e-9

    def _charge(self, cell: MatrixCell) -> None:
        """领一次：尝试 +1、预算扣一次、进 inflight。"""
        cell.attempts += 1
        cell.created_ts = cell.created_ts or float(self._clock())
        self.spent += cell.budget_cost
        self._inflight.add(cell.cell_id)

    def _drop(self, cell_id: int) -> None:
        if cell_id in self._order:
            self._order.remove(cell_id)

    def next_cell(self) -> MatrixCell | None:
        """前沿出队一格并记账（attempts +1、预算扣一次），返回的 cell 仍是 ``queued``：
        账本不是执行器，结论由调用方 ``mark_*`` 落。预算不够时返回 None 并保持 queued，
        没跑过的东西不许变成 done。
        """
        with self._lock:
            for cell_id in list(self._order):
                cell = self._cells.get(cell_id)
                if cell is None or cell.state is not CellState.QUEUED:
                    self._drop(cell_id)
                    continue
                if cell_id in self._inflight or not self._affordable(cell):
                    continue
                self._charge(cell)
                self._drop(cell_id)
                return cell
            return None

    def claim(self, cell_id: int) -> bool:
        """显式 CAS：同一 cell 并发 claim 只会有一次 True。"""
        with self._lock:
            cell = self._cells.get(int(cell_id))
            if cell is None or cell.state is not CellState.QUEUED:
                return False
            if cell.cell_id in self._inflight or not self._affordable(cell):
                return False
            self._charge(cell)
            self._drop(cell.cell_id)
            return True

    # ------------------------------------------------------------- 落结论
    def _require(self, cell_id: int) -> MatrixCell:
        cell = self._cells.get(int(cell_id))
        if cell is None:
            raise MatrixError(f"未登记的 cell_id：{cell_id!r}")
        return cell

    def mark_done(self, cell_id: int, *, evidence_ids: Sequence[int] = ()) -> MatrixCell:
        """``queued → done``：必须真领过（``attempts ≥ 1``），没跑就说 done 直接抛。"""
        with self._lock:
            cell = self._require(cell_id)
            if cell.state is CellState.DONE:
                raise IllegalCellTransition(f"cell {cell.cell_id} 已经是 done，不能重复落结论")
            if cell.state is not CellState.QUEUED:
                raise IllegalCellTransition(
                    f"cell {cell.cell_id}: {cell.state.value} → done 不允许"
                    "（只允许 queued → done）")
            if cell.attempts < 1:
                raise IllegalCellTransition(
                    f"cell {cell.cell_id}: queued → done 需要 attempts≥1，"
                    "先 next_cell()/claim() 领过这次尝试")
            cell.state = CellState.DONE
            cell.reason = ""
            cell.evidence_ids = sorted({*cell.evidence_ids, *(int(v) for v in evidence_ids)})
            self._inflight.discard(cell.cell_id)
            return cell

    def mark_blocked(self, cell_id: int, reason: str = "") -> MatrixCell:
        """``queued → blocked``：跑不动（限流 / 超时 / 依赖缺失），可 ``requeue`` 回来。"""
        with self._lock:
            cell = self._require(cell_id)
            if cell.state is not CellState.QUEUED:
                raise IllegalCellTransition(
                    f"cell {cell.cell_id}: {cell.state.value} → blocked 不允许"
                    "（只允许 queued → blocked）")
            cell.state = CellState.BLOCKED
            cell.reason = str(reason or "blocked 未给出原因")
            self._inflight.discard(cell.cell_id)
            return cell

    def mark_abandoned(self, cell_id: int, reason: str) -> MatrixCell:
        """``queued → abandoned``：判据不成立，**reason 必填**（事后要能回答凭什么放弃）。"""
        with self._lock:
            cell = self._require(cell_id)
            text = str(reason or "").strip()
            if not text:
                raise IllegalCellTransition(
                    f"cell {cell.cell_id}: abandoned 必须给 reason（判据不成立要有书面依据）")
            if cell.state is not CellState.QUEUED:
                raise IllegalCellTransition(
                    f"cell {cell.cell_id}: {cell.state.value} → abandoned 不允许"
                    "（只允许 queued → abandoned）")
            cell.state = CellState.ABANDONED
            cell.reason = text
            self._inflight.discard(cell.cell_id)
            return cell

    def requeue(self, cell_id: int, reason: str = "") -> MatrixCell:
        """``blocked → queued``：阻塞解除后回前沿尾部，attempts 保留（历史不洗掉）。"""
        with self._lock:
            cell = self._require(cell_id)
            if cell.state is not CellState.BLOCKED:
                raise IllegalCellTransition(
                    f"cell {cell.cell_id}: {cell.state.value} → queued 不允许"
                    "（只允许 blocked → queued）")
            cell.state = CellState.QUEUED
            cell.reason = str(reason or "")
            if cell.cell_id not in self._order:
                self._order.append(cell.cell_id)
            return cell

    # ------------------------------------------------------------- 持久化
    def to_dict(self) -> dict[str, Any]:
        with self._lock:
            return {"version": 1, "budget_total": round(self.budget_total, 6),
                    "spent": round(self.spent, 6), "next_cell_id": self._seq,
                    "order": list(self._order), "inflight": sorted(self._inflight),
                    "cells": [cell.as_dict() for cell in self.cells()]}

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "MatrixLedger":
        ledger = cls(budget=float(payload.get("budget_total") or 0.0))
        ledger.spent = float(payload.get("spent") or 0.0)
        ledger._seq = int(payload.get("next_cell_id") or 0)
        for raw in payload.get("cells") or []:
            cell = MatrixCell.from_dict(raw)
            ledger._cells[cell.cell_id] = cell
            ledger._keys[cell.key()] = cell.cell_id
            ledger._seq = max(ledger._seq, cell.cell_id)
        ledger._order = [cid for cid in sorted(set(payload.get("order") or []))
                         if cid in ledger._cells
                         and ledger._cells[cid].state is CellState.QUEUED]
        ledger._inflight = {int(v) for v in (payload.get("inflight") or [])
                            if int(v) in ledger._cells}
        return ledger

    def to_json(self, **kwargs: Any) -> str:
        kwargs.setdefault("ensure_ascii", False)
        kwargs.setdefault("sort_keys", True)
        return json.dumps(self.to_dict(), **kwargs)

    @classmethod
    def from_json(cls, text: str) -> "MatrixLedger":
        return cls.from_dict(json.loads(text))

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        counts = self.counts()
        return (f"MatrixLedger(cells={len(self._cells)}, queued={counts['queued']}, "
                f"spent={self.spent:.2f}/{self.budget_total:.2f}, "
                f"stop={self.stop_reason})")
