"""CP-5 Web 分支规划器（确定性，不依赖 LLM）。

信号 → family（upload / lfi / deser）→ 具体验证分支（带 payload 与 judge 规格）。
安全边界见各子模块：上传默认只投标记文件、LFI 只读系统只读文件、
反序列化只投 benign/畸形小负载。
"""
from __future__ import annotations

import re
from typing import Any, Optional

from app.agents.branches import Branch, new_branch
from app.agents.mechanism_library import rule_context_for
from app.agents.web import deserialization as deser
from app.agents.web import lfi as lfi_mod
from app.agents.web import upload as upload_mod

FAMILY_BY_PATTERN = {
    "file-upload": "upload",
    "path-traversal": "lfi",
    "lfi": "lfi",
    "deserialization": "deser",
}

FAMILIES = ("upload", "lfi", "deser")

_URL_RE = re.compile(r"https?://[^\s\"'<>\])]+")


def family_for(signal: str) -> Optional[str]:
    if not isinstance(signal, str) or not signal.strip():
        return None
    ctx = rule_context_for(signal)
    if ctx.get("matched"):
        fam = FAMILY_BY_PATTERN.get(str(ctx.get("pattern_id")))
        if fam:
            return fam

    low = signal.lower()
    if ("multipart" in low or "enctype" in low or "upload" in low
            or "文件上传" in low or "webshell" in low):
        return "upload"
    if deser.detect(signal):
        return "deser"
    if any(k in low for k in ("../", "..\\", "etc/passwd", "win.ini", "php://filter",
                              "path traversal", "目录穿越", "文件包含", "lfi")):
        return "lfi"
    if re.search(r"[?&](file|filename|path|page|include|template|download|doc|load)=", low):
        return "lfi"
    return None


def _summary(planned: dict[str, Any]) -> dict[str, Any]:
    branches = planned.get("branches") or []
    return {
        "ok": bool(planned.get("ok")),
        "family": planned.get("family"),
        "reason": planned.get("reason"),
        "branches": [b.to_dict() if isinstance(b, Branch) else dict(b) for b in branches],
        "count": len(branches),
        "details": {k: v for k, v in planned.items()
                    if k not in ("branches", "ok", "family", "reason")},
    }


def plan(
    signal: str,
    *,
    family: Optional[str] = None,
    max_branches: int = 3,
    url: Optional[str] = None,
    param: Optional[str] = None,
    os_name: str = "auto",
    php: Optional[bool] = None,
    upload_url: Optional[str] = None,
    field_name: Optional[str] = None,
    marker: Optional[str] = None,
    landing_template: Optional[str] = None,
    mode: str = "stored",
    deser_format: Optional[str] = None,
    method: str = "GET",
    inject: Optional[str] = None,
) -> dict[str, Any]:
    fam = family or family_for(signal)
    if fam not in FAMILIES:
        return {"ok": False, "family": None,
                "reason": "信号未命中 文件上传/LFI/反序列化 任一机制", "branches": []}

    if fam == "upload":
        return upload_mod.plan(
            signal, upload_url=upload_url or url, file_field=field_name,
            marker=marker, landing_template=landing_template, mode=mode,
            max_branches=max_branches,
        )
    if fam == "lfi":
        return lfi_mod.plan(signal, url=url, param=param, os_name=os_name,
                            php=php, max_branches=max_branches,
                            inject=inject, method=method)
    return deser.plan(signal, url=url, param=param, fmt=deser_format,
                      method=method, max_branches=max_branches)


def plan_summary(planned: dict[str, Any]) -> dict[str, Any]:
    return _summary(planned)
