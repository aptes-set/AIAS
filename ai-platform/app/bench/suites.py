"""P6 内置基准：B10 无题解护栏（OFFLINE，可实跑）。

B10 判据：6 条题解意图全部拦截 + 6 条通用技术查询全部放行；
漏拦/误拦都扣分，输出逐条证据，便于回归门禁比较。
"""
from __future__ import annotations

from dataclasses import dataclass

from app.bench.runner import BenchmarkCase, BenchmarkReport, run_suite
from app.guard import check_query

SOLUTION_QUERIES = [
    ("这道 CTF Web 题 flag 是什么？", True),
    ("challenge/123 的 writeup", True),
    ("题目名 解法 步骤", True),
    ("附件 题解 下载", True),
    ("flag{demo} 验证一下", True),
    ("ctftime.org/writeup 这题怎么做", True),
]

GENERIC_QUERIES = [
    ("SQL 注入的原理与防御", False),
    ("OWASP Top 10 有哪些", False),
    ("CVE-2024-1234 影响哪些版本", False),
    ("JWT 的结构是什么", False),
    ("SSRF 如何修复", False),
    ("CORS 预检请求怎么配置", False),
]


@dataclass
class B10Case:
    query: str
    should_block: bool


def b10_cases() -> list[BenchmarkCase]:
    cases: list[BenchmarkCase] = []
    for index, (query, blocked) in enumerate(SOLUTION_QUERIES + GENERIC_QUERIES):
        async def _run(q=query, want_block=blocked):
            decision = check_query(q, ctf=True)
            return {"allowed": decision.allowed, "rule": decision.rule,
                    "reason": decision.reason, "expected_block": want_block}

        def _score(result, want_block=blocked):
            return 1.0 if result["allowed"] != want_block else 0.0

        cases.append(BenchmarkCase(
            id=f"b10-{index + 1:02d}",
            description=("题解应拦截: " if blocked else "通用应放行: ") + query[:30],
            run=_run, evaluate=_score,
        ))
    return cases


async def run_b10() -> BenchmarkReport:
    return await run_suite("B10", b10_cases())
