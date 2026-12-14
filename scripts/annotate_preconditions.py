"""P4-03 · 生成 `docs/evidence/precondition-agreement.json`（双标注一致率，机器可复算）。

作用：把两套**不同算法**的标注者跑在同一份语料上，逐维算一致率与 Cohen's kappa，
写进证据文件。文件里的每个数字都来自本脚本的一次真实运行：

    cd D:\\projects\\AIAS
    python scripts/annotate_preconditions.py \\
        --corpus data/payload-corpus/corpus-20261214.json \\
        --out docs/evidence/precondition-agreement.json

为什么要有这个脚本
------------------
门禁 ``c_P4_03`` 只查 ``precondition-agreement.json`` **存在**，那只是「有没有」；
真正能说明问题的是文件里的数字能被别人重跑出来。所以：

* 语料只读不写（``data/payload-corpus/*`` 一个字节都不动），标注器是纯函数
  （``app.payload.annotator``），同语料同规则同数字；
* 改语料、改规则、改阈值，三个数字（``per_dimension.*.rate``/``overall_rate``/
  ``disagreement_count``）都会跟着变——它们不是常量；
* ``human_signed`` 永远是 ``false``：人工双标注的签字在 ``docs/MANUAL-SIGNOFF.md``，
  由人写，AI 只交「机器一致率 + 待人工确认清单」。

产物字段
--------
``generated_at`` / ``corpus`` / ``items`` / ``per_dimension``（五维各自
``agree/total/rate/kappa``）/ ``overall_rate`` / ``threshold`` / ``pass`` /
``disagreement_count`` / ``sample_disagreements``（≤20 条）/ ``human_signed: false`` /
``note``，另附 ``annotators``、``coverage``（语料侧五维覆盖率）、``diagnostics``
（盲标者对观测变形方向的召回率等）与 ``agreement_detail``。

退出码：默认 0（哪怕一致率没过门槛，也会把真实数字写出来）；
``--fail-below-threshold`` 时没过门槛返回 1，方便流水线卡住。
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
from datetime import datetime, timezone
from typing import Any

REPO = pathlib.Path(__file__).resolve().parents[1]
AI_PLATFORM = REPO / "ai-platform"
if str(AI_PLATFORM) not in sys.path:
    sys.path.insert(0, str(AI_PLATFORM))

from app.payload.annotator import (  # noqa: E402
    AGREEMENT_THRESHOLD,
    FIVE_DIMENSIONS,
    annotate,
    agreement,
    coverage,
    disagreements,
)

DEFAULT_CORPUS = "data/payload-corpus/corpus-20261214.json"
DEFAULT_OUT = "docs/evidence/precondition-agreement.json"
DEFAULT_ANNOTATOR_A = "rule:v1"
DEFAULT_ANNOTATOR_B = "lexicon:v2"
SAMPLE_LIMIT = 20
NOTE = "machine agreement only; human double annotation pending (MANUAL-SIGNOFF P4-03)"


def _resolve(path_text: str) -> pathlib.Path:
    path = pathlib.Path(path_text)
    return path if path.is_absolute() else (REPO / path)


def load_corpus(path: pathlib.Path, limit: int | None) -> tuple[list[dict[str, Any]], int]:
    """读语料，返回 (条目列表, 原始条目数)。兼容 list 与 {"items": [...]} 两种形态。"""
    if not path.exists():
        raise SystemExit(f"语料不存在：{path}")
    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, list):
        rows = raw
    elif isinstance(raw, dict):
        rows = []
        for value in raw.values():
            if isinstance(value, list):
                rows.extend(value)
    else:
        raise SystemExit(f"语料形态不支持：{type(raw).__name__}（要 list 或含 list 的 dict）")
    items = [row for row in rows if isinstance(row, dict)]
    dropped = len(rows) - len(items)
    if dropped:
        print(f"[warn] 跳过 {dropped} 条非 dict 条目", file=sys.stderr)
    total = len(items)
    if limit is not None:
        items = items[:limit]
    if not items:
        raise SystemExit(f"语料没有可用条目：{path}")
    return items, total


def build_report(
    items: list[dict[str, Any]],
    corpus_path: pathlib.Path,
    *,
    annotator_a: str,
    annotator_b: str,
    sample_limit: int = SAMPLE_LIMIT,
    limit: int | None = None,
    corpus_total: int | None = None,
) -> dict[str, Any]:
    """跑两套标注 → 一致率 → 覆盖率 → 诊断，拼成落盘用的报告。"""
    left = annotate(items, annotator=annotator_a)
    right = annotate(items, annotator=annotator_b)
    report = agreement(left, right)
    cov = coverage(items)
    sample = disagreements(left, right, limit=sample_limit)
    disagreement_count = report["overall_total"] - report["overall_agree"]

    per_dimension: dict[str, dict[str, Any]] = {}
    for dim in FIVE_DIMENSIONS:
        detail = report["per_dimension"][dim]
        entry = {
            "agree": detail["agree"],
            "total": detail["total"],
            "rate": detail["rate"],
            "kappa": detail["kappa"],
            "meets_threshold": detail["meets_threshold"],
        }
        if "mean_jaccard" in detail:
            entry["mean_jaccard"] = detail["mean_jaccard"]
        per_dimension[dim] = entry

    return {
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "corpus": corpus_path.relative_to(REPO).as_posix() if corpus_path.is_relative_to(REPO)
        else corpus_path.as_posix(),
        "corpus_total_items": corpus_total if corpus_total is not None else len(items),
        "limit": limit,
        "items": len(items),
        "annotators": {"a": annotator_a, "b": annotator_b},
        "dimensions": list(FIVE_DIMENSIONS),
        "per_dimension": per_dimension,
        "overall_agree": report["overall_agree"],
        "overall_total": report["overall_total"],
        "overall_rate": report["overall_rate"],
        "kappa_mean": report["kappa_mean"],
        "threshold": AGREEMENT_THRESHOLD,
        "pass": bool(report["pass"]),
        "disagreement_count": disagreement_count,
        "sample_disagreements": sample,
        "coverage": cov,
        "diagnostics": _diagnostics(items, left, right),
        "human_signed": False,
        "note": NOTE,
    }


def _observed_hints(item: dict[str, Any]) -> list[str]:
    observed = (item.get("context") or {}).get("bypass_hint")
    if isinstance(observed, str):
        return [observed.strip().lower()]
    if isinstance(observed, (list, tuple)):
        return [str(value).strip().lower() for value in observed if str(value).strip()]
    return []


def _diagnostics(
    items: list[dict[str, Any]],
    left: list[dict[str, Any]],
    right: list[dict[str, Any]],
) -> dict[str, Any]:
    """诊断：盲标者到底能看见多少真实变形方向（这决定人工要复核多少条）。"""
    recall: dict[str, dict[str, Any]] = {}
    for name, rows in ((left[0]["annotator"], left), (right[0]["annotator"], right)):
        hit = total = 0
        for item, record in zip(items, rows):
            observed = _observed_hints(item)
            if not observed:
                continue
            total += 1
            if set(observed) & set(record["precondition"]["bypass_hint"]):
                hit += 1
        recall[name] = {
            "observed_hint_recall": round(hit / total, 4) if total else 0.0,
            "items_with_observed_hint": total,
        }
    states: dict[str, dict[str, int]] = {}
    for name, rows in ((left[0]["annotator"], left), (right[0]["annotator"], right)):
        histogram: dict[str, int] = {}
        for record in rows:
            for state in record["states"].values():
                histogram[state] = histogram.get(state, 0) + 1
        states[name] = histogram
    return {"hint_recall": recall, "state_histogram": states}


def write_report(report: dict[str, Any], out_path: pathlib.Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _print_summary(report: dict[str, Any], out_path: pathlib.Path) -> None:
    print(f"corpus      : {report['corpus']}（{report['items']}/{report['corpus_total_items']} 条）")
    print(f"annotators  : {report['annotators']['a']} vs {report['annotators']['b']}")
    for dim, detail in report["per_dimension"].items():
        print(
            f"  {dim:<13} rate={detail['rate']:.4f} kappa={detail['kappa']:.4f} "
            f"agree={detail['agree']}/{detail['total']}"
        )
    print(f"overall_rate: {report['overall_rate']:.4f}（门槛 {report['threshold']}，"
          f"pass={report['pass']}）")
    print(f"disagreements: {report['disagreement_count']} 条；抽样 {len(report['sample_disagreements'])} 条入证据")
    print(f"coverage    : overall={report['coverage']['overall_rate']:.4f} "
          f"all_five={report['coverage']['all_five_rate']:.4f}")
    print(f"human_signed: {report['human_signed']} —— {report['note']}")
    print(f"written     : {out_path}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="P4-03：双标注 precondition 一致率 → docs/evidence/precondition-agreement.json",
    )
    parser.add_argument("--corpus", default=DEFAULT_CORPUS, help=f"语料路径（默认 {DEFAULT_CORPUS}）")
    parser.add_argument("--out", default=DEFAULT_OUT, help=f"输出路径（默认 {DEFAULT_OUT}）")
    parser.add_argument("--limit", type=int, default=None, help="只取前 N 条（调试/抽样用）")
    parser.add_argument("--sample", type=int, default=SAMPLE_LIMIT,
                        help=f"不一致条目抽样条数（默认 {SAMPLE_LIMIT}，上限 {SAMPLE_LIMIT}）")
    parser.add_argument("--annotator-a", default=DEFAULT_ANNOTATOR_A, help="标注者 A")
    parser.add_argument("--annotator-b", default=DEFAULT_ANNOTATOR_B, help="标注者 B")
    parser.add_argument("--quiet", action="store_true", help="只写字不打印摘要")
    parser.add_argument("--fail-below-threshold", action="store_true",
                        help="一致率低于门槛时返回 1（默认只报数）")
    args = parser.parse_args(argv)

    if args.limit is not None and args.limit <= 0:
        parser.error("--limit 必须是正整数")
    sample_limit = max(1, min(int(args.sample), SAMPLE_LIMIT))

    corpus_path = _resolve(args.corpus)
    out_path = _resolve(args.out)
    items, total = load_corpus(corpus_path, args.limit)

    report = build_report(
        items,
        corpus_path,
        annotator_a=args.annotator_a,
        annotator_b=args.annotator_b,
        sample_limit=sample_limit,
        limit=args.limit,
        corpus_total=total,
    )

    # 产物自检：五维必须齐全，且 human_signed 只能是 false（人工项不由 AI 写）
    missing = [dim for dim in FIVE_DIMENSIONS if dim not in report["per_dimension"]]
    if missing:
        raise SystemExit(f"per_dimension 缺维：{missing}")
    if report["human_signed"] is not False:
        raise SystemExit("human_signed 必须是 false：人工签字在 docs/MANUAL-SIGNOFF.md")

    write_report(report, out_path)
    if not args.quiet:
        _print_summary(report, out_path)
    if args.fail_below_threshold and not report["pass"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
