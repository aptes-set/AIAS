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

    A4 补齐（资产级 / 意图级干预）—— 与 gate 同一套闸门，只是更粗的**前置筛选**：

    AssetInterceptPolicy.add_rule / remove_rule / list_rules / check(asset) / handoff
    AssetRule(target_kind, target, mode, reason, expires_at)   mode: allow|deny|ask
    IntentInterventionPolicy.before_attempt / after_attempt / match / handoff
    IntentRule(intent_id | intent_kind, action, reason, max_attempts=None)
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
from app.intercept.asset_intercept import (
    AUDIT_RULE_ADD,
    AUDIT_RULE_HIT,
    AUDIT_RULE_REMOVE,
    DECISION_ALLOW,
    DECISION_DENY,
    DECISION_SUSPEND,
    MODE_ALLOW,
    MODE_ASK,
    MODE_DENY,
    MODES,
    SPECIFICITY,
    TARGET_KINDS,
    TARGET_KIND_ASSET,
    TARGET_KIND_ASSET_TYPE,
    TARGET_KIND_COMPANY,
    AssetInterceptPolicy,
    AssetRule,
    AssetRuleError,
    Decision as InterventionDecision,
    approval_gate_enabled,
    asset_view,
    install_asset_intercept,
)
from app.intercept.intent_intervention import (
    ACTION_ALLOW_RETRY,
    ACTION_FORCE_REPORT,
    ACTION_PAUSE,
    ACTION_STOP,
    ACTIONS as INTENT_ACTIONS,
    DECISION_REPORT,
    DECISION_WAIT,
    IntentInterventionPolicy,
    IntentRule,
    IntentRuleError,
    AttemptOutcome,
    install_intent_intervention,
    intent_key,
    intent_kind,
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
    # asset_intercept（资产级干预）
    "AUDIT_RULE_ADD", "AUDIT_RULE_HIT", "AUDIT_RULE_REMOVE",
    "AssetInterceptPolicy", "AssetRule", "AssetRuleError",
    "DECISION_ALLOW", "DECISION_DENY", "DECISION_SUSPEND",
    "InterventionDecision", "MODE_ALLOW", "MODE_ASK", "MODE_DENY", "MODES",
    "SPECIFICITY", "TARGET_KINDS", "TARGET_KIND_ASSET", "TARGET_KIND_ASSET_TYPE",
    "TARGET_KIND_COMPANY", "approval_gate_enabled", "asset_view",
    "install_asset_intercept",
    # intent_intervention（意图级干预）
    "ACTION_ALLOW_RETRY", "ACTION_FORCE_REPORT", "ACTION_PAUSE", "ACTION_STOP",
    "AttemptOutcome", "DECISION_REPORT", "DECISION_WAIT", "INTENT_ACTIONS",
    "IntentInterventionPolicy", "IntentRule", "IntentRuleError",
    "install_intent_intervention", "intent_key", "intent_kind",
]
