"""N-18(BYOK) 真栈用例的**容器内半段**：在 aias-ai 里跑一次无 key 的 tick。

由 `scripts/e2e/verify_byok_nokey.py` 用 docker exec 调起：

    docker exec -w /app -e DEEPSEEK_API_KEY= ... aias-ai \
        python /app/scripts/e2e/byok_nokey_in_container.py --task-id <id>

为什么要在容器里跑：N-18 要证的是"真栈里 AI 容器看不到 key 时，任务转 waiting_user"，
而不是"宿主脚本进程看不到 key"。`docker exec -e KEY=` 只覆盖**这一个 exec 进程**的
环境变量，容器主进程的 env 不动 —— 所以还原是天然的，宿主脚本只需断言 env 指纹没变。

两个容易踩的坑：

1. `RuntimeWorker.tick()` 先看 `paused()`。宿主脚本为了不让容器主 worker 抢跑会
   touch `/tmp/runtime.pause`；如果这个 exec 进程也读到同一个路径，tick 直接 return，
   用例就假通过/假失败。所以这里把 `RUNTIME_PAUSE_FILE` 指到一个**不存在**的路径，
   让本进程继续，而主 worker 仍然让位。
2. `list_tasks` 会返回所有 planning/running 任务。不限制范围的话，本进程会把**别人**
   的任务也判成 llm_credentials_missing（真栈上有真实任务）。所以 client 只放行
   自己那一个 task_id。

输出一行 JSON（宿主解析），tick 本身不抛异常。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from typing import Any

APP_ROOT = os.getenv("AIAS_APP_ROOT", "/app")
if APP_ROOT not in sys.path:
    sys.path.insert(0, APP_ROOT)

KEY_VARS = ("DEEPSEEK_API_KEY", "OPENAI_API_KEY", "LLM_API_KEY")


def _emit(payload: dict[str, Any]) -> int:
    print(json.dumps(payload, ensure_ascii=False, default=str))
    return 0 if payload.get("ok") else 1


async def _run(task_id: str) -> dict[str, Any]:
    from app.runtime.client import TaskRuntimeClient
    from app.runtime.worker import RuntimeWorker

    class _ScopedClient(TaskRuntimeClient):
        """只让 worker 看到本用例自己的任务（别把别人的 running 任务挂起）。"""

        async def list_tasks(self, state: str, limit: int = 50):  # type: ignore[override]
            rows = await super().list_tasks(state, limit)
            return [row for row in rows if str(row.get("taskId") or "") == task_id]

    client = _ScopedClient()
    worker = RuntimeWorker(client=client, interval=0.5, max_steps=8)

    before = await client.get_task(task_id)
    state_before = str((before or {}).get("state") or "")
    started = time.time()
    try:
        await worker.tick()
        error = ""
    except Exception as exc:  # noqa: BLE001 tick 失败也要把现场带回去
        error = f"{type(exc).__name__}: {exc}"
    after = await client.get_task(task_id)
    events = await client.get_events(task_id)
    items = (events or {}).get("items") if isinstance(events, dict) else events
    items = items if isinstance(items, list) else []
    types = [str(item.get("type") or "") for item in items if isinstance(item, dict)]
    missing = [t for t in types if "llm_credentials_missing" in t]
    return {
        "ok": not error,
        "task_id": task_id,
        "state_before": state_before,
        "state_after": str((after or {}).get("state") or ""),
        "event_types_tail": types[-12:],
        "missing_events": len(missing),
        "elapsed_s": round(time.time() - started, 1),
        "error": error,
        "env_keys_present": [k for k in KEY_VARS if (os.getenv(k) or "").strip()],
        "pause_file": os.getenv("RUNTIME_PAUSE_FILE", ""),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="N-18 container-side no-key tick")
    ap.add_argument("--task-id", required=True)
    ap.add_argument("--pause-file", default="/tmp/runtime.pause.byok-n18-case",
                    help="指向一个不存在的文件：本进程继续 tick，主 worker 仍让位")
    args = ap.parse_args(argv)

    # 必须在 import/tick 之前设置：worker.paused() 每次调用都读这个环境变量。
    os.environ["RUNTIME_PAUSE_FILE"] = args.pause_file
    os.environ.setdefault("BACKEND_URL", "http://backend:8080")

    leaked = [k for k in KEY_VARS if (os.getenv(k) or "").strip()]
    if leaked:
        return _emit({"ok": False, "task_id": args.task_id,
                      "error": "exec env still carries " + ",".join(leaked),
                      "env_keys_present": leaked})
    try:
        payload = asyncio.run(_run(args.task_id))
    except Exception as exc:  # noqa: BLE001
        payload = {"ok": False, "task_id": args.task_id,
                   "error": f"{type(exc).__name__}: {exc}"}
    return _emit(payload)


if __name__ == "__main__":
    raise SystemExit(main())
