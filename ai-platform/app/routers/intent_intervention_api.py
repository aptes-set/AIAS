"""意图级人工干预 HTTP 面（A4 接线，对等 ARTEX ``intent_intervention.go``）。

路由全部**真的穿过** :class:`app.intercept.intent_intervention.IntentInterventionPolicy`：

    GET    /api/v1/intent-intervention/rules            规则列表
    POST   /api/v1/intent-intervention/rules            新建规则（201）
    DELETE /api/v1/intent-intervention/rules/{rule_id}  删除规则
    POST   /api/v1/intent-intervention/attempts         上报一次 after_attempt

**依赖注入**照 ``app/routers/company_api.py`` 的写法：模块级 ``get_policy()``
惰性单例，``set_policy(policy)`` 给测试/灰度注入（传 ``None`` = 重置，下次重新
惰性建）。规则新增/删除/命中与尝试计数都走策略自己的 ``InterceptAudit.append``，
这里不造第二套审计表。

**错误形状**统一成 ``detail={"code": ..., "message": ...}``：规则语义不合法回
400，规则不存在回 404。
"""
from __future__ import annotations

import logging
import threading
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.intercept.intent_intervention import (
    IntentInterventionPolicy,
    IntentRule,
    IntentRuleError,
)

router = APIRouter(tags=["intent-intervention"])
logger = logging.getLogger(__name__)

_LOCK = threading.RLock()
_POLICY: IntentInterventionPolicy | None = None


# --------------------------------------------------------------------- 依赖注入


def get_policy() -> IntentInterventionPolicy:
    """当前意图级策略（惰性单例）。"""
    global _POLICY
    with _LOCK:
        if _POLICY is None:
            _POLICY = IntentInterventionPolicy()
        return _POLICY


def set_policy(policy: IntentInterventionPolicy | None) -> IntentInterventionPolicy | None:
    """注入/重置意图级策略（测试与灰度用；传 ``None`` 等于重置）。"""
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


class IntentRuleIn(BaseModel):
    """新建意图级规则。``intent_id`` 与 ``intent_kind`` 至少给一个。"""

    intent_id: str = ""
    intent_kind: str = ""
    action: str = Field("", description="stop | pause | force_report | allow_retry")
    reason: str = ""
    max_attempts: int | None = None
    enabled: bool = True


class AttemptIn(BaseModel):
    """上报一次尝试结果（走 ``after_attempt``）。"""

    intent_id: str = ""
    intent_kind: str = ""
    outcome: str = Field("", description="done | failed | blocked")


# --------------------------------------------------------------------- 路由


@router.get(
    "/api/v1/intent-intervention/rules",
    tags=["intent-intervention"],
    summary="意图级干预规则列表",
)
def list_rules() -> dict[str, Any]:
    policy = get_policy()
    rules = policy.list_rules()
    return {"rules": [rule.to_dict() for rule in rules], "count": len(rules)}


@router.post(
    "/api/v1/intent-intervention/rules",
    tags=["intent-intervention"],
    summary="新建意图级干预规则",
    status_code=201,
)
def create_rule(body: IntentRuleIn) -> dict[str, Any]:
    policy = get_policy()
    try:
        rule = IntentRule(
            intent_id=body.intent_id,
            action=body.action,
            reason=body.reason,
            max_attempts=body.max_attempts,
            intent_kind=body.intent_kind,
            enabled=body.enabled,
        )
        saved = policy.add_rule(rule)
    except IntentRuleError as exc:
        raise _error(400, "invalid_intent_rule", str(exc)) from exc
    return {"ok": True, "id": saved.id, "rule": saved.to_dict()}


@router.delete(
    "/api/v1/intent-intervention/rules/{rule_id}",
    tags=["intent-intervention"],
    summary="删除意图级干预规则",
)
def delete_rule(rule_id: str) -> dict[str, Any]:
    policy = get_policy()
    if policy.get_rule(rule_id) is None:
        raise _error(404, "intent_rule_not_found", f"意图级规则不存在：{rule_id}")
    if not policy.remove_rule(rule_id):
        raise _error(404, "intent_rule_not_found", f"意图级规则不存在：{rule_id}")
    return {"ok": True, "deleted": rule_id}


@router.post(
    "/api/v1/intent-intervention/attempts",
    tags=["intent-intervention"],
    summary="上报一次意图尝试结果（after_attempt）",
)
def report_attempt(body: AttemptIn) -> dict[str, Any]:
    policy = get_policy()
    intent: dict[str, str] = {}
    intent_id = (body.intent_id or "").strip()
    intent_kind = (body.intent_kind or "").strip()
    if intent_id:
        intent["intent_id"] = intent_id
    if intent_kind:
        intent["intent_kind"] = intent_kind
    if not intent:
        raise _error(400, "invalid_intent", "intent_id 与 intent_kind 至少给一个")
    outcome = (body.outcome or "").strip().lower()
    if not outcome:
        raise _error(400, "invalid_outcome", "outcome 必填（done | failed | blocked）")
    try:
        result = policy.after_attempt(intent, outcome)
    except IntentRuleError as exc:
        raise _error(400, "invalid_outcome", str(exc)) from exc
    return {"ok": True, "attempt": result.to_dict()}


__all__ = [
    "AttemptIn",
    "IntentRuleIn",
    "get_policy",
    "reset_policy",
    "router",
    "set_policy",
]
