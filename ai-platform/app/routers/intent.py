"""Intent analysis router (natural language -> structured plan)."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.intent import freeze as freeze_mod
from app.intent.planner import analyze_intent, plan_hash

router = APIRouter(prefix="/api/v1", tags=["Intent"])


class IntentRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=8000, description="自然语言需求/CTF 题面")
    target: str = Field(default="", max_length=2048)
    mode: str = Field(default="auto", max_length=20)
    maxExploits: int | None = Field(default=None, ge=1, le=10)
    taskId: str | None = Field(default=None, max_length=128,
                               description="传入则按任务冻结计划；改计划返回 409")


@router.post("/intent/analyze")
async def intent_analyze(req: IntentRequest):
    """把自然语言解析为目标类型/CTF 类别/目标/约束/预算/可执行计划。

    `taskId` 非空时：计划首次生成即冻结；同一任务提交不同计划返回 409。
    """
    profile = analyze_intent(req.text, target=req.target, mode=req.mode,
                             max_exploits=req.maxExploits)
    if req.taskId:
        try:
            freeze_mod.freeze(req.taskId, profile["plan"])
        except freeze_mod.PlanFrozenError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"code": 200, "message": "ok", "data": profile}


@router.get("/intent/capabilities")
async def intent_capabilities():
    return {
        "code": 200,
        "message": "ok",
        "data": {
            "task_types": ["ctf", "pentest", "audit", "research", "incident", "question"],
            "target_types": ["web", "api", "network", "cloud", "llm", "binary", "mobile", "source", "forensics"],
            "ctf_categories": ["web", "crypto", "pwn", "reverse", "misc", "forensics", "blockchain"],
            "modes": ["recon", "auto", "guided", "deep", "continuous"],
            "note": "规则引擎确定性输出；LLM 仅可润色，不改变类别与预算",
        },
    }

class PlanFreezeRequest(BaseModel):
    taskId: str = Field(..., min_length=1, max_length=128)
    plan: dict = Field(..., description="批准时的计划快照；plan_hash 缺失则服务端计算")


@router.post("/intent/plan/freeze")
async def freeze_plan(req: PlanFreezeRequest):
    """批准计划时冻结；同一任务提交不同计划返回 409（需重新审批）。"""
    try:
        digest = freeze_mod.freeze(req.taskId, req.plan)
    except freeze_mod.PlanFrozenError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"code": 200, "message": "ok", "data": {"taskId": req.taskId, "planHash": digest,
                                                    "planVersion": req.plan.get("plan_version", "1.0")}}


@router.get("/intent/plan/status")
async def plan_status(taskId: str):
    return {"code": 200, "message": "ok", "data": {"taskId": taskId,
                                                   "frozen": freeze_mod.is_frozen(taskId),
                                                   "planHash": freeze_mod.frozen_hash(taskId)}}
