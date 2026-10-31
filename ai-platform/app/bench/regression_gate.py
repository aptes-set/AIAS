"""P6 回归门禁：基准/评测结果对比，低于基线即拒绝合并。

输入是扁平的 ``{metric: number}``；支持嵌套 ``{suite: {metric: number}}``。
只比较两边都出现的指标；新增指标不算回归，缺失指标算回归（除非明确允许）。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field


@dataclass
class GateResult:
    passed: bool
    regressions: list[dict] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    improvements: list[dict] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"passed": self.passed, "regressions": self.regressions,
                "missing": self.missing, "improvements": self.improvements}


def _flatten(data: dict, prefix: str = "") -> dict[str, float]:
    out: dict[str, float] = {}
    for key, value in (data or {}).items():
        name = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, dict):
            out.update(_flatten(value, name))
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            out[name] = float(value)
    return out


def compare(baseline: dict, current: dict, *, max_drop: float = 0.0,
            allow_missing: list[str] | None = None) -> GateResult:
    """任何指标下降超过 ``max_drop`` 即失败；``allow_missing`` 里的指标可不出现。"""
    base = _flatten(baseline)
    cur = _flatten(current)
    allowed = set(allow_missing or [])
    regressions, improvements, missing = [], [], []
    for name, before in base.items():
        if name not in cur:
            if name not in allowed:
                missing.append(name)
            continue
        after = cur[name]
        if after < before - max_drop:
            regressions.append({"metric": name, "baseline": before, "current": after,
                                "delta": round(after - before, 6)})
        elif after > before:
            improvements.append({"metric": name, "baseline": before, "current": after})
    passed = not regressions and not missing
    return GateResult(passed=passed, regressions=regressions, missing=missing,
                      improvements=improvements)


def compare_files(baseline_path: str, current_path: str, **kwargs) -> GateResult:
    with open(baseline_path, encoding="utf-8") as fh:
        baseline = json.load(fh)
    with open(current_path, encoding="utf-8") as fh:
        current = json.load(fh)
    return compare(baseline, current, **kwargs)


def enforce(result: GateResult) -> None:
    if not result.passed:
        raise SystemExit("regression gate failed: " + json.dumps(result.as_dict(), ensure_ascii=False))
