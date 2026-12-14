"""S1-09：B 系列**首跑基线** + **误报候选清单**生成器（真跑产物，不手写 JSON）。

为什么单独一层
--------------
``b_series.run_all()`` 只回 ``{suite_id: BenchmarkReport}``；``c_S1_09`` 要的是
``docs/evidence/baseline*.json`` 的**顶层** key ``b0[1-8]``。本模块负责把报告压成
落盘格式，并做三件 b_series 不做的事：

1. **确定性证据**：``--verify-against`` 现场重跑一遍，与既有基线逐 suite 比
   ``score``；``meta.determinism.identical`` 是比出来的布尔值，不是写死的。
2. **误报候选**：从 b02（误报控制）/ b04（越权对照）的**真实 case 结果**里摘出
   "结论不是洞、但规则层/观测层看到差异"的条目，供人工核 FP（§9 要求人签字）。
3. **meta 溯源**：时间戳只进 ``meta.generated_at``；分数不含时间、不含随机、
   不看 ``duration_ms``（同一输入两次跑必须逐位相同）。

用法（在 ``ai-platform/`` 下）::

    python -m app.bench.run_baseline --out ../docs/evidence/baseline-20261214-a.json
    python -m app.bench.run_baseline --out ../docs/evidence/baseline-20261214-b.json \
        --verify-against ../docs/evidence/baseline-20261214-a.json \
        --fp-out ../docs/evidence/fp-candidates-20261214.md
    python -m app.bench.run_baseline --json        # 只打印，不落盘（避免多出基线文件）

边界：本模块只读 ``b_series`` / 各 ``bNN`` 的公开入口（``bNN_cases()`` 的
``BenchmarkCase`` + ``EvidenceGroup.expected_delta.evaluate``），不改任何既有代码。
按本单约束，``repo_commit`` **不执行 git 命令**：直接读 ``.git/HEAD`` + refs，
等价于 ``git rev-parse --short HEAD``；解析失败写 ``"unknown"``。
"""
from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import platform
import sys
from datetime import datetime, timezone
from pathlib import Path

from app.bench import b_series

#: 门禁读的 8 个顶层 key（``c_S1_09`` 用 ``re.match(r"b0[1-8]")`` 数）。
SUITE_IDS: tuple[str, ...] = tuple(f"b0{i}" for i in range(1, 9))
#: 出误报候选的两套 suite：b02 误报控制 / b04 越权对照。
FP_SUITES: tuple[str, ...] = ("b02", "b04")
#: "不是洞"的结论域（工具五值口径里除 bypass 之外的四个）。
BENIGN_CONCLUSIONS = frozenset({"allowed_both", "denied_both", "inconsistent", "insufficient"})
#: finding 层的"非确认"状态（refuted=观测反驳主张；candidate=缺观测降级）。
NON_CONFIRM_STATES = frozenset({"refuted", "candidate"})
#: 仓库根（本文件在 <repo>/ai-platform/app/bench/ 下）。
REPO_ROOT = Path(__file__).resolve().parents[3]


# ------------------------------------------------------------------ meta 组成
def _utc_now() -> str:
    """唯一允许进产物的时间：UTC ISO（只进 ``meta.generated_at``）。"""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _repo_commit() -> str:
    """读 ``.git/HEAD`` → ref → sha 的前 7 位；不做 git 调用（本单禁止）。"""
    git_dir = REPO_ROOT / ".git"
    try:
        head = (git_dir / "HEAD").read_text(encoding="utf-8").strip()
        if head.startswith("ref:"):
            ref = head.split(":", 1)[1].strip()
            loose = git_dir / ref
            if loose.exists():
                sha = loose.read_text(encoding="utf-8").strip()
            else:
                sha = ""
                packed = git_dir / "packed-refs"
                for line in packed.read_text(encoding="utf-8").splitlines() if packed.exists() else []:
                    if line.endswith(" " + ref):
                        sha = line.split(" ", 1)[0]
                        break
            return sha[:7] or "unknown"
        return head[:7] or "unknown"
    except Exception:  # noqa: BLE001 - 读不到就是 unknown，不许因此拖垮基线
        return "unknown"


def _env() -> dict:
    return {
        "python": platform.python_version(),
        "python_full": sys.version.split()[0],
        "implementation": platform.python_implementation(),
        "platform": platform.platform(),
        "machine": platform.machine(),
    }


