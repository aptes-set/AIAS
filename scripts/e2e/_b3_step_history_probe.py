"""容器内探针：B3（N-39）跨步占位符摘要落 task_context + 重启可续。

由 `scripts/e2e/verify_b3_step_history.py` copy 进 aias-ai 后执行（不落盘到仓库镜像）。

为什么在容器里跑：`ReasoningRuntime` 默认的 `TaskRuntimeClient` 走容器内网 +
`INTERNAL_API_TOKEN`，落在**真**后端的 task_context 里；宿主上跑会拿到另一套（甚至
打不中）后端，重启续跑的结论就不可信了。

两种模式（同一个脚本，分两次 docker exec 调用）：

    fill   对同一任务连跑 5 步（每步一个不同的 URL）→ 打印 context.step_history
    resume 第 6 步传 `{{step4.url}}`：验证重启后仍能解析成第 4 步的真实 URL；
           第 7 步传 `{{step99.url}}`：验证越界引用显式报 placeholder_undefined

用法：python /tmp/_b3_step_history_probe.py <task_id> fill|resume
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

TARGET = os.environ.get("B3_TARGET", "http://aias-backend:8080/actuator/health")


def _step_payload(result: dict) -> dict:
    observation = result.get("observation") or {}
    return {
        "tool": result.get("tool"),
        "duplicate": result.get("duplicate"),
        "ok": observation.get("ok"),
        "error": observation.get("error"),
        "summary": str(observation.get("summary") or "")[:300],
        "data_url": (observation.get("data") or {}).get("url"),
        "status": (observation.get("data") or {}).get("status"),
        "placeholders_resolved": observation.get("placeholders_resolved"),
        "available": observation.get("available"),
    }


async def main() -> int:
    task_id = sys.argv[1]
    mode = (sys.argv[2] if len(sys.argv) > 2 else "fill").strip().lower()
    runtime = ReasoningRuntime(reasoner=Reasoner(), client=TaskRuntimeClient())
    out: dict = {"task_id": task_id, "mode": mode, "steps": []}

    if mode == "fill":
        for index in range(1, 6):
            url = f"{TARGET}?b3={index}"
            result = await runtime.step(
                task_id, tool_name="http_request",
                tool_args={"url": url, "method": "GET", "timeout": 10},
                user_intent="B3 step_history fill probe",
            )
            entry = _step_payload(result)
            entry["requested_url"] = url
            out["steps"].append(entry)
    elif mode == "resume":
        # 第 6 步：显式引用第 4 步的 url（重启后内存缓存已空，只能靠落盘摘要）
        result = await runtime.step(
            task_id, tool_name="http_request",
            tool_args={"url": "{{step4.url}}", "method": "GET", "timeout": 10},
            user_intent="B3 restart-resume probe",
        )
        out["steps"].append(_step_payload(result))
        # 第 7 步：越界引用（历史里根本没有第 99 步）→ 必须显式报错，不许给错值/空串
        overflow = await runtime.step(
            task_id, tool_name="http_request",
            tool_args={"url": "{{step99.url}}", "method": "GET", "timeout": 10},
            user_intent="B3 overflow probe",
        )
        out["steps"].append(_step_payload(overflow))
    else:
        print(f"unknown mode {mode!r}", file=sys.stderr)
        return 2

    context = await runtime._load_runtime_context(task_id)
    out["step_history"] = context.get("step_history")
    out["step_history_steps"] = [item.get("step") for item in (context.get("step_history") or [])]
    out["tried_actions_count"] = len(context.get("tried_actions") or [])
    out["context_keys"] = sorted(context.keys())
    print("B3_PROBE_JSON=" + json.dumps(out, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
