"""树突核心：`intent.branches[]` 数据结构（CP-2 · 1.7）。

设计约束（与契约文档 §10.5 对齐）：
- branch 挂在 intent 节点的 `verificationPlan` JSON 列里（`verificationPlan.branches`），
  不新增数据库列，避免动 32 表 / 12 CHECK 的封板基线；
- `local_verdict` 只有 success / fail / uncertain 三种，**没有"大概成功"**；
- 每个分支必须能追溯到一次真实执行（`evidence_ref` 或 `execution_id`），
  没有证据的成功在整合阶段会被降级为 needs_human（fail-closed）。

树突映射：
  分支独立非线性整合 → 多条 branch 各自判定，最后由 BranchIntegrator 汇总；
  顶端树突 vs 胞体   → rule_context（确定性规则）与 signal_context（LLM 信号）分离传入整合器。
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field, asdict
from typing import Any, Iterable, Optional

BRANCH_TYPES = (
    "injection",        # SQLi / SSTI / 命令注入
    "authz",            # IDOR / 越权 / 权限提升
    "concurrency",      # 竞态 / TOCTOU
    "business_logic",   # 业务规则绕过
    "protocol",         # 协议层（SMB/LDAP/Redis/SNMP...）
    "credential",       # 弱口令 / 凭据
    "other",
)

LOCAL_VERDICTS = ("success", "fail", "uncertain")

VERDICT_SCORE = {"success": 1.0, "uncertain": 0.4, "fail": 0.0}


@dataclass
class Branch:
    """一个验证分支（树突的一个分支末端）。"""

    branch_id: str
    branch_type: str
    hypothesis: str = ""
    mechanism_pattern_id: Optional[str] = None
    local_verdict: str = "uncertain"
    evidence_ref: Optional[str] = None
    confidence: float = 0.0
    tool: Optional[str] = None
    args: dict = field(default_factory=dict)
    # CP-4：多请求分支（IDOR 双会话对照、OAuth 跳转链）用 steps 描述完整步骤，
    # args 保留第一步（便于前端展示与 evidence 定位）；judge 给出机械判定规格。
    steps: list = field(default_factory=list)
    judge: dict = field(default_factory=dict)
    notes: str = ""
    executed_at: Optional[str] = None
    duration_ms: Optional[int] = None

    def __post_init__(self) -> None:
        if self.branch_type not in BRANCH_TYPES:
            self.branch_type = "other"
        if self.local_verdict not in LOCAL_VERDICTS:
            raise ValueError(
                f"local_verdict 必须是 {LOCAL_VERDICTS} 之一，收到 {self.local_verdict!r}"
            )
        self.confidence = max(0.0, min(1.0, float(self.confidence or 0.0)))

    # ---- 序列化 ----

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Branch":
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        d = {k: v for k, v in data.items() if k in known}
        # 容错：外部（LLM/旧数据）可能缺 branch_id / branch_type
        d.setdefault("branch_id", f"br-{uuid.uuid4().hex[:8]}")
        d.setdefault("branch_type", "other")
        return cls(**d)

    # ---- 状态迁移 ----

    def mark(self, verdict: str, *, evidence_ref: Optional[str] = None,
             confidence: Optional[float] = None, notes: Optional[str] = None,
             duration_ms: Optional[int] = None) -> "Branch":
        if verdict not in LOCAL_VERDICTS:
            raise ValueError(f"非法 verdict: {verdict!r}")
        self.local_verdict = verdict
        if evidence_ref is not None:
            self.evidence_ref = evidence_ref
        if confidence is not None:
            self.confidence = max(0.0, min(1.0, float(confidence)))
        if notes is not None:
            self.notes = notes
        if duration_ms is not None:
            self.duration_ms = int(duration_ms)
        self.executed_at = _now_iso()
        return self

    def has_evidence(self) -> bool:
        # 只有真实证据引用才算数；notes 是描述，不能当证据（否则 fail-closed 失效）
        return bool(self.evidence_ref)


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())


def new_branch(branch_type: str, hypothesis: str = "", **kwargs: Any) -> Branch:
    """创建分支，id 形如 br-<8hex>，与契约示例 `br-1` 兼容（任意字符串）。"""
    return Branch(
        branch_id=kwargs.pop("branch_id", f"br-{uuid.uuid4().hex[:8]}"),
        branch_type=branch_type,
        hypothesis=hypothesis,
        **kwargs,
    )


def get_branches(verification_plan: Any) -> list[Branch]:
    """从 intent.verificationPlan（dict 或 JSON 字符串）里读出 branches。"""
    plan = verification_plan
    if isinstance(plan, str):
        import json

        try:
            plan = json.loads(plan) if plan.strip() else {}
        except Exception:  # noqa: BLE001
            return []
    if not isinstance(plan, dict):
        return []
    raw = plan.get("branches") or []
    if not isinstance(raw, list):
        return []
    out: list[Branch] = []
    for item in raw:
        if isinstance(item, dict):
            try:
                out.append(Branch.from_dict(item))
            except Exception:  # noqa: BLE001
                continue
    return out


def attach_branches(verification_plan: Any, branches: Iterable[Branch]) -> dict[str, Any]:
    """把分支写回 verificationPlan（保留原有其它字段），供 PATCH attack-state 使用。"""
    plan = verification_plan
    if isinstance(plan, str):
        import json

        try:
            plan = json.loads(plan) if plan.strip() else {}
        except Exception:  # noqa: BLE001
            plan = {}
    plan = dict(plan) if isinstance(plan, dict) else {}
    plan["branches"] = [b.to_dict() if isinstance(b, Branch) else dict(b) for b in branches]
    return plan


def summarize(branches: Iterable[Branch]) -> dict[str, Any]:
    """分支统计（前端 DAG 分支树/整合器共用）。"""
    items = list(branches)
    counts = {v: 0 for v in LOCAL_VERDICTS}
    for b in items:
        counts[b.local_verdict] = counts.get(b.local_verdict, 0) + 1
    return {
        "total": len(items),
        "success": counts["success"],
        "fail": counts["fail"],
        "uncertain": counts["uncertain"],
        "with_evidence": sum(1 for b in items if b.has_evidence()),
        "types": sorted({b.branch_type for b in items}),
    }


def has_unresolved(branches: Iterable[Branch]) -> bool:
    return any(b.local_verdict == "uncertain" for b in branches)