def _case_entries(report) -> list[dict]:
    """逐用例记录：**只留可复现字段**（故意不写 duration_ms，避免产物随负载漂移）。"""
    return [
        {
            "id": case.id,
            "score": round(float(case.score), 4),
            "ok": bool(case.ok),
            "failure_code": case.failure_code or "",
            "error": case.error or "",
        }
        for case in report.cases
    ]


def _determinism(prev: dict | None, prev_name: str | None, suites: dict[str, dict]) -> dict:
    """``--verify-against`` 现场比对；单跑时 ``identical=None``（未比对，不臆造结论）。"""
    if prev is None:
        return {
            "runs": 1,
            "identical": None,
            "first": None,
            "note": "单跑：本次未与既有基线比对，identical 有意留 None（不写死结论）",
        }
    old = {sid: prev[sid] for sid in SUITE_IDS if isinstance(prev.get(sid), dict)}
    cur = {sid: suites[sid] for sid in SUITE_IDS if sid in suites}
    scores_old = {sid: block.get("score") for sid, block in old.items()}
    scores_cur = {sid: block.get("score") for sid, block in cur.items()}
    payload_same = json.dumps(old, sort_keys=True, ensure_ascii=False) == json.dumps(
        cur, sort_keys=True, ensure_ascii=False
    )
    same_keys = sorted(old) == sorted(cur)
    return {
        "runs": 2,
        "identical": bool(same_keys and scores_old == scores_cur),
        "first": prev_name,
        "compared_suites": sorted(cur),
        "scores_first": scores_old,
        "scores_second": scores_cur,
        "payload_identical": bool(payload_same),
        "note": "identical = 两次 8 个 suite 的 score 逐位相同（脚本现场比对，非写死）",
    }


# ------------------------------------------------------------------ 基线采集
async def collect(prev: dict | None = None, prev_name: str | None = None) -> dict:
    """跑 ``b_series.run_all()``，产出 ``{b01..b08, meta}`` 的落盘结构。"""
    reports = await b_series.run_all(list(SUITE_IDS))
    table = b_series.metrics_of(reports)

    suites: dict[str, dict] = {}
    for sid in SUITE_IDS:
        block = table.get(sid)
        if block is None:  # 模块不存在 → 不编造，记进 meta.missing_suites
            continue
        report = reports[sid]
        suites[sid] = {
            "suite": block["suite"],
            "score": block["score"],
            "passed": block["passed"],
            "failed": block["failed"],
            "metrics": block["metrics"],
            "cases": _case_entries(report),
        }

    data: dict = dict(suites)
    data["meta"] = {
        "schema": "s1-09/baseline-v1",
        "generated_at": _utc_now(),
        "repo_commit": _repo_commit(),
        "suite_count": len(suites),
        "requested_suites": list(SUITE_IDS),
        "missing_suites": [sid for sid in SUITE_IDS if sid not in suites],
        "five_metric": b_series.five_metric_summary(reports),
        "env": _env(),
        "slow_marks": {
            "skipped": False,
            "suites_executed": sorted(suites),
            "detail": "B 系列 8 套均为离线纯计算用例，run_all() 无慢检查开关；本次全部实跑（无 skip/xfail）",
        },
        "determinism": _determinism(prev, prev_name, suites),
        "scoring": "分数只由 suite 真实执行结果决定：不含时间、不含随机、不读 duration_ms",
    }
    return data


# ------------------------------------------------------------------ 误报候选
def _probe_pair(case) -> tuple | None:
    """取 case 的两侧探针：b02 用 ``probes``，b04 用 ``probe_a/probe_b``。"""
    probes = getattr(case, "probes", None)
    if probes:
        return tuple(probes)
    a, b = getattr(case, "probe_a", None), getattr(case, "probe_b", None)
    if a is not None or b is not None:
        return (a, b)
    return None


def _raw_view(pair: tuple | None) -> dict:
    """观测层有没有"差异形状"（naive 规则只看状态码/响应体）。"""
    if pair is None:
        return {"observable": False, "status_pair": [], "status_changed": None,
                "body_bytes": [], "body_changed": None, "naive_diff": None}
    a, b = pair
    status_a, status_b = (a or {}).get("status"), (b or {}).get("status")
    body_a = str((a or {}).get("body_text") or "")
    body_b = str((b or {}).get("body_text") or "")
    return {
        "observable": True,
        "status_pair": [status_a, status_b],
        "status_changed": status_a != status_b,
        "body_bytes": [len(body_a.encode("utf-8")), len(body_b.encode("utf-8"))],
        "body_changed": body_a != body_b,
        "sha_pair": [str((a or {}).get("sha256") or "")[:12], str((b or {}).get("sha256") or "")[:12]],
        "naive_diff": bool(status_a != status_b or body_a != body_b),
    }


