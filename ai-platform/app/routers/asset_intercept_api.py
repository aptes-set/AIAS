"""资产级人工干预 HTTP 面（A4 接线，对等 ARTEX ``asset_intercept.go``）。

路由全部**真的穿过** :class:`app.intercept.asset_intercept.AssetInterceptPolicy`：

    GET    /api/v1/asset-intercept/rules              规则列表（默认滤掉过期）
    POST   /api/v1/asset-intercept/rules              新建规则（201）
    PATCH  /api/v1/asset-intercept/rules/{rule_id}    启用/停用（toggle）
    DELETE /api/v1/asset-intercept/rules/{rule_id}    删除规则

**依赖注入**照 ``app/routers/company_api.py`` 的写法：模块级 ``get_policy()``
惰性单例，``set_policy(policy)`` 给测试/灰度注入（传 ``None`` = 重置，下次重新
惰性建）。默认策略的内存审计走 ``InterceptAudit.append``，规则新增/删除/命中
的审计由策略自己写，这里不造第二套审计表。

**错误形状**统一成 ``detail={"code": ..., "message": ...}``：规则语义不合法回
400，规则不存在回 404。
"""
from __future__ import annotations

import logging
import threading
from dataclasses import replace
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.intercept.asset_intercept import (
    AssetInterceptPolicy,
    AssetRule,
    AssetRuleError,
)

router = APIRouter(tags=["asset-intercept"])
logger = logging.getLogger(__name__)

_LOCK = threading.RLock()
_POLICY: AssetInterceptPolicy | None = None


# --------------------------------------------------------------------- 依赖注入


def get_policy() -> AssetInterceptPolicy:
    """当前资产级策略（惰性单例）。"""
    global _POLICY
    with _LOCK:
        if _POLICY is None:
            _POLICY = AssetInterceptPolicy()
        return _POLICY


def set_policy(policy: AssetInterceptPolicy | None) -> AssetInterceptPolicy | None:
    """注入/重置资产级策略（测试与灰度用；传 ``None`` 等于重置）。"""
    global _POLICY
    with _LOCK:
        _POLICY = policy
        return _POLICY


def reset_policy() -> None:
    """丢弃当前策略（下一个请求重新惰性建）。"""
    set_policy(None)


# --------------------------------------------------------------------- 错误映射


def _error(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code,
                         detail={"code": code, "message": message})


# --------------------------------------------------------------------- 请求模型


class AssetRuleIn(BaseModel):
    """新建资产级规则。``mode`` 与 ``action`` 互为别名（与 ARTEX 字段对齐）。"""

    target_kind: str = Field("", description="asset | asset_type | company")
    target: str = Field("", description="资产 ref/url/host、资产类型或公司")
    mode: str = Field("", description="allow | deny | ask")
    action: str = Field("", description="mode 的别名")
    reason: str = ""
    expires_at: float | None = None
    enabled: bool = True


class AssetRuleToggleIn(BaseModel):
    """启用/停用。``enabled`` 不传（或整个 body 不传）= 翻转当前状态。"""

    enabled: bool | None = None


# --------------------------------------------------------------------- 路由


@router.get(
    "/api/v1/asset-intercept/rules",
    tags=["asset-intercept"],
    summary="资产级干预规则列表",
)
def list_rules(
    include_expired: bool = Query(False, description="是否包含已过期规则"),
) -> dict[str, Any]:
    policy = get_policy()
    rules = policy.list_rules(include_expired=include_expired)
    return {"rules": [rule.to_dict() for rule in rules], "count": len(rules)}


@router.post(
    "/api/v1/asset-intercept/rules",
    tags=["asset-intercept"],
    summary="新建资产级干预规则",
    status_code=201,
)
def create_rule(body: AssetRuleIn) -> dict[str, Any]:
    policy = get_policy()
    mode = (body.mode or body.action or "").strip()
    if not mode:
        raise _error(400, "invalid_asset_rule", "mode 必填（allow | deny | ask）")
    try:
        rule = AssetRule(
            target_kind=body.target_kind,
            target=body.target,
            mode=mode,
            reason=body.reason,
            expires_at=body.expires_at,
            enabled=body.enabled,
        )
        saved = policy.add_rule(rule)
    except AssetRuleError as exc:
        raise _error(400, "invalid_asset_rule", str(exc)) from exc
    return {"ok": True, "id": saved.id, "rule": saved.to_dict()}


@router.patch(
    "/api/v1/asset-intercept/rules/{rule_id}",
    tags=["asset-intercept"],
    summary="启用/停用资产级干预规则（toggle）",
)
def patch_rule(rule_id: str, body: AssetRuleToggleIn | None = None) -> dict[str, Any]:
    policy = get_policy()
    existing = policy.get_rule(rule_id)
    if existing is None:
        raise _error(404, "asset_rule_not_found", f"资产级规则不存在：{rule_id}")
    if body is None or body.enabled is None:
        enabled = not existing.enabled
    else:
        enabled = bool(body.enabled)
    try:
        # 复用既有 add_rule：保留 id/created_at，写一条规则审计（不新造表）。
        saved = policy.add_rule(replace(existing, enabled=enabled))
    except AssetRuleError as exc:
        raise _error(400, "invalid_asset_rule", str(exc)) from exc
    return {"ok": True, "id": saved.id, "rule": saved.to_dict()}


@router.delete(
    "/api/v1/asset-intercept/rules/{rule_id}",
    tags=["asset-intercept"],
    summary="删除资产级干预规则",
)
def delete_rule(rule_id: str) -> dict[str, Any]:
    policy = get_policy()
    if policy.get_rule(rule_id) is None:
        raise _error(404, "asset_rule_not_found", f"资产级规则不存在：{rule_id}")
    if not policy.remove_rule(rule_id):
        raise _error(404, "asset_rule_not_found", f"资产级规则不存在：{rule_id}")
    return {"ok": True, "deleted": rule_id}


__all__ = [
    "AssetRuleIn",
    "AssetRuleToggleIn",
    "get_policy",
    "reset_policy",
    "router",
    "set_policy",
]
