"""P3-04 duplicate-rate baseline on a fixed, deterministic scenario set.

Two configurations are compared on the same five scenarios:

A. no fingerprint history  - the loop re-executes an action whose
   (tool, args, target) fingerprint was already executed, because only the
   frame-level next_action string is compared and a rephrased action produces
   identical tool arguments.
B. fingerprint history      - the runtime refuses the repeat before execution
   and records it as a ``duplicate`` attempt (tree stats: duplicates/attempts).

Metrics per configuration:

* ``attempts``             planned actions that reached the attempt ledger
* ``executed``             tool invocations that actually happened
* ``redundant_executions`` executions whose fingerprint had already run (A only)
* ``recorded_duplicates``  attempts marked ``duplicate`` (B only)
* ``duplicate_rate``       redundant_executions / attempts  (work wasted)
* ``recorded_duplicate_rate`` recorded_duplicates / attempts (audit coverage)

The point of the baseline is the first rate: with history, zero work is wasted
on repeated fingerprints. It is intentionally *not* the same denominator trick
as the tree stats, which count how many attempts were recorded as duplicates.

Usage::

    python scripts/bench_duplicate_rate.py            # rewrite the md report
    python scripts/bench_duplicate_rate.py --json      # machine readable
"""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PLATFORM_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = PLATFORM_ROOT.parent
REPORT_PATH = REPO_ROOT / "docs" / "P3-04-DUPLICATE-BASELINE.md"

# Five fixed scenarios: each plan intentionally contains repeats that a
# rephrased next_action would still map onto the same tool arguments.
SCENARIOS: list[dict[str, Any]] = [
    {
        "name": "S1 recon baseline",
        "target": "https://app.example",
        "plan": [
            {"tool": "http_request", "args": {"url": "https://app.example/"}},
            {"tool": "http_request", "args": {"url": "https://app.example/"}},
            {"tool": "security_headers_check", "args": {"url": "https://app.example/"}},
            {"tool": "http_request", "args": {"url": "https://app.example/"}},
            {"tool": "crawl_website", "args": {"url": "https://app.example/"}},
            {"tool": "security_headers_check", "args": {"url": "https://app.example/"}},
            {"tool": "dns_lookup", "args": {"host": "app.example"}},
            {"tool": "crawl_website", "args": {"url": "https://app.example/"}},
            {"tool": "dns_lookup", "args": {"host": "app.example"}},
            {"tool": "port_scan", "args": {"host": "app.example", "ports": [80, 443]}},
        ],
    },
    {
        "name": "S2 login/auth",
        "target": "https://app.example",
        "plan": [
            {"tool": "http_request", "args": {"url": "https://app.example/login"}},
            {"tool": "http_request", "args": {"url": "https://app.example/login"}},
            {"tool": "session_create", "args": {"target": "https://app.example/login"}},
            {"tool": "http_request", "args": {"url": "https://app.example/login"}},
            {"tool": "http_request", "args": {"url": "https://app.example/api/me"}},
            {"tool": "session_create", "args": {"target": "https://app.example/login"}},
            {"tool": "http_request", "args": {"url": "https://app.example/api/me"}},
            {"tool": "mutate_compare", "args": {"url": "https://app.example/api/me"}},
        ],
    },
    {
        "name": "S3 idor",
        "target": "https://app.example",
        "plan": [
            {"tool": "session_create", "args": {"target": "https://app.example/login"}},
            {"tool": "mutate_compare", "args": {"url": "https://app.example/api/users/2"}},
            {"tool": "mutate_compare", "args": {"url": "https://app.example/api/users/2"}},
            {"tool": "http_request", "args": {"url": "https://app.example/api/users/2"}},
            {"tool": "mutate_compare", "args": {"url": "https://app.example/api/users/2"}},
            {"tool": "http_request", "args": {"url": "https://app.example/api/users/2"}},
            {"tool": "mutate_compare", "args": {"url": "https://app.example/api/users/3"}},
            {"tool": "http_request", "args": {"url": "https://app.example/api/users/3"}},
            {"tool": "mutate_compare", "args": {"url": "https://app.example/api/users/3"}},
        ],
    },
    {
        "name": "S4 sqli",
        "target": "https://shop.example",
        "plan": [
            {"tool": "http_request", "args": {"url": "https://shop.example/search?q=a"}},
            {"tool": "http_request", "args": {"url": "https://shop.example/search?q=a"}},
            {"tool": "mutate_compare", "args": {"url": "https://shop.example/search?q=a"}},
            {"tool": "http_request", "args": {"url": "https://shop.example/search?q=a'"}},
            {"tool": "mutate_compare", "args": {"url": "https://shop.example/search?q=a"}},
            {"tool": "sqlmap_scan", "args": {"url": "https://shop.example/search?q=a"}},
            {"tool": "http_request", "args": {"url": "https://shop.example/search?q=a"}},
            {"tool": "sqlmap_scan", "args": {"url": "https://shop.example/search?q=a"}},
            {"tool": "mutate_compare", "args": {"url": "https://shop.example/search?q=a'"}},
        ],
    },
    {
        "name": "S5 js/report",
        "target": "https://app.example",
        "plan": [
            {"tool": "fetch_js_content", "args": {"url": "https://app.example/static/app.js"}},
            {"tool": "analyze_js", "args": {"url": "https://app.example/static/app.js"}},
            {"tool": "fetch_js_content", "args": {"url": "https://app.example/static/app.js"}},
            {"tool": "analyze_js", "args": {"url": "https://app.example/static/app.js"}},
            {"tool": "js_extract_apis", "args": {"url": "https://app.example/static/app.js"}},
            {"tool": "fetch_js_content", "args": {"url": "https://app.example/static/app.js"}},
            {"tool": "js_extract_apis", "args": {"url": "https://app.example/static/app.js"}},
            {"tool": "finding_create", "args": {"title": "recon"}},
            {"tool": "finding_create", "args": {"title": "recon"}},
        ],
    },
]


