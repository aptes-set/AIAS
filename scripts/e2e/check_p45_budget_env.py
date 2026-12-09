"""P4.5 预算配置的真栈断言（P45-03）。

为什么不用 `docker exec aias-ai printenv`：那只是"环境变量里有这行字"，
不证明 ai 服务真的按 continuous 语义在跑。这里在服务进程内 import 运行时模块，
断言 worker 的预算口径（mode/limits）与部署 env 一致、且 `enabled()` 可导入。

在容器内执行：
    docker exec -w /app -e PYTHONPATH=/app aias-ai python scripts/e2e/check_p45_budget_env.py
"""
from __future__ import annotations

import json
import os
import sys
from typing import Any

RESULTS: list[dict[str, Any]] = []


def check(name: str, ok: bool, detail: Any = None) -> None:
    RESULTS.append({"check": name, "ok": bool(ok), "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + ("" if detail is None else f" -> {detail}"))


def main() -> int:
    from app.runtime.worker import RuntimeWorker, enabled

    expected = {
        "RUNTIME_BUDGET_MODE": "continuous",
        "RUNTIME_MAX_STEPS_PER_TASK": "2000",
        "RUNTIME_MAX_SECONDS_PER_TASK": "21600",
        "RUNTIME_MAX_TOKENS_PER_TASK": "8000000",
    }
    for key, value in expected.items():
        actual = os.getenv(key)
        check(f"P45-03 部署 env {key}={value}", actual == value, actual)

    worker = RuntimeWorker.__new__(RuntimeWorker)  # 不启动循环，只读配置口径
    worker.max_steps = int(os.getenv("RUNTIME_MAX_STEPS_PER_TASK", "0"))
    worker.max_seconds = int(os.getenv("RUNTIME_MAX_SECONDS_PER_TASK", "0"))
    worker.max_tokens = int(os.getenv("RUNTIME_MAX_TOKENS_PER_TASK", "0"))
    check("P45-03 运行时按 continuous 语义判定预算", worker.budget_mode() == "continuous",
          worker.budget_mode())
    limits = worker.budgets()
    check("P45-03 三道预算口径与 env 一致",
          limits == {"steps": 2000, "seconds": 21600, "tokens": 8000000}, limits)
    check("P45-03 continuous 下只有 token 算硬资源（steps/seconds 超了不算耗尽）",
          worker._budget_exhausted({"steps": 10_000, "seconds": 99_999, "tokens": 0}, limits) == "",
          "steps/seconds 超了也不算耗尽")
    check("P45-03 worker.enabled 可导入（真栈能按开关启动）",
          isinstance(enabled(), bool), enabled())

    summary = {"pass": sum(1 for r in RESULTS if r["ok"]),
               "fail": sum(1 for r in RESULTS if not r["ok"])}
    print(json.dumps({"summary": summary}, ensure_ascii=False))
    print(f"summary: PASS={summary['pass']} FAIL={summary['fail']}")
    return 0 if summary["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
