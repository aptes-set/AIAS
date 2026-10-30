"""Intent analysis router (natural language -> structured plan)."""
from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.intent.planner import analyze_intent

router = APIRouter(prefix="/api/v1", tags=["Intent"])


class IntentRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=8000, description="自然语言需求/CTF 题面")
    target: str = Field(default="", max_length=2048)
    mode: str = Field(default="auto", max_length=20)
    maxExploits: int | None = Field(default=None, ge=1, le=10)


@router.post("/intent/analyze")
async def intent_analyze(req: IntentRequest):
    """把自然语言解析为目标类型/CTF 类别/目标/约束/预算/可执行计划。"""
    profile = analyze_intent(req.text, target=req.target, mode=req.mode,
                             max_exploits=req.maxExploits)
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
