"""交战与审批（P1）。

对外只暴露客户端函数；策略层与编排器都从这里取，避免各处自己拼 HTTP。

ROE-02（N-29）：``RoeToolGate`` 是工具层的第二道闸门（construct/logic/authz 三族
发请求前查 roe，无交战 → 只允许只读公网知识查询）。
"""
from app.engagement.client import (
    create_approval,
    get_approval,
    is_target_allowed,
    list_approvals,
    task_engagement_id,
)
from app.engagement.roe_gate import (
    RoeToolGate,
    family_of,
    install_default_gate,
    roe_enabled,
)

__all__ = [
    "is_target_allowed",
    "create_approval",
    "get_approval",
    "list_approvals",
    "task_engagement_id",
    "RoeToolGate",
    "family_of",
    "install_default_gate",
    "roe_enabled",
]