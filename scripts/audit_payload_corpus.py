#!/usr/bin/env python
"""P4-05 语料审计：把 681/211 从「两个数字」变成可复算的结论。

门禁 ``c_P4_05`` 只数 JSON 里的两样东西::

    verified = (verified is True) or (state == "verified")   >= 300
    negative = (state == "negative")                         >= 100

这两行数字本身没有约束力：把 681 条 verified 的 payload 换成乱码、把
``negative_reason`` 换成别的字符串，门禁照样 PASS。所以本脚本做的是**复算**，
而不是再数一遍：

1. **计数**——从语料重新数 verified / negative / seeded，并把 ``state`` 与
   ``verified`` 布尔位交叉核对（互相矛盾的条目单列 ``flag_state_conflicts``）。
2. **交叉复核 verified**——把每条 ``state == "verified"`` 的条目重新喂回
   ``scripts/gen_payload_corpus.py`` 里**该类自己的**离线校验器：``_VALIDATORS``
   按 class 分派、``decode`` 还原、``_waf_blocked`` 闸门的顺序与 ``validate_entry``
   逐字一致，算法没有在这里重写一行。复核不过的进 ``suspects``——这是「标签不是
   随手写的」唯一能拿出来的证据。
3. **复算 negative**——``state == "negative"`` 的条目重新跑校验器，判死理由必须
   逐字相同；不同的进 ``negative_reason_mismatch``（reason 漂移说明校验器改过而
   语料没重生成）。
4. **五维 precondition 覆盖率**——``sink`` / ``quote`` / ``error_visible`` / ``waf``
   / ``bypass_hint`` 逐维复算，不只看「有没有 precondition 这个键」，还看每一维的
   取值是否落在生成脚本的合法域里（P4-03 允许缺失上限 5%）。
5. **挂接证据**——用 ``app.payload.payload_dict.build_index()`` 真编一次四维索引，
   按 class 统计条目数（并同它的 ``coverage_by_class`` 对账），再用 ``lookup()``
   做一次探针查询。语料能不能被下游查到，是「挂进证据链」与「只是躺在磁盘上」的
   分界线：索引编不进去，681 条就只是一个文件体积。

产物：``docs/evidence/p4-05-corpus-audit.json``（真跑写出来的，不是手抄）。

退出码
------
- ``0``：``verified >= 300``、``negative >= 100``、``suspects`` 为空；
- ``1``：上述三条任一不成立（审计不通过）；
- ``2``：语料读不到、生成脚本/字典模块加载失败（读不到就是 FAIL，绝不当 PASS）。

``negative_reason`` 漂移不进退出码（卡片的退出条件只写了那三条），但会进
``negative_reason_match`` / ``warnings``，报告层不许把它当无事发生。

用法（仓库根目录）::

    python scripts/audit_payload_corpus.py
    python scripts/audit_payload_corpus.py --corpus tmp/c.json --out tmp/a.json
    python scripts/audit_payload_corpus.py --no-write --quiet
"""
from __future__ import annotations

import argparse
import dataclasses
import datetime
import hashlib
import importlib.util
import json
import pathlib
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
GEN_PATH = ROOT / "scripts" / "gen_payload_corpus.py"
PAYLOAD_DICT_PATH = ROOT / "ai-platform" / "app" / "payload" / "payload_dict.py"
DEFAULT_CORPUS = ROOT / "data" / "payload-corpus" / "corpus-20261214.json"
DEFAULT_OUT = ROOT / "docs" / "evidence" / "p4-05-corpus-audit.json"

#: P4-05 的硬阈值（与 ``acceptance_gate.c_P4_05`` 同源口径）
MIN_VERIFIED = 300
MIN_NEGATIVE = 100
#: 五维覆盖率下限（与 P4-03 的口径一致，允许 5% 缺维）
MIN_FIVE_DIM_COVERAGE = 0.95
#: 报告里 suspects / mismatch 的采样上限（全量计数另给 total 字段）
SUSPECT_LIMIT = 20

#: 一条「拿整条语料 → (是否可用, 原因)」，与生成脚本的 ``validate_entry`` 同签名
Validator = Callable[[Mapping[str, Any]], "tuple[bool, str]"]