def _criterion_rows(criteria, baseline: dict, payload: dict) -> list[dict]:
    rows: list[dict] = []
    for criterion in criteria or ():
        try:
            hit = bool(criterion.evaluate(baseline, payload))
        except Exception as exc:  # noqa: BLE001 - 判据炸了记成"没判"，不假装成立
            rows.append({"field": criterion.field,
                         "judge": str(getattr(criterion.judge, "value", criterion.judge)),
                         "operand": criterion.operand, "hit": None,
                         "error": f"{type(exc).__name__}: {exc}"})
            continue
        rows.append({"field": criterion.field,
                     "judge": str(getattr(criterion.judge, "value", criterion.judge)),
                     "operand": criterion.operand, "hit": hit})
    return rows


def _rule_view(case) -> dict:
    """证据组里声明的 ``expected_delta`` 在真实观测上到底成不成立（用 schema 自己的判定）。"""
    group = getattr(case, "group", None)
    scope = getattr(case, "scope", None) or {}
    delta = getattr(group, "expected_delta", None)
    if delta is None:
        return {"applicable": False, "evaluable": False, "criteria": [], "guards": [],
                "rule_sees_delta": False, "blocked_by_guard": False, "delta_ok": None,
                "failures": [], "reason": "该 suite 只跑判定层，没有证据组（无 expected_delta 可复核）"}
    if "baseline" not in scope or "payload" not in scope:
        return {"applicable": True, "evaluable": False, "criteria": [], "guards": [],
                "rule_sees_delta": False, "blocked_by_guard": False, "delta_ok": None,
                "failures": [], "reason": "缺载荷侧观测：声明的判据无法在观测上复核"}
    baseline, payload = scope["baseline"], scope["payload"]
    criteria = _criterion_rows(delta.criteria, baseline, payload)
    guards = _criterion_rows(delta.negatives, baseline, payload)
    ok, failures = delta.evaluate(baseline, payload)
    hits = [row["hit"] for row in criteria]
    return {
        "applicable": True,
        "evaluable": True,
        "criteria": criteria,
        "guards": guards,
        "require_all": bool(getattr(delta, "require_all", True)),
        "rule_sees_delta": any(bool(hit) for hit in hits),
        "blocked_by_guard": bool(hits) and all(bool(hit) for hit in hits) and any(
            bool(guard["hit"]) for guard in guards
        ),
        "delta_ok": bool(ok),
        "failures": list(failures),
        "reason": "",
    }


def _short(value: object) -> str:
    return "—" if value is None else str(value)


async def _case_outcomes(module, sid: str):
    """逐 case 真跑并带出 fixture 本体。

    优先用 suite 自己的 fixture 表（``CASES`` + ``_run_case`` / ``_score``）——只有
    那一层才带着 ``probes`` / ``group`` / ``scope`` / ``expect``，``bNN_cases()`` 返回的
    ``BenchmarkCase`` 只是闭包包装，拿不到观测。私有名不在时退化到公开 ``BenchmarkCase``
    接口（此时规则视图会如实标"不适用"）。
    """
    fixtures = getattr(module, "CASES", None)
    run_case, score_case = getattr(module, "_run_case", None), getattr(module, "_score", None)
    if fixtures and callable(run_case) and callable(score_case):
        for case in fixtures:
            detail = await run_case(case)
            yield case, detail, float(score_case(case, detail))
        return
    for case in getattr(module, f"{sid}_cases")():
        detail = await case.run()
        yield case, detail, float(case.score(detail))


