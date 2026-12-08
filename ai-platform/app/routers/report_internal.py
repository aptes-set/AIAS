"""`/api/internal/v1/report/**`：AI 侧 PDF 渲染与九段合成（内部接口）。

契约：`docs/contracts/v8/P5-P6-P12A-CONTRACT.md` §4。

- 鉴权：`X-Internal-Token`，与 `app.internal_auth` 中间件同口径（`AI_REQUIRE_INTERNAL_TOKEN=1`
  时启用；未配置 token 时 fail-closed 503，不匹配 401）。中间件已经拦一次，这里再判一次，
  保证 router 被单独挂到别的 app 时同样 fail-closed。
- `POST /pdf`：body `{task_id,title,markdown}` → `application/pdf`；
  markdown 为空 400，渲染异常 503 `{"code":"PDF_UNAVAILABLE"}`（**绝不返回空文件**）。
- `POST /compose`：body = compose_report 的 data，返回九段结果 JSON（后端/测试复用）。
"""
from __future__ import annotations

import hmac
import logging
import os
import re
from typing import Any

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel

from app.report.nine_sections import compose_report
from app.report.pdf import render_pdf

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/internal/v1/report", tags=["report-internal"])

_SAFE_ID_RE = re.compile(r"[^A-Za-z0-9_-]+")


class ReportPdfRequest(BaseModel):
    task_id: str = ""
    title: str = "AIAS 报告"
    markdown: str = ""


def _require_internal_token(request: Request) -> None:
    """与 `app/internal_auth.py` 的中间件判定完全一致（见模块 docstring）。"""
    from app.internal_auth import auth_enabled

    if not auth_enabled():
        return
    expected = os.getenv("INTERNAL_API_TOKEN", "")
    if not expected:
        raise HTTPException(status_code=503, detail="INTERNAL_TOKEN_NOT_CONFIGURED")
    got = request.headers.get("x-internal-token", "")
    if not hmac.compare_digest(got.encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="unauthorized")


def _safe_filename(task_id: str) -> str:
    """文件名只保留 [A-Za-z0-9_-]，顺带挡掉 header 注入。"""
    cleaned = _SAFE_ID_RE.sub("", task_id or "")
    return f"report-{cleaned or 'unknown'}.pdf"


@router.post("/pdf")
async def report_pdf(request: Request, body: ReportPdfRequest) -> Response:
    _require_internal_token(request)
    markdown = (body.markdown or "").strip()
    if not markdown:
        raise HTTPException(status_code=400, detail="markdown 不能为空")
    filename = _safe_filename(body.task_id)
    try:
        # WeasyPrint 是同步阻塞调用（pango 排版），放到线程池，别堵事件循环
        pdf_bytes = await run_in_threadpool(render_pdf, body.title or "AIAS 报告", body.markdown)
    except Exception as exc:  # noqa: BLE001 渲染失败统一 503，绝不返回空文件
        logger.exception("report pdf render failed task_id=%s", body.task_id)
        return JSONResponse(
            status_code=503,
            content={"code": "PDF_UNAVAILABLE", "message": str(exc)[:300]},
        )
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="{filename}"',
            "Content-Length": str(len(pdf_bytes)),
        },
    )


@router.post("/compose")
async def report_compose(
    request: Request,
    data: dict[str, Any] = Body(default_factory=dict),
) -> dict[str, Any]:
    _require_internal_token(request)
    return compose_report(data or {})
