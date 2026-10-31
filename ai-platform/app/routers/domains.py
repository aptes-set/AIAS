"""P5 域包 API：列出 16 个域、按 id 取详情、结构自检。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.domains.packs import DOMAIN_PACKS, get_pack, validate

router = APIRouter(prefix="/api/v1", tags=["Domains"])


@router.get("/domains")
async def list_domains():
    return {"code": 200, "message": "ok",
            "data": {"count": len(DOMAIN_PACKS),
                     "domains": [p.as_dict() for p in DOMAIN_PACKS]}}


@router.get("/domains/validate")
async def validate_domains():
    errors = validate()
    return {"code": 200, "message": "ok",
            "data": {"ok": not errors, "count": len(DOMAIN_PACKS), "errors": errors}}


@router.get("/domains/{domain}")
async def get_domain(domain: str):
    pack = get_pack(domain)
    if pack is None:
        raise HTTPException(status_code=404, detail=f"unknown domain: {domain}")
    return {"code": 200, "message": "ok", "data": pack.as_dict()}
