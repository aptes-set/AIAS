"""④ 在"自主模式"下的复核：对 A/B 六次 auto 任务的 compiled_args 做来源分类。

规则（与用户口径一致）：
  · from_user_instruction：url（或其 path）逐字出现在 user_instruction 里
  · from_decision_frame：source ∈ {from_hint, from_next_action}，且不在 user_instruction 里
  · from_other：以上都不成立（例如只有 from_observation/from_target）
  · ④ 的可追溯性 = 存在 url 满足：source != from_target 且 url/path 出现在同一步 next_action

auto 模式的 user_instruction 为空 → from_user_instruction 必然为 0，
因此这里的 from_hint 全部算模型自产出（DecisionFrame）。
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
from typing import Any

import httpx

BACKEND = os.getenv("BACKEND_URL", "http://aias-backend:8080").rstrip("/")
INTERNAL = os.getenv("INTERNAL_API_TOKEN", "local_internal_token_abc")


def payload_of(event: dict[str, Any]) -> dict[str, Any]:
    payload = event.get("payload")
    if isinstance(payload, str):
        try:
            return json.loads(payload)
        except ValueError:
            return {}
    return payload if isinstance(payload, dict) else {}


def endpoint_of(url: str) -> str:
    return re.sub(r"^https?://[^/]+", "", str(url or "")).split("?")[0] or "/"


async def events(task_id: str) -> list[dict[str, Any]]:
    async with httpx.AsyncClient(timeout=30, trust_env=False) as client:
        body = (await client.get(f"{BACKEND}/api/internal/v1/tasks/{task_id}/events?since=0",
                                 headers={"X-Internal-Token": INTERNAL})).json() or {}
        return list((body.get("data") or body).get("events") or [])


async def main(task_ids: list[str]) -> int:
    summary: dict[str, Any] = {}
    for tag, task_id in enumerate(task_ids, 1):
        rows = await events(task_id)
        dist: dict[str, int] = {}
        trace_hits = []
        for event in rows:
            if event.get("type") != "compiled_args":
                continue
            payload = payload_of(event)
            args = payload.get("args") or {}
            sources = payload.get("sources") or {}
            action = str(payload.get("next_action") or "")
            url = str(args.get("url") or "")
            for source in sources.values():
                dist[source] = dist.get(source, 0) + 1
            if not url:
                continue
            source = str(sources.get("url") or "")
            path = endpoint_of(url)
            if source in ("from_hint", "from_next_action") and (url in action or path in action):
                trace_hits.append({"url": url, "source": source, "path": path})
        summary[f"task{tag}"] = {
            "task_id": task_id,
            "sources": dist,
            "trace_hits": trace_hits,
            "trace_urls": sorted({h["url"] for h in trace_hits}),
        }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    total_hits = sum(len(v["trace_hits"]) for v in summary.values())
    distinct = {h["url"] for v in summary.values() for h in v["trace_hits"]}
    print(f"\n④（自主模式）命中 compiled_args 条数 = {total_hits}，去重 url = {len(distinct)}")
    for url in sorted(distinct):
        print("   ", url)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
