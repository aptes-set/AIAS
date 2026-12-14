"""intercept：危险动作人工在环（S5.6-01 / 阶段 5.6，对齐 ARTEX ``intercept/`` 1178 行）。

**先对照再补（本项目既有审批粒度 → 本包补的差异）**

1. 既有 ``app.kernel.policy.ApprovalPolicy`` + ``app.engagement.client.create_approval``：
   粒度是**工具级布尔**（``spec.requires_approval`` + ``ctx.approved`` / ``approved_actions``），
   决策靠后端审批表 + ``/resume``；同工具的 ``GET /health`` 与 ``DELETE /api/users/7`` 同样处理。
2. 缺口一：没有**参数级**危险分级（HTTP DELETE/PUT、rm -rf、提权、横向、写系统路径、读凭据），
   也没有"改参数后批准"这条分支（只有 allow/defer/deny）。
3. 缺口二：进程内没有**挂起对象**（详情：工具/参数/目标/预期影响/已用证据/截止时间）、没有
   30 分钟**超时转拒绝**、没有"本任务内同类不再询问 + 可撤销"，也没有 append-only 的
   **决策审计**（谁/何时/改了什么/耗时）。

本包只补这三个缺口，不动既有 Policy/后端审批表；接线方式：在工具执行前调
:meth:`InterceptGate.before_call`，挂起时等人 ``decide``，再 ``resume`` 取最终参数。

    公开 API
    --------
    DangerClassifier.classify(tool, args, target) -> Verdict(danger, reasons)
    InterceptGate.before_call / decide / wait / resume / timeout_sweep
    InterceptGate.remember / forget / is_remembered
    InMemoryAudit / SqliteAudit（append-only，禁 update/delete）
"""
from __future__ import annotations

from app.intercept.intercept_audit import (
    ACTIONS,
    RESULTS,
    AuditImmutableError,
    AuditRecord,
    InMemoryAudit,
    InterceptAudit,
    SqliteAudit,
    diff_args,
    make_audit,
)
from app.intercept.intercept_gate import (
    ACTION_APPROVE,
    ACTION_MODIFY,
    ACTION_REJECT,
    ACTION_TIMEOUT,
    DECISION_ALLOWED,
    DECISION_ALLOWED_LOW,
    DECISION_REMEMBERED,
    DECISION_SUSPENDED,
    DEFAULT_TIMEOUT_SECONDS,
    STATE_APPROVED,
    STATE_PENDING,
    STATE_REJECTED,
    GateOutcome,
    InterceptError,
    InterceptGate,
    InterceptRequest,
    InvalidDecision,
    RequestClosed,
    RequestNotFound,
    install_gate,
)
from app.intercept.intercept_rules import (
    CRITICAL,
    DEFAULT_RULES,
    HIGH,
    LOW,
    RANK,
    SAFE,
    SEVERITY_ORDER,
    DangerClassifier,
    DangerRule,
    Reason,
    Verdict,
    impact_summary,
)

__all__ = [
    # rules
    "CRITICAL", "DEFAULT_RULES", "DangerClassifier", "DangerRule", "HIGH", "LOW",
    "RANK", "Reason", "SAFE", "SEVERITY_ORDER", "Verdict", "impact_summary",
    # gate
    "ACTION_APPROVE", "ACTION_MODIFY", "ACTION_REJECT", "ACTION_TIMEOUT",
    "DECISION_ALLOWED", "DECISION_ALLOWED_LOW", "DECISION_REMEMBERED",
    "DECISION_SUSPENDED", "DEFAULT_TIMEOUT_SECONDS", "GateOutcome", "InterceptError",
    "InterceptGate", "InterceptRequest", "InvalidDecision", "RequestClosed",
    "RequestNotFound", "STATE_APPROVED", "STATE_PENDING", "STATE_REJECTED",
    "install_gate",
    # audit
    "ACTIONS", "RESULTS", "AuditImmutableError", "AuditRecord", "InMemoryAudit",
    "InterceptAudit", "SqliteAudit", "diff_args", "make_audit",
]