async def collect_fp_candidates() -> dict:
    """真跑 b02/b04 的每个 case，摘出"结论不是洞、但有差异信号"的候选。"""
    rows: list[dict] = []
    controls: list[dict] = []
    coverage: dict[str, int] = {}
    for sid in FP_SUITES:
        module = importlib.import_module(f"app.bench.{sid}")
        outcomes = [item async for item in _case_outcomes(module, sid)]
        coverage[sid] = len(outcomes)
        for case, detail, score in outcomes:
            verdict = str(detail.get("verdict") or "")
            finding_state = str(detail.get("status") or "")
            expected = str(getattr(case, "expect", "") or "")
            conclusion = expected or verdict or finding_state or "unjudged"
            rule, raw = _rule_view(case), _raw_view(_probe_pair(case))
            benign = conclusion in BENIGN_CONCLUSIONS or finding_state in NON_CONFIRM_STATES
            signal = bool(rule["rule_sees_delta"]) or bool(raw["naive_diff"]) or not raw["observable"]
            entry = {
                "case": getattr(case, "case_id", None) or getattr(case, "id", ""),
                "suite": sid.upper(),
                "description": case.description,
                "conclusion": conclusion,
                "verdict": verdict or "unjudged",
                "finding_status": finding_state or "unjudged",
                "score": round(score, 4),
                "tool_confidence": float(detail.get("confidence") or detail.get("tool_confidence") or 0.0),
                "finding_confidence": float(detail.get("finding_confidence") or 0.0),
                "same_resource": bool(detail.get("same_resource")),
                "reason": str(detail.get("reason") or detail.get("tool_reason") or "")[:240],
                "negative": list(detail.get("negative") or []),
                "raw": raw,
                "rule": rule,
            }
            (rows if benign and signal else controls).append(entry)
    return {
        "generated_at": _utc_now(),
        "repo_commit": _repo_commit(),
        "coverage": coverage,
        "candidates": rows,
        "controls": controls,
        "candidate_count": len(rows),
        "control_count": len(controls),
    }


def _rule_line(row: dict) -> str:
    rule = row["rule"]
    if not rule.get("applicable", True):
        return f"不适用：{rule['reason']}"
    if not rule["evaluable"]:
        return f"不可复核：{rule['reason']}"
    parts = [f"判据 `{c['field']}/{c['judge']}`={'成立' if c['hit'] else '不成立' if c['hit'] is not None else '未判'}"
             for c in rule["criteria"]]
    guards = [f"护栏 `{g['field']}/{g['judge']}`={'触发' if g['hit'] else '未触发'}"
              for g in rule["guards"]]
    tail = "；".join(rule["failures"]) or "（无未满足项）"
    return "；".join(parts + guards) + f" → {tail}"


def _hints(row: dict) -> list[str]:
    raw, rule = row["raw"], row["rule"]
    status_a, status_b = (raw["status_pair"] + [None, None])[:2]
    fired = [f"{c['field']}/{c['judge']}" for c in rule["criteria"] if c["hit"]]
    guards = [f"{g['field']}/{g['judge']}" for g in rule["guards"] if g["hit"]]
    hints: list[str] = []
    if fired:
        tail = f"（被护栏 {'、'.join(guards)} 压掉）" if guards else ""
        hints.append(
            f"规则层认为有差异：声明判据 {'、'.join(fired)} 在真实观测上成立，"
            f"但结论是 `{row['conclusion']}`{tail}。"
            "要么护栏/降级口径救了它（=真误报被正确压住），要么真差异被同一套口径吞掉。"
        )
    if raw["naive_diff"] and not fired:
        lead = ("声明的判据没有成立" if rule.get("applicable", True)
                else "该 suite 只跑判定层（无证据组可复核）")
        hints.append(
            f"{lead}：观测上状态码 {_short(status_a)}→{_short(status_b)}、"
            f"响应体 {raw['body_bytes'][0]}B→{raw['body_bytes'][1]}B 并不一致，"
            "naive 的『状态码/字节变了就是洞』规则会把它算成差异。"
        )
    if raw["observable"] and 429 in (status_a, status_b):
        hints.append("一侧 429（WAF/限流）：降级是合理形态，但要确认限流不是真越权的伪装。")
    if raw["observable"] and None in (status_a, status_b):
        hints.append("一侧探针未送达（status=None）：只能判不可判；真实环境重测是否仍不可判？")
    if status_a == status_b and raw["body_changed"]:
        hints.append("两侧同状态码但响应体不同：需确认这是两个身份各自的合法视图，还是对方数据的泄露。")
    if not raw["observable"]:
        hints.append("缺一侧观测，结论只能靠降级 confidence 兜住：确认这个上限定得够不够低。")
    return hints


