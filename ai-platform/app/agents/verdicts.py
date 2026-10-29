"""统一判定入口：authz 分支 + CP-5 Web 分支。

`VerificationOrchestrator` 只依赖这里，避免判定逻辑散落在各 planner 里。
"""
from __future__ import annotations

from typing import Any

from app.agents.authz.judges import judge_steps as judge_authz_steps
from app.agents.business.judges import BUSINESS_KINDS, judge_business
from app.agents.web.judges import WEB_KINDS, judge_web


def judge_steps(spec: dict | None, results: list[dict]) -> tuple[str, float, str]:
    kind = str((spec or {}).get("kind") or "")
    if kind in WEB_KINDS:
        return judge_web(kind, results, spec)
    if kind in BUSINESS_KINDS:
        return judge_business(kind, results, spec)
    return judge_authz_steps(spec, results)
