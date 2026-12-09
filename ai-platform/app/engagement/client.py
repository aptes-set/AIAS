"""交战与审批的 AI 侧客户端（P1 Step 3）。

职责：把后端的能力包成"内核策略可直接调用"的三个函数：

- :func:`is_target_allowed`  → 范围校验（ScopePolicy）
- :func:`create_approval`    → 提交挂起审批（ApprovalPolicy / 编排器）
- :func:`get_approval`       → 轮询审批状态（编排器恢复时）

**降级约定**（很重要）：
后端不可达时返回 ``None`` 而不是 ``False``——让调用方区分"明确拒绝"与"查不到"。
策略层对 ``None`` 的处理是 **fail-closed**（拒绝），因为"查不到范围"不等于"在范围内"。
"""
from __future__ import annotations

import logging
import os

import httpx

logger = logging.getLogger(__name__)

BACKEND_URL = os.getenv("BACKEND_URL", "http://backend:8080").rstrip("/")
INTERNAL_API_TOKEN = os.getenv("INTERNAL_API_TOKEN", "")
TIMEOUT = 8.0

__all__ = [
    "is_target_allowed",
    "create_approval",
    "get_approval",
    "list_approvals",
]


def _headers(user_id: int = 0) -> dict:
    headers = {"Content-Type": "application/json"}
    if INTERNAL_API_TOKEN:
        headers["X-Internal-Token"] = INTERNAL_API_TOKEN
    if user_id:
        headers["X-User-Id"] = str(user_id)
    return headers


def _unwrap(payload):
    """后端统一返回 {code,message,data}；这里解包并保留业务错误。"""
    if isinstance(payload, dict) and payload.get("code") == 200:
        return payload.get("data")
    if isinstance(payload, dict):
        return None
    return None


async def is_target_allowed(engagement_id: int, user_id: int, target: str) -> bool | None:
    """目标是否在交战范围内。

    :return: True/False 为明确结论；None 表示查询失败（调用方必须按拒绝处理）
    """
    if engagement_id is None or not target:
        return None
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=TIMEOUT) as client:
            resp = await client.get(
                f"{BACKEND_URL}/api/internal/engagements/{int(engagement_id)}/allow",
                params={"target": target},
                headers=_headers(user_id),
            )
            resp.raise_for_status()
            data = _unwrap(resp.json())
            if isinstance(data, bool):
                return data
            return None
    except Exception as exc:  # noqa: BLE001  网络/鉴权失败一律视为"查不到"
        logger.warning("scope check failed engagement=%s target=%s: %s", engagement_id, target, exc)
        return None


async def create_approval(
    user_id: int,
    *,
    task_id: int,
    action: str,
    risk_level: str = "high",
    phase: str = "",
    step_id: str = "",
    payload: dict | None = None,
    expires_in_seconds: int = 1800,
) -> dict | None:
    """提交一条审批请求，返回后端记录（含 id/expiresAt）；失败返回 None。"""
    body = {
        "taskId": task_id,
        "action": action,
        "riskLevel": risk_level,
        "phase": phase,
        "stepId": step_id,
        "payload": payload or {},
        "expiresInSeconds": expires_in_seconds,
    }
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=TIMEOUT) as client:
            resp = await client.post(
                f"{BACKEND_URL}/api/internal/approvals",
                json=body,
                headers=_headers(user_id),
            )
            resp.raise_for_status()
            return _unwrap(resp.json())
    except Exception as exc:  # noqa: BLE001
        logger.warning("create approval failed task=%s action=%s: %s", task_id, action, exc)
        return None


async def get_approval(user_id: int, approval_id: int) -> dict | None:
    """查一条审批的当前状态；失败返回 None。"""
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=TIMEOUT) as client:
            resp = await client.get(
                f"{BACKEND_URL}/api/internal/approvals/{int(approval_id)}",
                headers=_headers(user_id),
            )
            resp.raise_for_status()
            return _unwrap(resp.json())
    except Exception as exc:  # noqa: BLE001
        logger.warning("get approval failed id=%s: %s", approval_id, exc)
        return None


async def list_approvals(user_id: int, task_id: int, status: str = "") -> list:
    """某任务的审批列表；失败返回空列表。"""
    params = {"taskId": task_id}
    if status:
        params["status"] = status
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=TIMEOUT) as client:
            resp = await client.get(
                f"{BACKEND_URL}/api/internal/approvals",
                params=params,
                headers=_headers(user_id),
            )
            resp.raise_for_status()
            data = _unwrap(resp.json())
            return data if isinstance(data, list) else []
    except Exception as exc:  # noqa: BLE001
        logger.warning("list approvals failed task=%s: %s", task_id, exc)
        return []


async def task_engagement_id(user_id: int, task_id: int) -> int | None:
    """任务所属交战 id（编排器启动时取一次，用于范围强制）。

    后端不可达 / 任务没有交战 → None（未挂交战的任务保持历史行为）。
    """
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=TIMEOUT) as client:
            resp = await client.get(
                f"{BACKEND_URL}/api/internal/scan-task/{int(task_id)}/status",
                headers=_headers(user_id),
            )
            resp.raise_for_status()
            data = _unwrap(resp.json())
            if isinstance(data, dict):
                value = data.get("engagementId")
                return int(value) if value else None
            return None
    except Exception as exc:  # noqa: BLE001
        logger.warning("resolve engagement failed task=%s: %s", task_id, exc)
        return None
