"""P6 Benchmark 运行器：统一跑用例、评分、记录，产出可回归对比的指标。

设计：
- 用例 = id + 可 await 的 run() + 可选的 evaluate(result)->[0,1]；
- 单用例超时/异常不拖垮整套，按失败码计入；
- 报告含总分、通过率、逐用例分数与耗时，可直接喂给 regression_gate。
"""
from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Awaitable, Callable

from app.bench.failure_taxonomy import classify_failure


@dataclass
class BenchmarkCase:
    id: str
    description: str
    run: Callable[[], Awaitable[dict]]
    evaluate: Callable[[dict], float] | None = None
    weight: float = 1.0

    def score(self, result: dict) -> float:
        if self.evaluate is not None:
            value = float(self.evaluate(result))
        else:
            value = float(result.get("score", 1.0 if result.get("passed") else 0.0))
        return max(0.0, min(1.0, value))


@dataclass
class CaseResult:
    id: str
    score: float = 0.0
    ok: bool = False
    duration_ms: int = 0
    error: str = ""
    failure_code: str = ""

    def as_dict(self) -> dict:
        return {"id": self.id, "score": round(self.score, 3), "ok": self.ok,
                "duration_ms": self.duration_ms, "error": self.error,
                "failure_code": self.failure_code}


@dataclass
class BenchmarkReport:
    suite: str
    score: float = 0.0
    passed: int = 0
    failed: int = 0
    duration_ms: int = 0
    cases: list[CaseResult] = field(default_factory=list)
    started_at: str = ""

    def metrics(self) -> dict:
        total = self.passed + self.failed
        return {
            self.suite: {
                "score": round(self.score, 4),
                "passed": self.passed,
                "failed": self.failed,
                "pass_rate": round(self.passed / total, 4) if total else 0.0,
            },
            "cases": {c.id: round(c.score, 4) for c in self.cases},
        }

    def as_dict(self) -> dict:
        return {"suite": self.suite, "score": round(self.score, 4),
                "passed": self.passed, "failed": self.failed,
                "duration_ms": self.duration_ms, "started_at": self.started_at,
                "cases": [c.as_dict() for c in self.cases],
                "metrics": self.metrics()}

    def save(self, path: str | Path) -> None:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(self.as_dict(), ensure_ascii=False, indent=2), encoding="utf-8")


async def run_suite(name: str, cases: list[BenchmarkCase], *, timeout_s: float = 120.0) -> BenchmarkReport:
    started = datetime.now(timezone.utc)
    t0 = time.monotonic()
    results: list[CaseResult] = []
    weighted = 0.0
    weight_sum = 0.0
    for case in cases:
        case_t0 = time.monotonic()
        try:
            result = await asyncio.wait_for(case.run(), timeout=timeout_s)
            score = case.score(result if isinstance(result, dict) else {"score": 0.0})
            ok = score >= 0.5
            failure_code = "" if ok else classify_failure(result).code
            item = CaseResult(case.id, score, ok, int((time.monotonic() - case_t0) * 1000),
                              failure_code=failure_code)
        except asyncio.TimeoutError:
            item = CaseResult(case.id, 0.0, False,
                              int((time.monotonic() - case_t0) * 1000),
                              error=f"timeout after {timeout_s}s", failure_code="timeout")
        except Exception as exc:  # noqa: BLE001 单用例失败不影响其他
            item = CaseResult(case.id, 0.0, False,
                              int((time.monotonic() - case_t0) * 1000),
                              error=f"{type(exc).__name__}: {exc}",
                              failure_code=classify_failure(str(exc)).code)
        results.append(item)
        weighted += item.score * max(0.0, case.weight)
        weight_sum += max(0.0, case.weight)
    report = BenchmarkReport(
        suite=name,
        score=(weighted / weight_sum) if weight_sum else 0.0,
        passed=sum(1 for c in results if c.ok),
        failed=sum(1 for c in results if not c.ok),
        duration_ms=int((time.monotonic() - t0) * 1000),
        cases=results,
        started_at=started.isoformat(timespec="seconds"),
    )
    return report
