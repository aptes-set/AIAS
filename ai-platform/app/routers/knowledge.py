"""知识层 API（P2）。

- ``POST /api/v1/knowledge/lookup``  现场查询（带引用；查不到必须 refused）
- ``POST /api/v1/knowledge/search``  本地混合检索（BM25 + 向量）
- ``GET  /api/v1/knowledge/sources`` 来源清单（含 TTL，便于审计）
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body

from app.knowledge.fetcher import SOURCES
from app.knowledge.lookup import lookup

router = APIRouter(prefix="/api/v1/knowledge", tags=["knowledge"])


@router.post("/lookup")
async def knowledge_lookup(payload: dict[str, Any] = Body(default={})) -> dict:
    query = str(payload.get("query") or "").strip()
    scope = str(payload.get("scope") or "both")
    ctf = bool(payload.get("ctf"))
    keywords = payload.get("keywords") or []
    if not isinstance(keywords, list):
        keywords = []
    result = await lookup(query, scope=scope, ctf=ctf, keywords=[str(k) for k in keywords])
    return result.as_dict()


@router.post("/search")
async def knowledge_search(payload: dict[str, Any] = Body(default={})) -> dict:
    """本地检索：直接复用工具层同一实现，避免两套召回逻辑。

    P14：无租户身份（既无 X-Tenant 也无任务上下文）返回 401 tenant_required，
    不再静默按 public 检索——否则跨交战可见就是这条路由放出去的。
    """
    from fastapi import HTTPException

    from app.agent.executor import execute_tool
    from app.kb.governance import TenantRequired, require_actor

    try:
        require_actor(purpose="knowledge.search")
    except TenantRequired as exc:
        raise HTTPException(status_code=401, detail={
            "ok": False, "error": exc.error, "reason": exc.reason,
        }) from exc

    query = str(payload.get("query") or "")
    top_k = int(payload.get("top_k") or 5)
    return await execute_tool("search_knowledge", {"query": query, "top_k": top_k})


@router.get("/sources")
def knowledge_sources() -> dict:
    return {
        "sources": [
            {"id": s.id, "name": s.name, "kind": s.kind, "ttl_days": s.ttl_days, "base": s.base}
            for s in SOURCES
        ]
    }