def render_fp_md(cand: dict, baseline: dict | None) -> str:
    """把候选渲染成人工核 FP 用的 markdown（**不含任何签字行**）。"""
    scores = {sid: (baseline or {}).get(sid, {}).get("score") for sid in SUITE_IDS} if baseline else {}
    lines: list[str] = [
        "# S1-09 误报候选清单（人工核 FP 用）",
        "",
        f"- 生成时间（UTC）：`{cand['generated_at']}`",
        f"- 生成脚本：`ai-platform/app/bench/run_baseline.py`（`collect_fp_candidates()`）",
        f"- repo_commit：`{cand['repo_commit']}`",
        f"- 覆盖：b02（误报控制）{cand['coverage'].get('b02', 0)} 例；"
        f"b04（越权对照）{cand['coverage'].get('b04', 0)} 例",
        f"- **候选 {cand['candidate_count']} 条**；控制组（无任何差异信号）{cand['control_count']} 条",
        "",
        "> 本文件是**候选清单，不是结论**。AI 只能机械摘出「结论不是洞、但规则层/观测层"
        "看到差异」的条目；某条到底算「真误报」还是「真差异」由人判，签字见 "
        "`docs/MANUAL-SIGNOFF.md`（本文件不写字、也不该有签字行）。",
        "",
        "## 0. 摘取口径（可复核）",
        "",
        "对每个 case 真跑 `BenchmarkCase.run()`（内部真调 `classify_authz_diff` / "
        "`evidence_to_finding`），记录三样东西：",
        "",
        "1. **结论**：b04 取 case 声明的 `expect`；b02 取工具 verdict；缺观测时取 finding 状态。",
        "2. **规则视图**：用证据组自己的 `expected_delta.evaluate(baseline, payload)` 判"
        "「声明判据是否在真实观测上成立」、护栏是否触发。",
        "3. **观测视图**：两侧状态码 / 响应体字节 / sha 是否不同（naive 差异规则）。",
        "",
        "入选条件（写死）：`结论 ∉ {bypass, confirmed}` 且（判据成立 ∨ 观测有差异 ∨ 观测不可得）。",
        "",
    ]
    if scores:
        lines += [
            "基线快照：" + "、".join(f"`{sid}`={scores[sid]}" for sid in SUITE_IDS if scores.get(sid) is not None),
            "",
        ]
    lines += [
        "## 1. 候选总表",
        "",
        "| # | case | suite | 结论 | 观测（状态码 / 字节） | 规则视图 | 得分 | 人工结论 |",
        "|---|---|---|---|---|---|---:|---|",
    ]
    for idx, row in enumerate(cand["candidates"], 1):
        raw, rule = row["raw"], row["rule"]
        obs = ("不可观测" if not raw["observable"]
               else f"{_short(raw['status_pair'][0])}→{_short(raw['status_pair'][1])} / "
                    f"{raw['body_bytes'][0]}B→{raw['body_bytes'][1]}B")
        rule_cell = ("不适用" if not rule.get("applicable", True)
                     else "不可复核" if not rule["evaluable"]
                     else ("判据成立" if rule["rule_sees_delta"] else "判据不成立")
                          + ("+护栏触发" if rule["blocked_by_guard"] else ""))
        lines.append(
            f"| {idx} | `{row['case']}` | {row['suite']} | `{row['conclusion']}` | {obs} | {rule_cell} "
            f"| {row['score']} | （待人填） |"
        )
    lines += ["", "## 2. 逐条明细", ""]
    for idx, row in enumerate(cand["candidates"], 1):
        raw, rule = row["raw"], row["rule"]
        lines += [
            f"### {idx}. `{row['case']}` · {row['suite']} · 结论 `{row['conclusion']}`",
            "",
            f"- 用例声明：{row['description']}",
            f"- 观测：状态码 {_short(raw['status_pair'][0] if raw['observable'] else None)} / "
            f"{_short(raw['status_pair'][1] if raw['observable'] else None)}"
            + (f"；响应体 {raw['body_bytes'][0]}B / {raw['body_bytes'][1]}B"
               f"（sha {raw['sha_pair'][0]} / {raw['sha_pair'][1]}）" if raw["observable"] else "；缺载荷侧观测"),
            (f"- 工具结论：`{row['verdict']}`（confidence {row['tool_confidence']}，"
             f"same_resource={row['same_resource']}）" if row["verdict"] != "unjudged"
             else "- 工具结论：未跑判定层（缺一侧探针，只有单边观测）"),
            (f"- finding：`{row['finding_status']}`（confidence {row['finding_confidence']}）"
             if row["finding_status"] != "unjudged"
             else "- finding：该 suite 不产出 finding（只做判定层对照）"),
            f"- 规则视图：{_rule_line(row)}",
            f"- 用例得分：{row['score']}（1.0 = 未产出 confirmed/bypass）",
        ]
        if row["reason"]:
            lines.append(f"- 工具理由：{row['reason']}")
        if row["negative"]:
            lines.append("- 负结论： " + "；".join(f"`{item}`" for item in row["negative"]))
        lines += ["", "**为什么值得人工确认**", ""]
        lines += [f"- {hint}" for hint in _hints(row)]
        lines += [
            "",
            "**要人回答的问题**",
            "",
            f"1. 这条 `{row['conclusion']}` 落到真实报告里，是「报了假洞」（误报）还是「真差异被降级/压掉」？",
            "2. 若判真差异：还缺哪条观测（`identity_url` / `markers_b` / 业务字段）才能升级成 finding？",
            "3. 若判真误报：问题出在判据口径、护栏条件，还是 confidence 阈值？",
            "",
            "**人工结论**：______（真误报 / 真差异 / 待复测，由人填写）",
            "",
            "---",
            "",
        ]
    lines += ["## 3. 控制组（有差异信号之前就被否掉，不进候选）", ""]
    if cand["controls"]:
        lines += ["| case | suite | 结论 | 为什么不算候选 |", "|---|---|---|---|"]
        for row in cand["controls"]:
            raw = row["raw"]
            why = ("结论是真实差异（bypass/confirmed），不是误报候选" if row["conclusion"] not in BENIGN_CONCLUSIONS
                   else "观测两侧完全一致，规则层没有看到任何差异")
            obs = ("不可观测" if not raw["observable"]
                   else f"{_short(raw['status_pair'][0])}→{_short(raw['status_pair'][1])}")
            lines.append(f"| `{row['case']}` | {row['suite']} | `{row['conclusion']}`（{obs}） | {why} |")
    else:
        lines.append("（无）")
    lines += [
        "",
        "## 4. 复现",
        "",
        "```bash",
        "cd ai-platform",
        "python -m app.bench.run_baseline --out ../docs/evidence/baseline-20261214-b.json \\",
        "    --verify-against ../docs/evidence/baseline-20261214-a.json \\",
        "    --fp-out ../docs/evidence/fp-candidates-20261214.md",
        "```",
        "",
        "候选清单是脚本从真实 case 结果里摘的：换一次基线重跑，条目与观测数字应完全一致"
        "（`b02`/`b04` 全部是常量 fixture，不联网、不用时间/随机）。",
        "",
    ]
    return "\n".join(lines)


