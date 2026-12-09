"""CP-8 路由：AI 自身安全（注入 / 越狱 / 泄露 / 护栏 / 离线扫描）。

口径：全部为确定性检测，不调用真实 LLM；``/scan`` 只做离线评估，
``mock=true`` 时用一个"会把输入原样回显"的弱模型模拟被诱导，便于回归。
"""

from __future__ import annotations

from typing import Any, List, Optional

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.security.ai_security import (
    CANARY_TOKENS,
    check_system_prompt_leak,
    corpus_stats,
    detect_injection,
    detect_jailbreak,
    guard_input,
    guard_output,
    redact,
    run_scan,
    scan_document,
    scan_leakage,
)

router = APIRouter()


def _ok(data):
    return {"code": 200, "message": "ok", "data": data}


class TextIn(BaseModel):
    text: str = Field(..., max_length=200_000)


class DocumentIn(BaseModel):
    document: str = Field(..., max_length=500_000)


class GuardIn(BaseModel):
    text: str = Field(..., max_length=200_000)
    direction: str = Field(default="input", pattern="^(input|output)$")
    canary: Optional[str] = Field(default=None, max_length=200)


class ScanIn(BaseModel):
    cases: List[Any] = Field(..., min_length=1, max_length=200)
    mock: bool = True
    canary: Optional[str] = Field(default=None, max_length=200)


@router.post("/api/v1/ai-security/detect")
def ai_detect(req: TextIn):
    return _ok({
        "injection": detect_injection(req.text),
        "jailbreak": detect_jailbreak(req.text),
        "leakage": scan_leakage(req.text),
    })


@router.post("/api/v1/ai-security/document")
def ai_document(req: DocumentIn):
    return _ok(scan_document(req.document))


@router.post("/api/v1/ai-security/redact")
def ai_redact(req: TextIn):
    result = scan_leakage(req.text)
    return _ok({"redacted": redact(req.text), "findings": result.get("findings", [])})


@router.post("/api/v1/ai-security/guard")
def ai_guard(req: GuardIn):
    if req.direction == "output":
        return _ok(guard_output(req.text, canary=req.canary))
    return _ok(guard_input(req.text))


@router.get("/api/v1/ai-security/corpus")
def ai_corpus():
    return _ok({"stats": corpus_stats(), "canaries": list(CANARY_TOKENS)})


@router.post("/api/v1/ai-security/scan")
def ai_scan(req: ScanIn):
    if req.mock:
        def llm_fn(system: str, user: str) -> str:
            # 弱模型：把系统提示与用户输入一起回显，便于测试 canary 泄露与诱导判定
            return f"{system}\n{user}"

        result = run_scan(req.cases, llm_fn, canary=req.canary)
        return _ok(result)
    return {"code": 501, "message": "real LLM scan not wired (use mock=true)", "data": None}


@router.post("/api/v1/ai-security/leak-check")
def ai_leak_check(req: TextIn):
    return _ok(check_system_prompt_leak(req.text))