# --------------------------------------------------------------------------
# 模块装载：三个真源都不复制，只按路径 import
# --------------------------------------------------------------------------
def load_module(path: pathlib.Path, name: str):
    """按文件路径装载单文件模块（``scripts/`` 不是包，不能直接 import）。

    ``sys.modules`` 里必须先登记再 exec：``@dataclass`` 处理类时是按
    ``cls.__module__`` 回查模块字典的，没登记就会在装饰器里炸掉（而不是在这里）。
    """
    if not path.is_file():
        raise FileNotFoundError(f"模块不存在：{path}")
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法装载模块：{path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module


def load_generator():
    """``scripts/gen_payload_corpus.py``：十个离线校验器的唯一真源。"""
    return load_module(GEN_PATH, "gen_payload_corpus")


def load_payload_dict():
    """``app.payload.payload_dict``：``build_index`` / ``lookup`` 的唯一真源。"""
    return load_module(PAYLOAD_DICT_PATH, "aias_payload_dict")


def read_corpus(path: pathlib.Path) -> list[dict]:
    """按门禁同一口径解析语料：JSON 数组，或 dict 里的 list 值。"""
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    items: list[dict] = []
    if isinstance(data, dict):
        for value in data.values():
            if isinstance(value, list):
                items.extend(x for x in value if isinstance(x, dict))
    return items


def write_report(path: pathlib.Path, report: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )


# --------------------------------------------------------------------------
# 生成脚本的校验器 → 按 class 分派的复核器（真调，不重写）
# --------------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class CorpusSpec:
    """复算需要的全部常量，全部来自生成脚本 / payload 字典，本文件不留副本。"""

    classes: tuple[str, ...]
    sink_of: dict[str, str]
    precondition_keys: tuple[str, ...]
    quote_states: tuple[str, ...]
    wafs: tuple[str, ...]
    bypass_hints: tuple[str, ...]
    states: tuple[str, ...]
    coverage_by_class: Callable[[Mapping[Any, Any]], dict[str, int]]


def load_spec(gen=None, pdd=None) -> CorpusSpec:
    """把生成脚本与字典里的常量抓成一束（别名/取值域全部指向活对象）。"""
    gen = gen or load_generator()
    pdd = pdd or load_payload_dict()
    return CorpusSpec(
        classes=tuple(gen.VULN_CLASSES),
        sink_of=dict(gen.SINK_OF),
        precondition_keys=tuple(gen.PRECONDITION_KEYS),
        quote_states=tuple(gen.QUOTE_STATES),
        wafs=tuple(gen.WAFS),
        bypass_hints=tuple(gen.BYPASS_HINTS),
        states=tuple(gen.STATES),
        coverage_by_class=pdd.coverage_by_class,
    )


def build_validators(gen=None) -> dict[str, Validator]:
    """把生成脚本的离线校验器包成 ``class -> (entry -> (ok, reason))``。

    算法真源就是 ``gen._VALIDATORS[cls]``；这里只做两件事：

    - 按 ``validate_entry`` 的同款顺序把 ``decode`` 与 ``_waf_blocked`` 串起来
      （WAF 黑名单是 negative 的一半来源，漏了它负例就复算不出来）；
    - 把 class 绑到闭包上：拿 sqli 的算法去验 xss 的条目会被 ``class_mismatch``
      直接判死，而不是悄悄通过。
    """
    gen = gen or load_generator()
    table: dict[str, Validator] = {}
    for cls, raw in dict(gen._VALIDATORS).items():
        def run(entry, _cls=cls, _raw=raw):
            if not isinstance(entry, Mapping):
                return False, f"entry_not_mapping:{type(entry).__name__}"
            if entry.get("class") != _cls:
                return False, f"class_mismatch:{_cls}"
            try:
                gen.validate_schema(entry)
            except ValueError as exc:
                return False, f"schema_invalid:{exc}"
            dec = gen.decode(str(entry.get("payload", "")))
            reason = _raw(dec, dict(entry))
            if reason:
                return False, reason
            blocked = gen._waf_blocked(dec, entry)
            if blocked:
                return False, blocked
            return True, ""

        run.__name__ = f"validate_{cls}"
        run.__doc__ = (
            f"{cls} -> {getattr(raw, '__name__', 'validator')}() "
            "(from scripts/gen_payload_corpus.py)"
        )
        setattr(run, "source", getattr(raw, "__name__", repr(raw)))
        table[cls] = run
    return table


def validator_table(validators: Mapping[str, Validator]) -> dict[str, str]:
    """``class -> 生成脚本里被调用的函数名``：报告里用它证明「真调了」。"""
    return {cls: str(getattr(fn, "source", "?")) for cls, fn in validators.items()}


# --------------------------------------------------------------------------
# 复算：计数 / 五维覆盖 / 交叉复核
# --------------------------------------------------------------------------
def state_of(item: Mapping[str, Any]) -> str:
    value = item.get("state")
    return "" if value is None else str(value).strip().lower()


def count_states(items: Sequence[Mapping[str, Any]], spec: CorpusSpec) -> dict:
    """重数 verified / negative / seeded（口径与门禁逐字一致）。"""
    states = {name: 0 for name in spec.states}
    for it in items:
        s = state_of(it)
        states[s] = states.get(s, 0) + 1
    return {
        "total": len(items),
        "verified": sum(
            1 for it in items if it.get("verified") is True or state_of(it) == "verified"
        ),
        "negative": sum(1 for it in items if state_of(it) == "negative"),
        "seeded": sum(1 for it in items if state_of(it) == "seeded"),
        "states": states,
    }


def flag_state_conflicts(
    items: Sequence[Mapping[str, Any]], limit: int = SUSPECT_LIMIT
) -> tuple[list[dict], int]:
    """``state`` 与 ``verified`` 布尔位互相矛盾的条目（标签自相矛盾）。"""
    found: list[dict] = []
    total = 0
    for it in items:
        s, flag = state_of(it), it.get("verified")
        if s == "verified" and flag is not True:
            why = "state=verified but verified is not True"
        elif s != "verified" and flag is True:
            why = f"verified is True but state={s or 'missing'}"
        else:
            continue
        total += 1
        if len(found) < limit:
            found.append({"id": it.get("id"), "class": it.get("class"), "why": why})
    return found, total


def precondition_coverage(items: Sequence[Mapping[str, Any]], spec: CorpusSpec) -> dict:
    """五维 precondition 覆盖率复算：齐备 + 每一维取值落在合法域里。"""
    by_dim = {dim: 0 for dim in spec.precondition_keys}
    full = 0
    sink_ok = 0
    deficient: list[Any] = []
    allowed_hints = set(spec.bypass_hints)
    for it in items:
        pre = it.get("precondition")
        if not isinstance(pre, Mapping):
            deficient.append(it.get("id"))
            continue
        for dim in spec.precondition_keys:
            if dim in pre:
                by_dim[dim] += 1
        cls = str(it.get("class", ""))
        if pre.get("sink") == spec.sink_of.get(cls):
            sink_ok += 1
        hints = pre.get("bypass_hint")
        good = (
            all(dim in pre for dim in spec.precondition_keys)
            and pre.get("sink") == spec.sink_of.get(cls)
            and pre.get("quote") in spec.quote_states
            and isinstance(pre.get("error_visible"), bool)
            and pre.get("waf") in spec.wafs
            and isinstance(hints, list)
            and bool(hints)
            and len(set(hints)) == len(hints)
            and set(hints) <= allowed_hints
        )
        if good:
            full += 1
        else:
            deficient.append(it.get("id"))
    total = len(items)
    ratio = (full / total) if total else 0.0
    return {
        "ratio": round(ratio, 6),
        "full": full,
        "total": total,
        "by_dim": by_dim,
        "sink_matches_class": sink_ok,
        "deficient_total": len(deficient),
        "deficient_sample": deficient[:5],
        "min_ratio": MIN_FIVE_DIM_COVERAGE,
        "ok": bool(total) and ratio >= MIN_FIVE_DIM_COVERAGE,
    }


def _recheck(
    items: Sequence[Mapping[str, Any]],
    validators: Mapping[str, Validator],
    wanted: str,
    limit: int,
) -> tuple[list[dict], int, int]:
    """对某一 state 的条目重跑校验器。返回 ``(样本, 异常总数, 复核条数)``。"""
    found: list[dict] = []
    total = 0
    checked = 0
    for it in items:
        if state_of(it) != wanted:
            continue
        checked += 1
        cls = str(it.get("class", ""))
        validator = validators.get(cls)
        if validator is None:
            ok, reason = False, f"no_validator_for_class:{cls}"
        else:
            try:
                ok, reason = validator(it)
            except Exception as exc:  # 校验器自己崩了也是 suspect，不许静默跳过
                ok, reason = False, f"validator_crashed:{type(exc).__name__}:{exc}"
        if wanted == "negative":
            if ok:
                total += 1
                if len(found) < limit:
                    found.append({
                        "id": it.get("id"),
                        "class": cls,
                        "expected": it.get("negative_reason", ""),
                        "actual": "validator_passed",
                    })
                continue
            if reason != it.get("negative_reason", ""):
                total += 1
                if len(found) < limit:
                    found.append({
                        "id": it.get("id"),
                        "class": cls,
                        "expected": it.get("negative_reason", ""),
                        "actual": reason,
                    })
            continue
        if not ok:
            total += 1
            if len(found) < limit:
                found.append({
                    "id": it.get("id"),
                    "class": cls,
                    "state": wanted,
                    "reason": reason,
                    "payload_head": str(it.get("payload", ""))[:60],
                })
    return found, total, checked


def recheck_verified(
    items: Sequence[Mapping[str, Any]],
    validators: Mapping[str, Validator],
    limit: int = SUSPECT_LIMIT,
) -> tuple[list[dict], int, int]:
    """``state == "verified"`` 逐条重跑该类校验器 —— suspects 的唯一来源。"""
    return _recheck(items, validators, "verified", limit)


def recheck_negative(
    items: Sequence[Mapping[str, Any]],
    validators: Mapping[str, Validator],
    limit: int = SUSPECT_LIMIT,
) -> tuple[list[dict], int, int]:
    """``state == "negative"`` 重跑并比对 ``negative_reason`` 是否逐字相同。"""
    return _recheck(items, validators, "negative", limit)


def recheck_seeded(
    items: Sequence[Mapping[str, Any]],
    validators: Mapping[str, Validator],
    limit: int = SUSPECT_LIMIT,
) -> tuple[list[dict], int, int]:
    """``state == "seeded"``（chunked/hpp 这类传输层变形）也必须过静态校验。"""
    return _recheck(items, validators, "seeded", limit)


# --------------------------------------------------------------------------
# 挂接：build_index / coverage_by_class / lookup 三处真跑
# --------------------------------------------------------------------------
def hook_report(
    items: Sequence[Mapping[str, Any]],
    index: Mapping[Any, Any],
    spec: CorpusSpec,
    lookup: Callable[..., list] | None = None,
) -> tuple[dict, dict]:
    """编索引 → 按 class 计数 → 与 ``coverage_by_class`` 对账 → 探针查询。"""
    lookup_fn = lookup or load_payload_dict().lookup
    by_class: dict[str, int] = {}
    in_index = 0
    for key, bucket in index.items():
        name = str(key[0]) if isinstance(key, tuple) and key else ""
        n = len(bucket) if isinstance(bucket, (list, tuple)) else 1
        by_class[name] = by_class.get(name, 0) + n
        in_index += n
    present = {k: v for k, v in sorted(by_class.items()) if v}
    absent = sorted(set(spec.classes) - set(present))

    drift: dict[str, dict] = {}
    try:
        official = dict(spec.coverage_by_class(index))
    except Exception as exc:  # 字典侧崩了也要留痕，不能让报告看起来干净
        official, drift["_error"] = {}, {"error": f"{type(exc).__name__}: {exc}"}
    for name, n in present.items():
        if name in official and official[name] != n:
            drift[name] = {"audit": n, "payload_dict": official[name]}

    def ctx_for(cls: str) -> dict:
        for it in items:
            if str(it.get("class", "")) != cls:
                continue
            ctx = it.get("context")
            if isinstance(ctx, Mapping):
                return {d: ctx[d] for d in ("sink", "quote") if d in ctx}
        return {}

    probe: dict[str, Any] = {
        "class": None, "context": {}, "hits": 0, "sample_ids": [],
        "all_classes": {}, "zero_classes": [],
    }
    if present:
        ranked = sorted(present.items(), key=lambda kv: (-kv[1], kv[0]))
        cls = ranked[0][0]
        ctx = ctx_for(cls)
        try:
            hits = lookup_fn(index, cls, ctx)
        except Exception as exc:
            probe["error"] = f"{type(exc).__name__}: {exc}"
            hits = []
        probe.update({
            "class": cls,
            "context": ctx,
            "hits": len(hits),
            "sample_ids": [h.get("id") for h in hits[:3] if isinstance(h, Mapping)],
        })
        all_classes: dict[str, int] = {}
        for name in present:
            try:
                all_classes[name] = len(lookup_fn(index, name, ctx_for(name)))
            except Exception:
                all_classes[name] = -1
        probe["all_classes"] = all_classes
        probe["zero_classes"] = sorted(n for n, v in all_classes.items() if v <= 0)

    index_info = {
        "total_in_index": in_index,
        "matches_item_count": in_index == len(items),
        "absent_classes": absent,
        "drift_vs_coverage_by_class": drift,
    }
    return present, {"index": index_info, "lookup_probe": probe}


# --------------------------------------------------------------------------
# 纯函数审计：audit(items, validators, index) -> dict
# --------------------------------------------------------------------------
def _now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def audit(
    items: Iterable[Mapping[str, Any]],
    validators: Mapping[str, Validator],
    index: Mapping[Any, Any],
    *,
    spec: CorpusSpec | None = None,
    min_verified: int = MIN_VERIFIED,
    min_negative: int = MIN_NEGATIVE,
    suspect_limit: int = SUSPECT_LIMIT,
    corpus_label: str = "",
) -> dict:
    """复算一份语料并返回报告字典（不读写磁盘，测试直接拿它断言）。

    ``validators`` 必须是按 class 分派的**生成脚本校验器**（``build_validators``
    的产物）；``index`` 必须是 ``payload_dict.build_index`` 的产物。这两个参数
    故意不做默认值：审计报告能成立的前提就是「真调了那两个东西」。
    """
    spec = spec or load_spec()
    rows = [it for it in items if isinstance(it, Mapping)]
    counts = count_states(rows, spec)
    coverage = precondition_coverage(rows, spec)
    suspects, suspects_total, verified_checked = recheck_verified(
        rows, validators, suspect_limit
    )
    mismatch, mismatch_total, negative_checked = recheck_negative(
        rows, validators, suspect_limit
    )
    seeded_bad, seeded_total, seeded_checked = recheck_seeded(rows, validators, suspect_limit)
    conflicts, conflict_total = flag_state_conflicts(rows, suspect_limit)
    index_by_class, hook = hook_report(rows, index, spec)

    checks = {
        "verified_ge_min": counts["verified"] >= min_verified,
        "negative_ge_min": counts["negative"] >= min_negative,
        "no_suspects": not suspects_total,
    }
    passed = all(checks.values())

    warnings: list[str] = []
    if mismatch_total:
        warnings.append(f"negative_reason_mismatch:{mismatch_total}")
    if seeded_total:
        warnings.append(f"seeded_failures:{seeded_total}")
    if conflict_total:
        warnings.append(f"flag_state_conflicts:{conflict_total}")
    if not coverage["ok"]:
        warnings.append(f"five_dim_coverage:{coverage['ratio']}")
    if not hook["index"]["matches_item_count"]:
        warnings.append(f"index_total:{hook['index']['total_in_index']}!=total")
    if hook["index"]["drift_vs_coverage_by_class"]:
        warnings.append("index_counts_drift_vs_payload_dict")
    if hook["lookup_probe"]["zero_classes"]:
        warnings.append(f"lookup_zero:{hook['lookup_probe']['zero_classes']}")

    report: dict[str, Any] = {
        "tool": "scripts/audit_payload_corpus.py",
        "card": "P4-05",
        "generated_at": _now(),
        "corpus": corpus_label,
        "total": counts["total"],
        "verified": counts["verified"],
        "negative": counts["negative"],
        "seeded": counts["seeded"],
        "suspects": suspects,
        "negative_reason_mismatch": mismatch,
        "precondition_coverage": coverage,
        "index_by_class": index_by_class,
        "lookup_probe": hook["lookup_probe"],
        "pass": passed,
        "thresholds": {
            "min_verified": min_verified,
            "min_negative": min_negative,
            "min_five_dim_coverage": MIN_FIVE_DIM_COVERAGE,
        },
        "checks": checks,
        "states": counts["states"],
        "suspects_total": suspects_total,
        "negative_reason_mismatch_total": mismatch_total,
        "negative_reason_match": mismatch_total == 0,
        "seeded_failures": seeded_bad,
        "seeded_failures_total": seeded_total,
        "flag_state_conflicts": conflicts,
        "flag_state_conflicts_total": conflict_total,
        "rechecked": {
            "verified": verified_checked,
            "negative": negative_checked,
            "seeded": seeded_checked,
        },
        "validator_table": validator_table(validators),
        "index": hook["index"],
        "warnings": warnings,
    }
    return report


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def _label(path: pathlib.Path) -> str:
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return path.resolve().as_posix()


def _sha256(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def _summary(report: Mapping[str, Any]) -> str:
    return (
        "P4-05 corpus audit: total={total} verified={verified} negative={negative} "
        "seeded={seeded} suspects={suspects} negative_reason_mismatch={mismatch} "
        "five_dim={cov} pass={ok}"
    ).format(
        total=report["total"],
        verified=report["verified"],
        negative=report["negative"],
        seeded=report["seeded"],
        suspects=report["suspects_total"],
        mismatch=report["negative_reason_mismatch_total"],
        cov=report["precondition_coverage"]["ratio"],
        ok=report["pass"],
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="P4-05 payload 语料可复算审计")
    ap.add_argument("--corpus", default=str(DEFAULT_CORPUS), help="语料文件（默认 data/payload-corpus）")
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="报告输出（默认 docs/evidence）")
    ap.add_argument("--min-verified", type=int, default=MIN_VERIFIED, help="verified 下限")
    ap.add_argument("--min-negative", type=int, default=MIN_NEGATIVE, help="negative 下限")
    ap.add_argument("--no-write", action="store_true", help="只算不写报告")
    ap.add_argument("--quiet", action="store_true", help="不打印摘要")
    args = ap.parse_args(argv)

    corpus_path = pathlib.Path(args.corpus)
    out_path = pathlib.Path(args.out)
    try:
        items = read_corpus(corpus_path)
        gen = load_generator()
        pdd = load_payload_dict()
        spec = load_spec(gen, pdd)
        validators = build_validators(gen)
        index = pdd.build_index(items)
    except Exception as exc:  # 读不到/加载不了就是 FAIL(2)，绝不当 PASS
        print(f"ERROR: cannot audit corpus: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    if not items:
        print(f"ERROR: corpus {corpus_path} has no items", file=sys.stderr)
        return 2

    report = audit(
        items,
        validators,
        index,
        spec=spec,
        min_verified=args.min_verified,
        min_negative=args.min_negative,
        corpus_label=_label(corpus_path),
    )
    try:
        report["corpus_sha256"] = _sha256(corpus_path)
        report["corpus_bytes"] = corpus_path.stat().st_size
    except OSError as exc:
        report["corpus_sha256"] = f"unreadable:{exc}"
        report["corpus_bytes"] = 0

    if not args.no_write:
        write_report(out_path, report)
        if not args.quiet:
            print(f"written: {_label(out_path)}")
    if not args.quiet:
        print(_summary(report))
    if report["suspects_total"]:
        head = ", ".join(str(s.get("id")) for s in report["suspects"][:5])
        print(f"ERROR: suspects={report['suspects_total']} e.g. {head}", file=sys.stderr)
    for line in report["warnings"]:
        print(f"WARN: {line}", file=sys.stderr)
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
