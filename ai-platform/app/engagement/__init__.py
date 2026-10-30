"""交战与审批（P1）。

对外只暴露客户端函数；策略层与编排器都从这里取，避免各处自己拼 HTTP。
"""
from app.engagement.client import (
    create_approval,
    get_approval,
    is_target_allowed,
    list_approvals,
    task_engagement_id,
)

__all__ = [
    "is_target_allowed",
    "create_approval",
    "get_approval",
    "list_approvals",
    "task_engagement_id",
]