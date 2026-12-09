"""2A/T1 现场取证（在 aias-ai 容器内执行）：熔断 → 建前置 → 自动 re-arm。

为什么在容器里跑：真实工具（executor + kernel + backend）都在这个进程里；
从宿主另写一份"模拟 invalid_args"就变成自证，不能说明产品行为。

链路（每一步都是真 runtime.step，只把"模型"换成固定决策的桩 reasoner）：
  1..3  pivot_exec 空参 → 真 executor 的 schema 校验 → invalid_args ×3 → 熔断
  4     pivot_open（真 auth_session + 真 scope 校验）→ 拿到 channel_id → circuit_rearm
  5     pivot_exec（真 channel + 真入口代理）→ 必须重新可用且真能打通

用法：
    docker exec -w /app -e PYTHONPATH=/app -e ALLOW_INTERNAL_TARGETS=1 \
        aias-ai python scripts/e2e/_batch2a_circuit.py \
        --task-id <uuid> --user-id 1 --session-id <auth_session_id> \
        --entry-url http://lab-l2-edge:18200/proxy \
        --target-url http://lab-l2-app-internal:18201 --inner-path /internal/flag
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Any

from app.runtime.client import TaskRuntimeClient
from app.runtime.executor import Executor
from app.runtime.models import DecisionFrame
from app.runtime.service import ReasoningRuntime
from app.runtime.tool_router import ToolRouter


class Recorder:
    """固定决策 + 记录每一步 runtime 交给模型的 disabled_tools 投影。"""

    last_usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}

    def __init__(self, task_id: str) -> None:
        self.task_id = task_id
        self.seen: list[dict[str, Any]] = []

    async def decide(self, context):
        self.seen.append({
            "step_index": len(self.seen) + 1,
            "disabled_tools": [dict(item) for item in (context.disabled_tools or [])],
        })
        return DecisionFrame(
            task_id=self.task_id,
            current_hypothesis="H1",
            claim="pivot 需要 channel，先建 channel 再用",
            required_capability="network.pivot",
            next_action="打开内网通道并读取内网接口",
            expected_result="channel_id 可用",
            risk="medium",
        )


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--user-id", type=int, default=0)
    parser.add_argument("--session-id", default="")
    parser.add_argument("--entry-url", default="http://lab-l2-edge:18200/proxy")
    parser.add_argument("--target-url", default="http://lab-l2-app-internal:18201")
    parser.add_argument("--inner-path", default="/internal/flag")
    parser.add_argument("--attempts", type=int, default=3)
    args = parser.parse_args()

    client = TaskRuntimeClient()
    reasoner = Recorder(args.task_id)
    runtime = ReasoningRuntime(
        reasoner=reasoner,
        router=ToolRouter(),
        executor=Executor(user_id=args.user_id),
        client=client,
    )

    steps: list[dict[str, Any]] = []

    async def run(tool: str, tool_args: dict[str, Any]) -> dict[str, Any]:
        try:
            result = await runtime.step(args.task_id, tool_name=tool, tool_args=tool_args)
        except Exception as exc:  # noqa: BLE001 单步异常要带出来，不能静默
            steps.append({"tool": tool, "exception": f"{type(exc).__name__}: {exc}"})
            return {"error": f"{type(exc).__name__}: {exc}"}
        observation = result.get("observation") or {}
        steps.append({
            "tool": tool,
            "ok": observation.get("ok"),
            "error": observation.get("error"),
            "summary": str(observation.get("summary") or "")[:180],
            "channel_id": (observation.get("data") or {}).get("channel_id")
                          or (observation.get("data") or {}).get("channelId"),
            "routed": [item.get("name") for item in (result.get("routed") or [])][:8],
            "filtered": [item for item in (result.get("filtered_reasons") or [])
                         if item.get("tool") in ("pivot_exec", "pivot_close", "pivot_open")],
            "hint": str(observation.get("hint") or "")[:120],
        })
        return result

    # 1..3：空参 → invalid_args
    for _ in range(args.attempts):
        await run("pivot_exec", {})

    context_after_trip = (await client.get_context(args.task_id)).get("context") or {}
    events_after_trip = (await client.get_events(args.task_id, 0)).get("events") or []

    # 4：建 channel（真 auth_session + 真 scope）
    opened = await run("pivot_open", {
        "session_id": args.session_id,
        "entry_url": args.entry_url,
        "target": args.target_url,
        "param": "url",
        "ttl_seconds": 300,
        "label": "t1-rearm",
    })
    channel_id = str((opened.get("observation") or {}).get("data", {}).get("channel_id")
                     or (opened.get("observation") or {}).get("data", {}).get("channelId") or "")
    events_after_open = (await client.get_events(args.task_id, 0)).get("events") or []
    context_after_open = (await client.get_context(args.task_id)).get("context") or {}

    # 5：pivot_exec 必须重新可用（并且真能打通内网）
    executed = await run("pivot_exec", {"channel_id": channel_id, "path": args.inner_path})

    events = (await client.get_events(args.task_id, 0)).get("events") or []

    def _payload(event: dict[str, Any]) -> dict[str, Any]:
        raw = event.get("payload")
        if isinstance(raw, dict):
            return raw
        if isinstance(raw, str):
            try:
                parsed = json.loads(raw)
                return parsed if isinstance(parsed, dict) else {}
            except json.JSONDecodeError:
                return {}
        return {}

    rearm = [_payload(e) for e in events if e.get("type") == "circuit_rearm"]
    disabled_events = [_payload(e) for e in events
                       if e.get("type") == "tool_disabled_for_task"]

    def _count(evts, name):
        return len([e for e in evts if e.get("type") == name])

    print(json.dumps({
        "task_id": args.task_id,
        "steps": steps,
        "channel_id": channel_id,
        "disabled_tools_after_trip": context_after_trip.get("disabled_tools"),
        "disabled_detail_after_trip": context_after_trip.get("disabled_tools_detail"),
        "disabled_tools_after_open": context_after_open.get("disabled_tools"),
        "streak_after_open": context_after_open.get("invalid_args_streak"),
        "circuit_rearm_events": rearm,
        "tool_disabled_for_task": disabled_events,
        "event_counts": {
            "invalid_args": _count(events, "invalid_args"),
            "tool_disabled_for_task": _count(events, "tool_disabled_for_task"),
            "circuit_rearm": _count(events, "circuit_rearm"),
            "tool_route": _count(events, "tool_route"),
        },
        "reasoner_seen": reasoner.seen,
        "pivot_exec_step_ok": (executed.get("observation") or {}).get("ok"),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()) or 0)
