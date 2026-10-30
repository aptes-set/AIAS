"""CTF flag hunter.

The planner is vulnerability-oriented; when the user explicitly asks for a flag
we must also run a deterministic, low-cost artifact sweep.  It probes common flag
and source-disclosure locations, scans bodies/headers for flag patterns, and
records every probe so the report can say what was tried even when nothing is
found.
"""
from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urljoin

FLAG_RE = re.compile(
    r"(?i)\b(?:flag|ctf|sctf|dasctf|nssctf|hgame|moectf|buu|iscc)\{[^}\r\n]{1,200}\}"
)
DEFAULT_PATHS = [
    "/",
    "/robots.txt",
    "/flag",
    "/flag.txt",
    "/flag.php",
    "/FLAG",
    "/.git/config",
    "/www.zip",
    "/backup.zip",
    "/sitemap.xml",
    "/index.php~",
    "/.DS_Store",
]


def _wants_flag(hint: str) -> bool:
    low = (hint or "").lower()
    return any(k in low for k in ("flag", "ctf", "夺旗", "拿flag", "找flag", "靶场"))


def _extract(text: str) -> str | None:
    if not text:
        return None
    m = FLAG_RE.search(text)
    return m.group(0) if m else None


async def hunt_flag(
    base_url: str,
    execute_tool,
    *,
    user_id: int,
    task_id: str,
    hint: str = "",
    event_bus: Any = None,
    max_requests: int = 12,
) -> dict:
    """Probe common flag locations; return {found, flag, probes, artifacts}."""
    if not _wants_flag(hint):
        return {"found": False, "flag": None, "probes": [], "skipped": "hint 未要求 flag"}

    base = base_url if base_url.endswith("/") else base_url + "/"
    probes: list[dict] = []
    artifacts: list[str] = []
    found = None

    def emit(payload: dict) -> None:
        if event_bus is not None:
            try:
                event_bus.emit(payload)
            except Exception:  # noqa: BLE001
                pass

    emit({
        "type": "thinking",
        "agent": "flag_hunter",
        "phase": "plan",
        "content": f"用户要求找 flag：将探测 {len(DEFAULT_PATHS[:max_requests])} 个常见位置（flag/源码/备份/robots）",
    })

    for path in DEFAULT_PATHS[:max_requests]:
        url = urljoin(base, path.lstrip("/"))
        try:
            result = await execute_tool(
                "http_request",
                {"method": "GET", "url": url, "label": f"flag-hunt:{path}",
                 "followRedirects": True, "timeout": 8},
                user_id=user_id,
                task_id=task_id,
            )
        except Exception as exc:  # noqa: BLE001
            result = {"error": f"{type(exc).__name__}: {exc}"}

        body = ""
        headers = ""
        status = None
        error = None
        if isinstance(result, dict):
            status = result.get("status")
            error = result.get("error")
            body = result.get("body") or result.get("body_preview") or ""
            headers = json.dumps(result.get("headers") or {}, ensure_ascii=False)
        text = f"{body}\n{headers}"
        hit = _extract(text)
        probes.append({
            "path": path,
            "status": status,
            "error": error,
            "body_len": len(str(body)),
            "hit": bool(hit),
        })
        emit({
            "type": "thinking",
            "agent": "flag_hunter",
            "phase": "probe",
            "content": (
                f"探测 {path} -> status={status} len={len(str(body))}"
                + (f"；命中 {hit}" if hit else "")
                + (f"；错误 {error}" if error else "")
            ),
            "path": path,
        })
        if hit:
            found = hit
            artifacts.append(f"{path}: {hit}")
            emit({"type": "objective_hit", "kind": "flag", "value": hit,
                  "path": path, "url": url})
            break

    if not found:
        emit({
            "type": "thinking",
            "agent": "flag_hunter",
            "phase": "verdict",
            "content": f"已探测 {len(probes)} 个常见位置，未发现 flag 模式；继续按漏洞假设验证",
        })

    return {
        "found": bool(found),
        "flag": found,
        "probes": probes,
        "artifacts": artifacts,
        "checked": len(probes),
    }
