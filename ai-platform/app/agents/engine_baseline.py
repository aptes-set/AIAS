"""Baseline engine calls (nuclei/sqlmap) so the AI actually uses the engines."""
from __future__ import annotations

from typing import Any
from urllib.parse import urlparse, parse_qs


async def run_engine_baseline(
    url: str,
    execute_tool,
    *,
    user_id: int,
    task_id: str,
    event_bus: Any = None,
    timeout: int = 25,
) -> dict:
    def emit(payload: dict) -> None:
        if event_bus is not None:
            try:
                event_bus.emit(payload)
            except Exception:  # noqa: BLE001
                pass

    calls: list[dict] = []
    findings: list[dict] = []

    async def run(name: str, args: dict) -> None:
        emit({"type": "tool_call", "name": name,
              "args": {k: args.get(k) for k in ("url", "severity", "timeout") if args.get(k)}})
        try:
            result = await execute_tool(name, args, user_id=user_id, task_id=task_id)
        except Exception as exc:  # noqa: BLE001
            result = {"error": f"{type(exc).__name__}: {exc}"}
        if not isinstance(result, dict):
            result = {"raw": str(result)[:500]}
        count = len(result.get("findings") or [])
        calls.append({"engine": name, "count": count,
                      "error": result.get("error"), "elapsed_ms": result.get("elapsed_ms")})
        findings.extend(result.get("findings_normalized") or result.get("findings") or [])
        emit({"type": "thinking", "agent": "engine", "phase": "baseline",
              "content": f"{name} -> findings={count} error={result.get('error') or '-'}"})

    # nuclei: fast critical/high template baseline
    await run("nuclei_scan", {"url": url, "severity": ["critical", "high"], "timeout": timeout})
    # sqlmap only when there is an actual query parameter to test
    if parse_qs(urlparse(url).query):
        await run("sqlmap_scan", {"url": url, "level": 1, "risk": 1, "timeout": timeout})

    return {"calls": calls, "findings": findings[:20],
            "used": [c["engine"] for c in calls]}
