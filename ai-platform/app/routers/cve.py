"""CP-7 路由：CVE 缓存查询 / 指纹匹配 / 经验库映射。

统一返回 ``{"code":200,"message":"ok","data":...}``；DB 未构建时返回 503 + 明确的
``CVE_DB_MISSING``，不伪造数据。
"""

from __future__ import annotations

import os
from typing import List, Optional

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.cve import CveStore, Fingerprint, enrich, match_fingerprints

router = APIRouter()

DB_PATH = os.getenv("CVE_DB_PATH", os.path.join("data", "cve.db"))


def _store() -> CveStore:
    return CveStore(DB_PATH)


def _ok(data):
    return {"code": 200, "message": "ok", "data": data}


def _err(code: int, message: str):
    return {"code": code, "message": message, "data": None}


class FingerprintIn(BaseModel):
    vendor: str = Field(..., min_length=1, max_length=200)
    product: str = Field(..., min_length=1, max_length=200)
    version: str = Field(default="", max_length=100)
    part: str = Field(default="", max_length=10)
    source: str = Field(default="", max_length=200)


class FingerprintRequest(BaseModel):
    fingerprints: List[FingerprintIn] = Field(..., min_length=1, max_length=50)
    min_cvss: float = Field(default=0.0, ge=0.0, le=10.0)
    min_confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    kev_only: bool = False
    limit: int = Field(default=50, ge=1, le=200)


class ExperienceRequest(BaseModel):
    cve_id: Optional[str] = Field(default=None, max_length=40)
    cwe: Optional[List[str]] = None


class RefreshRequest(BaseModel):
    nvdDir: Optional[str] = Field(default=None, max_length=500)
    cpeDir: Optional[str] = Field(default=None, max_length=500)
    kevPath: Optional[str] = Field(default=None, max_length=500)
    epssPath: Optional[str] = Field(default=None, max_length=500)
    limit: Optional[int] = Field(default=None, ge=1, le=100000)


@router.post("/api/v1/cve/refresh")
def cve_refresh(req: RefreshRequest):
    """Rebuild from a domestic mirror/local NVD feed; never fetches foreign sites."""
    from app.cve.store import build

    if not req.nvdDir and not req.cpeDir and not req.kevPath and not req.epssPath:
        return _err(400, "至少提供一个本地/国内镜像目录")
    tmp = DB_PATH + ".new"
    result = build(
        tmp,
        nvd_dir=req.nvdDir, cpe_dir=req.cpeDir,
        kev_path=req.kevPath, epss_path=req.epssPath, limit=req.limit,
    )
    os.replace(tmp, DB_PATH)
    return _ok(result)


@router.get("/api/v1/cve/stats")
def cve_stats():
    store = _store()
    return _ok(store.stats())


@router.post("/api/v1/cve/fingerprint")
def cve_fingerprint(req: FingerprintRequest):
    store = _store()
    if not store.available:
        return _err(503, f"CVE_DB_MISSING: {DB_PATH}")
    fps = [
        Fingerprint(vendor=f.vendor, product=f.product, version=f.version,
                    part=f.part, source=f.source)
        for f in req.fingerprints
    ]
    result = match_fingerprints(
        store,
        fps,
        min_cvss=req.min_cvss,
        min_confidence=req.min_confidence,
        kev_only=req.kev_only,
        limit=req.limit,
    )
    for m in result["matches"]:
        m["patterns"] = enrich({"cve_id": m["cve_id"], "cwe": ",".join(m["cwe"]),
                               "kev": m["kev"], "epss": m["epss"],
                               "cvss_score": m["cvss_score"]})["patterns"]
    return _ok(result)


@router.get("/api/v1/cve/search")
def cve_search(q: str = "", limit: int = 50):
    store = _store()
    if not store.available:
        return _err(503, f"CVE_DB_MISSING: {DB_PATH}")
    if not q.strip():
        return _err(400, "q 不能为空")
    limit = max(1, min(int(limit), 200))
    return _ok({"query": q, "results": store.search(q, limit=limit)})


@router.get("/api/v1/cve/{cve_id}")
def cve_detail(cve_id: str):
    store = _store()
    if not store.available:
        return _err(503, f"CVE_DB_MISSING: {DB_PATH}")
    row = store.get(cve_id)
    if row is None:
        return _err(404, f"{cve_id} not found")
    return _ok(enrich(row))


@router.post("/api/v1/cve/experience")
def cve_experience(req: ExperienceRequest):
    store = _store()
    cwe: list[str] = list(req.cwe or [])
    base: dict = {"cve_id": req.cve_id, "cwe": ",".join(cwe)}
    if req.cve_id:
        if not store.available:
            return _err(503, f"CVE_DB_MISSING: {DB_PATH}")
        row = store.get(req.cve_id)
        if row is None:
            return _err(404, f"{req.cve_id} not found")
        base = row
        cwe = (row.get("cwe") or "").split(",")
    if not cwe:
        return _err(400, "需要 cve_id 或 cwe")
    return _ok(enrich(base))
