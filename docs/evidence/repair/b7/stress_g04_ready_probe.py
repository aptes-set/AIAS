"""N-31 复现/回归脚本：并发压测 test_graphql_non_json_endpoint_is_explained。

用法（在 ai-platform 目录下）：
    python ..\docs\evidence\repair\b7\stress_g04_ready_probe.py 4 120

每个 worker 在自己的线程里跑一个独立事件循环，串行重复该用例 N 次；
四条线程并发，模拟 G-04 全量跑时的负载。任何一次 ReadError / 断言失败都会被计为
失败并用 repr 打出来 —— 退出码非 0 即视为"抖动仍在"。
"""
from __future__ import annotations

import asyncio
import importlib.util
import sys
import threading
from pathlib import Path

WORKERS = int(sys.argv[1]) if len(sys.argv) > 1 else 4
PER_WORKER = int(sys.argv[2]) if len(sys.argv) > 2 else 120

REPO = Path(__file__).resolve().parents[4]
TESTS = REPO / "ai-platform" / "tests"
# 第三个参数可以指向任意版本的被测文件（用来对比"改前 HEAD 版本"是否仍抖动）
TARGET = Path(sys.argv[3]).resolve() if len(sys.argv) > 3 else TESTS / "test_authz_tools.py"
AI_PLATFORM = REPO / "ai-platform"
if str(AI_PLATFORM) not in sys.path:
    sys.path.insert(0, str(AI_PLATFORM))


def load_module():
    # conftest.py 在导入 app 之前摆好环境（ALLOW_INTERNAL_TARGETS 等），
    # 不走 pytest 时必须自己先执行一遍，否则判定会变成"内网目标被拒"而不是"不是 JSON"。
    conftest_path = TESTS / "conftest.py"
    conf_spec = importlib.util.spec_from_file_location("stress_conftest", conftest_path)
    conf = importlib.util.module_from_spec(conf_spec)
    assert conf_spec.loader is not None
    conf_spec.loader.exec_module(conf)

    spec = importlib.util.spec_from_file_location("authz_under_stress", TARGET)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


failures: list[str] = []
lock = threading.Lock()


def run_worker(module, index: int) -> None:
    for attempt in range(PER_WORKER):
        try:
            asyncio.run(module.test_graphql_non_json_endpoint_is_explained())
        except BaseException as exc:  # noqa: BLE001 压测只关心"有没有抖"
            with lock:
                failures.append(f"worker={index} attempt={attempt} {type(exc).__name__}: {exc}")


def main() -> int:
    module = load_module()
    threads = [threading.Thread(target=run_worker, args=(module, i)) for i in range(WORKERS)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    total = WORKERS * PER_WORKER
    print(f"runs={total} workers={WORKERS} per_worker={PER_WORKER} failures={len(failures)}")
    for line in failures[:10]:
        print("  FAIL " + line)
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
