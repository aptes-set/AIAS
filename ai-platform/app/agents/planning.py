"""统一分支规划入口：CP-4 authz + CP-5 web。

`VerificationOrchestrator.plan_branches` 先问这里；命中即确定性规划，否则回落 LLM。
"""
from __future__ import annotations

from typing import Any, Optional

from app.agents.authz import planner as authz_planner
from app.agents.business import planner as business_planner
from app.agents.web import planner as web_planner

WEB_FAMILIES = web_planner.FAMILIES
AUTHZ_FAMILIES = authz_planner.FAMILIES
BUSINESS_FAMILIES = ("business",)


def family_for(signal: str) -> Optional[str]:
    # 认证/授权与 Web 漏洞优先；业务关键词（订单/支付…）最宽，放最后避免抢占 IDOR/JWT
    return (authz_planner.family_for(signal)
            or web_planner.family_for(signal)
            or business_planner.family_for(signal))


def plan(
    signal: str,
    *,
    family: Optional[str] = None,
    max_branches: int = 3,
    url: Optional[str] = None,
    sessions: Optional[dict[str, str]] = None,
    victim_marker: Optional[str] = None,
    evil_host: str = "evil.example",
    weak_keys: Optional[list[str]] = None,
    endpoint: Optional[str] = None,
    public_key: Optional[str] = None,
    jku_url: Optional[str] = None,
    oauth_login: Optional[dict[str, Any]] = None,
    oauth_consent: Optional[dict[str, Any]] = None,
    param: Optional[str] = None,
    os_name: str = "auto",
    php: Optional[bool] = None,
    upload_url: Optional[str] = None,
    field_name: Optional[str] = None,
    marker: Optional[str] = None,
    landing_template: Optional[str] = None,
    mode: str = "stored",
    deser_format: Optional[str] = None,
    method: str = "GET",
    inject: Optional[str] = None,
    entity: Optional[str] = None,
    business_model: Optional[dict[str, Any]] = None,
    fingerprints: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    fam = family or family_for(signal)
    if fam == "business":
        planned = business_planner.plan(
            signal, entity=entity, model=business_model, max_branches=max_branches,
        )
    elif fam in AUTHZ_FAMILIES:
        planned = authz_planner.plan(
            signal, family=fam, max_branches=max_branches, url=url,
            sessions=sessions, victim_marker=victim_marker, evil_host=evil_host,
            weak_keys=weak_keys, endpoint=endpoint, public_key=public_key,
            jku_url=jku_url,
            oauth_login=oauth_login, oauth_consent=oauth_consent,
        )
    elif fam in WEB_FAMILIES:
        planned = web_planner.plan(
            signal, family=fam, max_branches=max_branches, url=url, param=param,
            os_name=os_name, php=php, upload_url=upload_url, field_name=field_name,
            marker=marker, landing_template=landing_template, mode=mode,
            deser_format=deser_format, method=method, inject=inject,
        )
    else:
        planned = {"ok": False, "family": None,
                   "reason": "信号未命中 认证授权/文件上传/LFI/反序列化 任一机制",
                   "branches": []}

    # CP-7：有指纹时附加 CVE 上下文（失败自动降级，不影响原规划）
    if fingerprints:
        try:
            from app.agents.cve_enrich import enrich_plan
            planned = enrich_plan(planned, fingerprints)
        except Exception:  # noqa: BLE001
            pass
    return planned


def plan_summary(planned: dict[str, Any]) -> dict[str, Any]:
    family = planned.get("family")
    if family == "business":
        summary = business_planner.plan_summary(planned)
    elif family in WEB_FAMILIES:
        summary = web_planner.plan_summary(planned)
    else:
        summary = authz_planner.plan_summary(planned)
    summary.setdefault("patterns", [])
    return summary


def is_web_family(family: Optional[str]) -> bool:
    return family in WEB_FAMILIES


__all__ = ["family_for", "plan", "plan_summary", "is_web_family",
           "WEB_FAMILIES", "AUTHZ_FAMILIES", "BUSINESS_FAMILIES"]
