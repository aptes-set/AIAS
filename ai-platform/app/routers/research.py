"""Vulnerability-research router.

Exposes the 0day research pipeline:
surface -> taint / patch-diff -> plan -> campaign -> chain.

Live campaigns are gated: explicit allowlist + authorizationConfirmed + budget.
Tree-diff (reading arbitrary host paths) is disabled unless
``RESEARCH_ALLOW_TREE_DIFF=1`` is set by the operator.
"""
from __future__ import annotations

import os

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.research import (
    analyze_diff,
    analyze_source,
    analyze_trees,
    build_research_chain,
    build_surface,
    plan_campaign,
    plan_probes,
    run_campaign,
)
from app.research.campaign import SEVERITY_BY_CWE  # noqa: F401

router = APIRouter(prefix="/api/v1/research", tags=["Research"])


class SurfaceRequest(BaseModel):
    url: str = Field(default="", max_length=2048)
    html: str = Field(default="", max_length=2_000_000)
    js: str = Field(default="", max_length=2_000_000)
    openapi: dict | None = None
    requests: list[dict] | None = Field(default=None, max_length=500)
    maxEndpoints: int = Field(default=300, ge=1, le=1000)


class TaintRequest(BaseModel):
    code: str = Field(..., min_length=1, max_length=2_000_000)
    language: str = Field(default="auto", max_length=20)
    filename: str = Field(default="", max_length=512)


class PatchDiffRequest(BaseModel):
    diff: str = Field(default="", max_length=5_000_000)
    message: str = Field(default="", max_length=4000)
    oldRoot: str = Field(default="", max_length=2048)
    newRoot: str = Field(default="", max_length=2048)


class CampaignPlanRequest(BaseModel):
    target: str = Field(..., min_length=1, max_length=2048)
    surface: dict | None = None
    html: str = Field(default="", max_length=2_000_000)
    js: str = Field(default="", max_length=2_000_000)
    openapi: dict | None = None
    budget: int = Field(default=120, ge=1, le=500)
    allowlist: list[str] = Field(default_factory=list, max_length=20)
    allowPrivate: bool = False
    seed: int = 20261030


class CampaignRunRequest(CampaignPlanRequest):
    authorizationConfirmed: bool = False
    maxRequests: int = Field(default=200, ge=1, le=500)


class ChainRequest(BaseModel):
    target: str = Field(default="", max_length=2048)
    findings: list[dict] = Field(default_factory=list, max_length=200)
    surface: dict | None = None


@router.get("/capabilities")
async def research_capabilities():
    return {
        "code": 200,
        "message": "ok",
        "data": {
            "stages": ["surface", "taint", "patchdiff", "plan", "campaign", "chain"],
            "taint_languages": ["javascript", "typescript", "python"],
            "mutation_families": sorted(__import__("app.research.fuzz", fromlist=["FAMILIES"]).FAMILIES),
            "confirmation": "baseline + differential oracle + repeats + benign control",
            "safety": {
                "allowlist_required": True,
                "authorization_required": True,
                "metadata_blocked": True,
                "destructive_methods": False,
                "tree_diff_enabled": os.getenv("RESEARCH_ALLOW_TREE_DIFF", "0") == "1",
            },
            "limits": [
                "静态污点分析为过程内，不追踪跨函数/跨文件",
                "动态 campaign 只证明'输入导致可解释差异'，利用链需人工/后续阶段确认",
                "无 LLM 也可用；LLM 只做叙述增强",
            ],
        },
    }


@router.post("/surface")
async def research_surface(req: SurfaceRequest):
    data = build_surface(seed_url=req.url, html=req.html, js=req.js,
                         openapi=req.openapi, requests=req.requests,
                         max_endpoints=req.maxEndpoints)
    return {"code": 200, "message": "ok", "data": data}


@router.post("/taint")
async def research_taint(req: TaintRequest):
    data = analyze_source(req.code, language=req.language, filename=req.filename)
    return {"code": 200, "message": "ok", "data": data}


@router.post("/patch-diff")
async def research_patchdiff(req: PatchDiffRequest):
    if req.diff:
        data = analyze_diff(req.diff, message=req.message)
    elif req.oldRoot and req.newRoot:
        if os.getenv("RESEARCH_ALLOW_TREE_DIFF", "0") != "1":
            return {"code": 403, "message": "tree diff disabled (set RESEARCH_ALLOW_TREE_DIFF=1)",
                    "data": None}
        data = analyze_trees(req.oldRoot, req.newRoot)
    else:
        return {"code": 400, "message": "diff or (oldRoot+newRoot) required", "data": None}
    return {"code": 200, "message": "ok", "data": data}


@router.post("/plan")
async def research_plan(req: CampaignPlanRequest):
    data = plan_campaign(req.target, surface=req.surface, url=req.target,
                         html=req.html, js=req.js, openapi=req.openapi,
                         budget=req.budget, allowlist=req.allowlist,
                         allow_private=req.allowPrivate, seed=req.seed)
    return {"code": 200, "message": "ok", "data": data}


@router.post("/campaign")
async def research_campaign(req: CampaignRunRequest):
    if not req.authorizationConfirmed:
        return {"code": 400, "message": "authorizationConfirmed=true required", "data": None}
    if not req.allowlist:
        return {"code": 400, "message": "allowlist required", "data": None}
    surface = req.surface or build_surface(seed_url=req.target, html=req.html, js=req.js,
                                           openapi=req.openapi)
    result = await run_campaign(
        req.target, surface, allowlist=req.allowlist,
        authorization_confirmed=req.authorizationConfirmed,
        allow_private=req.allowPrivate, budget=req.budget,
        max_requests=req.maxRequests, seed=req.seed,
    )
    # never echo full response bodies to the UI; evidence is already summarised
    return {"code": 200, "message": "ok", "data": result}


@router.post("/probes")
async def research_probes(req: CampaignPlanRequest):
    surface = req.surface or build_surface(seed_url=req.target, html=req.html,
                                           js=req.js, openapi=req.openapi)
    data = plan_probes(surface, budget=req.budget, seed=req.seed)
    return {"code": 200, "message": "ok", "data": data}


@router.post("/chain")
async def research_chain(req: ChainRequest):
    data = build_research_chain(req.findings, surface=req.surface, target=req.target)
    return {"code": 200, "message": "ok", "data": data}
