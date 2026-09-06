"""AI 中台并发性能测试（模块七，asyncio + httpx 实现，无需 locust 依赖）。

验证目标：100 并发下 /health、/api/v1/search、/api/v1/analyze-js 保持可用。

用法（在 ai-platform 目录）：
    python scripts/perf_test.py                                  # 默认 100 并发 / 200 请求
    python scripts/perf_test.py --concurrency 50 --requests 100
    python scripts/perf_test.py --scenario analyze-js            # 仅压分析接口

输出：QPS、P50/P95/P99 延迟、成功率。退出码：成功率 < 99% 时为 1。
"""
from __future__ import annotations

import argparse
import asyncio
import statistics
import sys
import time

import httpx

IDOR_SNIPPET = (
    "async function loadOrder(orderId) { "
    "return fetch(`/api/v1/orders/${orderId}`).then(r => r.json()); }"
)
CRYPTO_SNIPPET = (
    "const key = CryptoJS.enc.Utf8.parse('0123456789abcdef');"
    "CryptoJS.AES.encrypt(data, key, { iv: CryptoJS.enc.Hex.parse('0011223344556677') });"
)


async def hit(client: httpx.AsyncClient, path: str, payload: dict | None, latencies: list[float], errors: list[str]) -> None:
    started = time.perf_counter()
    try:
        if payload is None:
            resp = await client.get(path)
        else:
            resp = await client.post(path, json=payload)
        # HTTP 层成功即计入；4xx/5xx 记为错误
        if resp.status_code >= 400:
            errors.append(f"{path} -> {resp.status_code}")
    except Exception as exc:  # 连接失败/超时
        errors.append(f"{path} -> {type(exc).__name__}: {exc}")
    finally:
        latencies.append(time.perf_counter() - started)


async def run_scenario(base_url: str, concurrency: int, total: int, path: str, payload: dict | None) -> dict:
    latencies: list[float] = []
    errors: list[str] = []
    timeout = httpx.Timeout(connect=5.0, read=90.0, write=10.0, pool=5.0)
    async with httpx.AsyncClient(base_url=base_url, timeout=timeout) as client:
        queue: asyncio.Queue = asyncio.Queue(maxsize=concurrency * 2)  # 轻微背压，避免瞬时打开过多连接

        async def worker() -> None:
            # 标准生产者-消费者：queue.join() 等待全部任务完成
            while True:
                await queue.get()
                try:
                    await hit(client, path, payload, latencies, errors)
                finally:
                    queue.task_done()

        workers = [asyncio.create_task(worker()) for _ in range(min(concurrency, total))]

        started = time.perf_counter()
        for _ in range(total):
            await queue.put(None)
        await queue.join()
        elapsed = time.perf_counter() - started

        for w in workers:
            w.cancel()

    lat_ms = sorted(l * 1000 for l in latencies)

    def pct(p: float) -> float:
        return lat_ms[min(int(len(lat_ms) * p), len(lat_ms) - 1)] if lat_ms else 0.0

    success = len(lat_ms) - len(errors)
    return {
        "path": path,
        "total": total,
        "concurrency": concurrency,
        "elapsed_s": round(elapsed, 2),
        "qps": round(success / elapsed, 1) if elapsed > 0 else 0.0,
        "p50_ms": round(pct(0.50)),
        "p95_ms": round(pct(0.95)),
        "p99_ms": round(pct(0.99)),
        "success": success,
        "success_rate": round(success / len(lat_ms) * 100, 2) if lat_ms else 0.0,
        "errors": errors[:5],
    }


async def main_async(args: argparse.Namespace) -> int:
    scenarios: list[tuple[str, dict | None]] = [
        ("/health", None),
        ("/api/v1/search", {"query": "SQL 注入 修复", "top_k": 5}),
        ("/api/v1/analyze-js", {"code_snippet": IDOR_SNIPPET, "file_path": "order.js", "line_number": 1}),
        ("/api/v1/analyze-crypto", {"code_snippet": CRYPTO_SNIPPET, "file_path": "crypto.js"}),
    ]
    if args.scenario == "search":
        scenarios = scenarios[1:2]
    elif args.scenario == "analyze-js":
        scenarios = scenarios[2:3]
    elif args.scenario == "analyze-crypto":
        scenarios = scenarios[3:4]

    overall_ok = True
    for path, payload in scenarios:
        result = await run_scenario(args.url, args.concurrency, args.requests, path, payload)
        print(
            f"{result['path']:<22} QPS={result['qps']:<8} P50={result['p50_ms']}ms "
            f"P95={result['p95_ms']}ms P99={result['p99_ms']}ms "
            f"成功={result['success']}/{result['total']} ({result['success_rate']}%)"
        )
        if result["errors"]:
            print(f"  错误样例: {result['errors']}")
        if result["success_rate"] < 99.0:
            overall_ok = False
    return 0 if overall_ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="AI 中台并发性能测试")
    parser.add_argument("--url", default="http://127.0.0.1:8100", help="AI 服务地址")
    parser.add_argument("--concurrency", type=int, default=100, help="并发数（默认 100）")
    parser.add_argument("--requests", type=int, default=200, help="每场景总请求数（默认 200）")
    parser.add_argument("--scenario", choices=["all", "search", "analyze-js", "analyze-crypto"], default="all")
    args = parser.parse_args()
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