def fingerprint(tool: str, args: dict[str, Any], target: str) -> str:
    canonical = json.dumps(
        {"tool": tool, "args": args or {}, "target": str(target or "")},
        ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _execute(tool: str, args: dict[str, Any]) -> str:
    """Stand-in executor: every well-formed call succeeds (determinism first)."""
    return "success"


def run_scenario(scenario: dict[str, Any], *, use_history: bool) -> dict[str, Any]:
    seen: set[str] = set()
    attempts = 0
    executed = 0
    success = 0
    failed = 0
    redundant = 0
    recorded_duplicates = 0
    for action in scenario["plan"]:
        tool = str(action["tool"])
        args = dict(action.get("args") or {})
        token = fingerprint(tool, args, scenario["target"])
        if use_history and token in seen:
            attempts += 1
            recorded_duplicates += 1
            continue  # blocked before execution, recorded as duplicate
        attempts += 1
        executed += 1
        if token in seen:
            redundant += 1  # executed although already done
        seen.add(token)
        if _execute(tool, args) == "success":
            success += 1
        else:
            failed += 1
    return {
        "name": scenario["name"],
        "attempts": attempts,
        "executed": executed,
        "success": success,
        "failed": failed,
        "redundant_executions": redundant,
        "recorded_duplicates": recorded_duplicates,
        "duplicate_rate": round(redundant / attempts, 4) if attempts else 0.0,
        "recorded_duplicate_rate": round(recorded_duplicates / attempts, 4) if attempts else 0.0,
    }


def _aggregate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    totals = {
        key: sum(int(row[key]) for row in rows)
        for key in ("attempts", "executed", "success", "failed",
                    "redundant_executions", "recorded_duplicates")
    }
    attempts = totals["attempts"] or 1
    return {
        **totals,
        "duplicate_rate": round(totals["redundant_executions"] / attempts, 4),
        "recorded_duplicate_rate": round(totals["recorded_duplicates"] / attempts, 4),
    }


def run_benchmark() -> dict[str, Any]:
    result: dict[str, Any] = {}
    for label, use_history in (("A", False), ("B", True)):
        rows = [run_scenario(scenario, use_history=use_history) for scenario in SCENARIOS]
        result[label] = {
            "use_history": use_history,
            "scenarios": rows,
            "aggregate": _aggregate(rows),
        }
    return result


def render_markdown(result: dict[str, Any], *, generated_at: str | None = None) -> str:
    generated_at = generated_at or datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    a = result["A"]["aggregate"]
    b = result["B"]["aggregate"]
    lines = [
        "# P3-04 duplicate-rate baseline",
        "",
        f"生成时间：{generated_at}",
        "",
        "固定 5 个任务场景，同一份 plan 跑两遍：",
        "",
        "- **A**：不接 fingerprint history（重复动作会被再次执行）",
        "- **B**：接 fingerprint history（重复动作在执行前被拒绝并记为 duplicate attempt）",
        "",
        "指标定义：",
        "",
        "- `attempts`：进入 attempt ledger 的计划动作数",
        "- `executed`：真实执行了工具的调用数",
        "- `redundant_executions`：指纹已经执行过却仍然再执行（浪费的算力/流量）",
        "- `recorded_duplicates`：被判定为 duplicate、没有执行的 attempt 数",
        "- `duplicate_rate` = redundant_executions / attempts（浪费率，B 的核心收益）",
        "- `recorded_duplicate_rate` = recorded_duplicates / attempts（审计覆盖，B 才有）",
        "",
        "## 汇总",
        "",
        "| 配置 | attempts | executed | success | redundant_executions | recorded_duplicates | duplicate_rate | recorded_duplicate_rate |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
        f"| A 无 history | {a['attempts']} | {a['executed']} | {a['success']} | "
        f"{a['redundant_executions']} | {a['recorded_duplicates']} | {a['duplicate_rate']:.4f} | "
        f"{a['recorded_duplicate_rate']:.4f} |",
        f"| B 有 history | {b['attempts']} | {b['executed']} | {b['success']} | "
        f"{b['redundant_executions']} | {b['recorded_duplicates']} | {b['duplicate_rate']:.4f} | "
        f"{b['recorded_duplicate_rate']:.4f} |",
        "",
        f"结论：duplicate_rate 从 {a['duplicate_rate']:.4f} 降到 {b['duplicate_rate']:.4f}，"
        f"执行次数从 {a['executed']} 降到 {b['executed']}；"
        f"B 记录 {b['recorded_duplicates']} 条 duplicate attempt，A 为 0（无从审计）。",
        "",
        "## 分场景",
        "",
    ]
    for label in ("A", "B"):
        lines += [
            f"### 配置 {label}",
            "",
            "| 场景 | attempts | executed | success | redundant_executions | recorded_duplicates | duplicate_rate |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
        for row in result[label]["scenarios"]:
            lines.append(
                f"| {row['name']} | {row['attempts']} | {row['executed']} | {row['success']} | "
                f"{row['redundant_executions']} | {row['recorded_duplicates']} | {row['duplicate_rate']:.4f} |"
            )
        lines.append("")
    lines += [
        "## 说明",
        "",
        "- 场景与指纹算法（sha256(tool/args/target)）来自 `app/runtime/service.py` 的同一实现语义，"
        "脚本内保留一份等价实现以便脱库运行。",
        "- A 之所以仍有重复：模型会用不同的 next_action 措辞指向完全相同的 tool+args，"
        "只有 tool 级 fingerprint 才能识别。",
        "- 复现：`python scripts/bench_duplicate_rate.py`（写回本文件），"
        "机读：`python scripts/bench_duplicate_rate.py --json`。",
        "",
    ]
    return "\n".join(lines)


def write_markdown(result: dict[str, Any], path: Path | None = None) -> Path:
    target = Path(path) if path else REPORT_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_markdown(result), encoding="utf-8")
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="P3-04 duplicate-rate baseline")
    parser.add_argument("--json", action="store_true", help="print machine readable result")
    parser.add_argument("--no-write", action="store_true", help="do not rewrite the md report")
    args = parser.parse_args(argv)
    result = run_benchmark()
    if not args.no_write:
        path = write_markdown(result)
        print(f"wrote {path}")
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        a = result["A"]["aggregate"]
        b = result["B"]["aggregate"]
        print(f"A duplicate_rate={a['duplicate_rate']:.4f} executed={a['executed']}")
        print(f"B duplicate_rate={b['duplicate_rate']:.4f} executed={b['executed']} "
              f"recorded_duplicates={b['recorded_duplicates']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
