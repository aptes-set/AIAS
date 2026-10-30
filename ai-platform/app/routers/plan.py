"""链规划 API（P3）。

- ``POST /api/v1/plan/next``：给定事实（或观测）与目标，返回下一步最优动作 / 路径 / 缺什么。

请求体：
    {
      "facts": [{"predicate": "can_read_file", "args": {"path": "/etc/passwd"}}],
      "observations": [{"url": "...", "status": 200, "body": "..."}],   // 可选，自动 grounding
      "goal": {"predicate": "has_session", "args": {"role": "admin"}},
      "max_depth": 6
    }
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body

from app.planner import ground_observations, plan_next
from app.planner.grounding import facts_from_dicts

router = APIRouter(prefix="/api/v1/plan", tags=["plan"])


@router.post("/next")
def plan_next_api(payload: dict[str, Any] = Body(default={})) -> dict:
    facts = facts_from_dicts(payload.get("facts"))
    observations = payload.get("observations") or []
    if isinstance(observations, list) and observations:
        for grounded in ground_observations(observations):
            facts.append(grounded.fact)

    goal = payload.get("goal") or {}
    if not isinstance(goal, dict):
        goal = {}
    max_depth = int(payload.get("max_depth") or 6)
    result = plan_next(facts, goal, max_depth=max(1, min(max_depth, 12)))
    out = result.as_dict()
    out["facts"] = [{"predicate": f.predicate, "args": f.args_dict} for f in facts]
    return out
