"""CP-5 Web 分支判定（纯函数，无网络）。"""
from __future__ import annotations

from typing import Any

from app.agents.web import deserialization as deser
from app.agents.web import lfi as lfi_mod
from app.agents.web import upload as upload_mod

WEB_KINDS = ("upload_accepted", "upload_stored", "upload_exec", "lfi", "deser")


def judge_web(kind: str, results: list[dict], spec: dict[str, Any] | None = None
              ) -> tuple[str, float, str]:
    spec = spec or {}
    first = results[0] if results else {}
    if kind == "upload_accepted":
        return upload_mod.judge_accepted(first)
    if kind == "upload_stored":
        landing = results[1] if len(results) > 1 else {}
        return upload_mod.judge_stored(first, landing, str(spec.get("marker") or ""))
    if kind == "upload_exec":
        landing = results[1] if len(results) > 1 else first
        return upload_mod.judge_exec(landing, str(spec.get("marker") or ""))
    if kind == "lfi":
        return lfi_mod.judge(first)
    if kind == "deser":
        return deser.judge(first, spec)
    return "uncertain", 0.2, f"未知 Web 判定类型 {kind!r}"
