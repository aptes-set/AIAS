#!/usr/bin/env python3
"""A7-5 手工验收：四个新实现器的 probe/control 三元组（走内核工具）。

运行（容器内）：
    docker exec -w /app -e PYTHONPATH=/app sentinel-ai python tests/manual_realizers.py
"""
from __future__ import annotations

import asyncio
import json

from app.agent.executor import execute_tool
from app.planner.autoplan import _matched
from app.planner.realize import realize
from app.security.egress import clear_task_targets, set_task_targets

BASE = "http://sx-lab-web:8080"
TASK = "manual-realizers"

CASES = ("ssrf.fetch", "ssti.eval", "deser.php", "deser.java", "pivot.blackbox")


async def call(name: str, args: dict) -> dict:
    return await execute_tool(name, args, user_id=1, task_id=TASK)


async def main() -> int:
    failures = 0
    total = 0
    # 与真实任务一致：把靶场登记为当前任务目标，否则 EgressPolicy 会把内部服务名拦掉
    token = set_task_targets([BASE])
    try:
        for primitive in CASES:
            plan = realize(primitive, [], BASE)
            if plan is None:
                print(json.dumps({"primitive": primitive, "ok": False, "error": "no realizer"}))
                failures += 1
                continue
            probe = await call(plan.tool, plan.args)
            control = await call(plan.tool, plan.control_args)
            probe_ok = _matched(plan.signal, probe)
            control_ok = _matched(plan.signal, control)
            ok = probe_ok and not control_ok
            total += 1
            failures += 0 if ok else 1
            print(json.dumps({
                "primitive": primitive, "ok": ok,
                "probe_matched": probe_ok, "control_matched": control_ok,
                "signal": plan.signal,
                "probe_body": str((probe or {}).get("body", ""))[:120],
                "control_body": str((control or {}).get("body", ""))[:120],
            }, ensure_ascii=False))
    finally:
        clear_task_targets(token)
    print(json.dumps({"total": total, "failures": failures}))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