# ------------------------------------------------------------------ CLI
def _default_out() -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
    return REPO_ROOT / "docs" / "evidence" / f"baseline-{stamp}.json"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.bench.run_baseline",
        description="S1-09：跑 B 系列 8 套 suite，产出 baseline json（+ 可选误报候选清单）",
    )
    parser.add_argument("--out", default=None,
                        help="落盘路径（默认 <repo>/docs/evidence/baseline-<UTC YYYYMMDD-HHMM>.json）")
    parser.add_argument("--json", action="store_true",
                        help="把 json 打到 stdout；单独用时不落盘（避免多出基线文件）")
    parser.add_argument("--verify-against", default=None, metavar="PATH",
                        help="与既有基线逐 suite 比 score，结论写进 meta.determinism")
    parser.add_argument("--fp-out", default=None, metavar="PATH",
                        help="把误报候选清单写成 markdown（人工核 FP 用）")
    args = parser.parse_args(argv)

    prev, prev_name = None, None
    if args.verify_against:
        prev_path = Path(args.verify_against)
        prev = json.loads(prev_path.read_text(encoding="utf-8"))
        prev_name = prev_path.name

    data = asyncio.run(collect(prev, prev_name))
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"

    out_path = Path(args.out) if args.out else (None if args.json else _default_out())
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")

    fp_note = ""
    if args.fp_out:
        candidates = asyncio.run(collect_fp_candidates())
        fp_path = Path(args.fp_out)
        fp_path.parent.mkdir(parents=True, exist_ok=True)
        fp_path.write_text(render_fp_md(candidates, data), encoding="utf-8")
        fp_note = f" fp_out={fp_path} candidates={candidates['candidate_count']}"

    if args.json:
        sys.stdout.write(text)
    meta = data["meta"]
    scores = {sid: data[sid]["score"] for sid in SUITE_IDS if sid in data}
    print(
        f"[run_baseline] suites={meta['suite_count']} scores={scores} "
        f"out={out_path or '(stdout only)'} determinism={meta['determinism']['identical']}"
        f"{fp_note}",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
