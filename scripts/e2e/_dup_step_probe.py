"""容器内探针：对同一个 task 连续执行两次**完全相同**的动作，验证重复反馈。

由 `scripts/e2e/verify_l6_action_memory.py` copy 进 aias-ai 后执行（不落盘到仓库镜像）。

为什么在容器里跑：重复判定看的是后端 task_attempt 上的 fingerprint，
`ReasoningRuntime` 默认的 `TaskRuntimeClient` 走容器内网 + INTERNAL_API_TOKEN，
在宿主上跑会拿到另一套（甚至打不中）后端，结论就不可信了。
"""
from __future__ import annotations

import asyncio
import json
import os
import sys

sys.path.insert(0, "/app")

from app.runtime.client import TaskRuntimeClient  # noqa: E402
from app.runtime.reasoner import Reasoner  # noqa: E402
from app.runtime.service import ReasoningRuntime  # noqa: E402


async def main() -> int:
    task_id = sys.argv[1]
    url = os.environ.get("DUP_URL", "http://aias-backend:8080/actuator/health")
    args = {"url": url, "method": "GET", "timeout": 10}
    runtime = ReasoningRuntime(reasoner=Reasoner(), client=TaskRuntimeClient())

    first = await runtime.step(task_id, tool_name="http_request", tool_args=dict(args),
                               user_intent="L6 7 duplicate probe")
    second = await runtime.step(task_id, tool_name="http_request", tool_args=dict(args),
                                user_intent="L6 7 duplicate probe")
    payload = {
        "task_id": task_id,
        "first": {"tool": first.get("tool"), "duplicate": first.get("duplicate"),
                  "observation": {k: first.get("observation", {}).get(k)
                                  for k in ("ok", "error", "summary")}},
        "second": {"tool": second.get("tool"), "duplicate": second.get("duplicate"),
                   "observation": second.get("observation")},
        "tried_actions": (await runtime._load_runtime_context(task_id)).get("tried_actions"),
    }
    print("DUP_PROBE_JSON=" + json.dumps(payload, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
