"""P12-C 竞态判定器/靶场稳定性复验（B4）。

对 ``race_probe`` 的 P12C-03 场景做**重复 N 次**的稳定性采样：

  variant=a（靶场故意 check-then-set 无原子性）→ 每次都应 confirmed
  variant=b（靶场锁内 check-and-set）        → 每次都应 refuted

稳定性判据：a 必须 N/N confirmed，b 必须 N/N refuted。任一不稳就是判定器或
靶场有假阳/假阴（``expected_max``、只数 status、重置竞争），必须在结论里点名。

用法（在 aias-ai 容器内，靶场是 lab-l1:18100）：

    docker exec -w /app -e PYTHONPATH=/app -e ALLOW_INTERNAL_TARGETS=1 aias-ai \
        python scripts/e2e/p12c_stability.py --repeat 5 --concurrency 32 --rounds 5 \
        --out /app/scripts/_p12c_stability.json
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
from datetime import datetime, timezone
from typing import Any

import httpx

from app.agent.logic_tools import LOGIC_HANDLERS

LAB = os.getenv("LAB_URL", "http://lab-l1:18100").rstrip("/")


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


async def _reset(client: httpx.AsyncClient, variant: str) -> int:
    resp = await client.post("/biz/reset", params={"variant": variant})
    return resp.status_code


async def _sample(variant: str, concurrency: int, rounds: int, expected_max: int) -> dict[str, Any]:
    async with httpx.AsyncClient(base_url=LAB, timeout=30, trust_env=False,
                                 follow_redirects=False) as client:
        reset_status = await _reset(client, variant)
    started = time.time()
    out = await LOGIC_HANDLERS["race_probe"]({
        "url": f"{LAB}/biz/coupon/redeem",
        "variant": variant,
        "json": {"code": f"P12C-{variant}"},
        "concurrency": concurrency,
        "rounds": rounds,
        "expected_max": expected_max,
    }, 0, "p12c-stability")
    elapsed_ms = round((time.time() - started) * 1000, 1)
    statuses = list(out.get("statuses") or [])
    return {
        "variant": variant,
        "concurrency": concurrency,
        "rounds": rounds,
        "expected_max": expected_max,
        "reset_status": reset_status,
        "verdict": out.get("verdict"),
        "successes": out.get("successes"),
        "attempts": out.get("attempts"),
        "statuses": statuses,
        "reason": str(out.get("reason") or "")[:400],
        "elapsed_ms": elapsed_ms,
        "at": _now(),
    }


async def main_async(args: argparse.Namespace) -> dict[str, Any]:
    started = _now()
    rows: list[dict[str, Any]] = []
    for variant, expected in (("a", "confirmed"), ("b", "refuted")):
        for repeat in range(1, args.repeat + 1):
            row = await _sample(variant, args.concurrency, args.rounds, args.expected_max)
            row["repeat"] = repeat
            row["expected"] = expected
            row["ok"] = row["verdict"] == expected
            rows.append(row)
            print(f"[{'PASS' if row['ok'] else 'FAIL'}] variant={variant} "
                  f"repeat={repeat}/{args.repeat} verdict={row['verdict']} "
                  f"(期望 {expected}) successes={row['successes']}/{row['attempts']} "
                  f"statuses={row['statuses']} {row['elapsed_ms']}ms", flush=True)

    summary: dict[str, Any] = {"started": started, "finished": _now(), "lab": LAB,
                               "concurrency": args.concurrency, "rounds": args.rounds,
                               "repeat": args.repeat, "expected_max": args.expected_max,
                               "rows": rows}
    for variant, expected in (("a", "confirmed"), ("b", "refuted")):
        hits = [r for r in rows if r["variant"] == variant]
        ok = [r for r in hits if r["ok"]]
        summary[variant] = {"expected": expected, "ok": len(ok), "of": len(hits),
                            "verdicts": [r["verdict"] for r in hits]}
    summary["stable"] = all(r["ok"] for r in rows)
    summary["conclusion"] = (
        (f"稳定：a={summary['a']['ok']}/{summary['a']['of']} confirmed，"
         f"b={summary['b']['ok']}/{summary['b']['of']} refuted")
        if summary["stable"] else
        "不稳定：" + "；".join(f"variant={r['variant']} repeat={r['repeat']} "
                              f"拿到 {r['verdict']}（期望 {r['expected']}）"
                              for r in rows if not r["ok"]))
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(summary, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
    print(json.dumps({k: summary[k] for k in ("a", "b", "stable", "conclusion")},
                     ensure_ascii=False), flush=True)
    return summary


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeat", type=int, default=5)
    parser.add_argument("--concurrency", type=int, default=32)
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--expected-max", type=int, default=1)
    parser.add_argument("--out", default="")
    args = parser.parse_args()
    summary = asyncio.run(main_async(args))
    return 0 if summary["stable"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
