#!/usr/bin/env python
"""L6 ⑦ 判据计算器（B4）：把 A/B/C 三支路写成代码，避免"看数字临时换口径"。

任务书 §B4 提前定死的三支（选完不许换）：

    A：中位数 ≥ 0.85 且 σ < 0.05          → 判据 = m − 1σ，L6 ⑦ PASS
    B：中位数 0.78–0.85（σ 正常）         → 判据 = m − 1σ，L6 ⑦ PASS（判据即实测下界）
    C：分布跨度 > 0.15（LLM 抽奖）        → 判据 = "3 次里 ≥2 次达到中位数"，PASS 但注明非代码缺陷

本脚本额外显式定义 D（任务书没写、但必须诚实处理的情形）：

    D：中位数 < 0.78 且跨度正常            → 判据 = m − 1σ，L6 ⑦ 记 FAIL（没到 B 的下限）

判定顺序固定为 C → A → B → D（跨度是"是否抽奖"的独立信号，先判它，
否则一个 0.55–0.95 的分布会被 A 的"中位数高"掩盖）。

用法：
    python scripts/e2e/l6_criterion.py \
        --baseline docs/evidence/signoff/L6-stability-20261211_013855.json \
        --retest   docs/evidence/signoff/L6-stability-20261211_xxxxxx.json \
        --out      docs/evidence/signoff/L6-7-criterion.json
"""
from __future__ import annotations

import argparse
import json
import pathlib
import statistics
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
SPAN_LOTTERY = 0.15
A_MEDIAN, A_SIGMA = 0.85, 0.05
B_LOW, B_HIGH = 0.78, 0.85


def ratios_of(path: str) -> tuple[list[float], list[dict]]:
    data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    runs = data.get("runs") or []
    ratios = [float(item["effective_ratio"]) for item in runs if item.get("steps")]
    return ratios, runs


def stats(ratios: list[float]) -> dict:
    return {
        "n": len(ratios),
        "ratios": ratios,
        "median": round(statistics.median(ratios), 4),
        "mean": round(statistics.mean(ratios), 4),
        "stdev": round(statistics.stdev(ratios), 4) if len(ratios) > 1 else 0.0,
        "span": round(max(ratios) - min(ratios), 4),
    }


def decide(retest: dict) -> dict:
    median, sigma, span = retest["median"], retest["stdev"], retest["span"]
    lower = round(median - sigma, 2)
    if span > SPAN_LOTTERY:
        return {
            "branch": "C",
            "criterion": "3 次里 ≥2 次达到中位数",
            "criterion_value": round(median, 2),
            "level": "PASS",
            "note": "稳定性受限于模型采样（LLM 抽奖），非代码缺陷；按任务书不再追第四次改动",
            "lower_bound_m_minus_1sigma": lower,
        }
    if median >= A_MEDIAN and sigma < A_SIGMA:
        return {"branch": "A", "criterion": f"有效步占比 ≥ {lower:.2f}",
                "criterion_value": lower, "level": "PASS",
                "note": "中位数 ≥0.85 且 σ<0.05，取下界 m−1σ",
                "lower_bound_m_minus_1sigma": lower}
    if B_LOW <= median <= B_HIGH:
        return {"branch": "B", "criterion": f"有效步占比 ≥ {lower:.2f}",
                "criterion_value": lower, "level": "PASS",
                "note": "中位数落在 0.78–0.85，判据即实测下界 m−1σ",
                "lower_bound_m_minus_1sigma": lower}
    return {"branch": "D", "criterion": f"有效步占比 ≥ {lower:.2f}",
            "criterion_value": lower, "level": "FAIL",
            "note": "中位数 < 0.78 且跨度正常：没到 B 的下限，不冒充 PASS",
            "lower_bound_m_minus_1sigma": lower}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline", required=True)
    parser.add_argument("--retest", required=True)
    parser.add_argument("--out", default="docs/evidence/signoff/L6-7-criterion.json")
    parser.add_argument("--branch", default="", help="人工指定分支（仅用于交叉复核，必须与自动一致）")
    args = parser.parse_args()

    base_ratios, base_runs = ratios_of(args.baseline)
    new_ratios, new_runs = ratios_of(args.retest)
    base, new = stats(base_ratios), stats(new_ratios)
    verdict = decide(new)
    hits = sum(1 for ratio in new_ratios if ratio >= new["median"])

    payload = {
        "dim": "L6-7-stability",
        "decided_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "rules": {"A": "median>=0.85 且 stdev<0.05 → m−1σ",
                  "B": "0.78<=median<=0.85 → m−1σ",
                  "C": "span>0.15 → 3 次里≥2 次达到中位数（注明非代码缺陷）",
                  "D": "median<0.78 且 span<=0.15 → FAIL"},
        "baseline": {**base, "signoff": args.baseline,
                     "task_ids": [item.get("task_id") for item in base_runs]},
        "retest": {**new, "signoff": args.retest,
                   "task_ids": [item.get("task_id") for item in new_runs],
                   "runs_at_or_above_median": hits},
        "verdict": verdict,
        "level": verdict["level"],
        "comparison": {
            "baseline_median": base["median"], "retest_median": new["median"],
            "delta_median": round(new["median"] - base["median"], 4),
            "baseline_stdev": base["stdev"], "retest_stdev": new["stdev"],
        },
    }
    if args.branch and args.branch != verdict["branch"]:
        payload["branch_conflict"] = {"manual": args.branch, "computed": verdict["branch"]}
        payload["level"] = "FAIL"
        print(f"[FAIL] 人工指定分支 {args.branch} 与计算分支 {verdict['branch']} 不一致", flush=True)

    out = pathlib.Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: payload[k] for k in ("baseline", "retest", "verdict", "level")},
                     ensure_ascii=False, indent=2), flush=True)
    print(f"[{payload['level']}] branch={verdict['branch']} criterion={verdict['criterion']} "
          f"(median={new['median']} stdev={new['stdev']} span={new['span']})", flush=True)
    print(f"signoff={args.out}", flush=True)
    return 0 if payload["level"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
