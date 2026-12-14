"""P4-02 语料库 + P4-05 校验结论的验收测试。

四件事必须被钉住：

1. **格式**——门禁（``c_P4_02`` / ``c_P4_05`` / ``c_P4_03``）只按 JSON 结构数数，
   所以条数、``id`` 唯一性、``precondition`` 五维齐备率要能独立复算；
2. **state 不是编出来的**——``verified`` / ``negative`` 必须能被生成脚本里的离线
   校验器**重跑复现**（reason 逐字相同），否则 P4-05 的 681/211 就只是两行数字；
3. **确定性**——同 seed 重跑产出逐条相同的 ``(id, payload)`` 序列；
4. **反例**——非法 class、缺 ``precondition`` 的条目必须被 schema 校验器拒掉，
   不然"测试通过"和"数据合法"之间没有关系。

断言消息里只放计数和首个反例的 id，不把 1500 条灌进报错。
"""
from __future__ import annotations

import importlib.util
import json
import pathlib
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
CORPUS_GLOB = "data/payload*/*.json"
CORPUS_FILE = ROOT / "data" / "payload-corpus" / "corpus-20261214.json"
GEN_SCRIPT = ROOT / "scripts" / "gen_payload_corpus.py"

MIN_ENTRIES = 1425          # 1500 - 5%
MIN_VERIFIED = 300
MIN_NEGATIVE = 100
MIN_DISTINCT = 1400
MIN_COVERAGE = 0.95
FIVE_DIMS = ("sink", "quote", "error_visible", "waf", "bypass_hint")


def _load_gen():
    """把生成脚本当模块加载（它是 scripts/ 下的单文件，不进 app 包）。"""
    spec = importlib.util.spec_from_file_location("gen_payload_corpus", GEN_SCRIPT)
    assert spec and spec.loader, f"cannot load {GEN_SCRIPT}"
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


GEN = _load_gen()


def _read_items(path: pathlib.Path) -> list[dict]:
    """按门禁同样的口径解析：JSON 数组，或 dict 里的 list 值。"""
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    items: list[dict] = []
    for value in data.values():
        if isinstance(value, list):
            items.extend(x for x in value if isinstance(x, dict))
    return items


@pytest.fixture(scope="module")
def corpus() -> list[dict]:
    assert CORPUS_FILE.exists(), f"语料文件缺失：{CORPUS_FILE}"
    return _read_items(CORPUS_FILE)


@pytest.fixture(scope="module")
def rebuilt() -> list[dict]:
    """用同一 seed 在进程内重建一份（确定性 + state 复现都用它）。"""
    return GEN.build_corpus(count=GEN.DEFAULT_COUNT, seed=GEN.DEFAULT_SEED)


# ------------------------------------------------------------------ 条数与格式
def test_corpus_has_enough_entries(corpus: list[dict]) -> None:
    assert len(corpus) >= MIN_ENTRIES, f"only {len(corpus)} entries"
    assert len(corpus) == GEN.DEFAULT_COUNT


def test_corpus_file_matches_gate_glob() -> None:
    """门禁按 data/payload*/*.json 聚合，文件必须落在那个位置。"""
    matched = [p for p in ROOT.glob(CORPUS_GLOB) if p.is_file()]
    assert CORPUS_FILE in matched, f"corpus not under {CORPUS_GLOB}"
    total = sum(len(_read_items(p)) for p in matched)
    assert total >= MIN_ENTRIES, f"gate would see {total} entries"


def test_ids_are_unique_and_well_formed(corpus: list[dict]) -> None:
    ids = [it.get("id") for it in corpus]
    assert len(set(ids)) == len(ids), "duplicate id in corpus"
    bad = [i for i in ids if not isinstance(i, str) or "-" not in i]
    assert not bad, f"malformed ids: {bad[:3]}"
    for it in corpus:
        assert it["id"].startswith(it["class"] + "-"), it["id"]


def test_classes_allowed_and_sink_consistent(corpus: list[dict]) -> None:
    allowed = set(GEN.VULN_CLASSES)
    seen = {it["class"] for it in corpus}
    assert seen <= allowed, f"illegal classes: {sorted(seen - allowed)[:3]}"
    assert seen == allowed, f"missing classes: {sorted(allowed - seen)[:3]}"
    drift = [it["id"] for it in corpus if GEN.SINK_OF[it["class"]] != it["sink"]]
    assert not drift, f"sink drifted from class: {drift[:3]}"


# ------------------------------------------------------- precondition 五维覆盖
def test_precondition_coverage(corpus: list[dict]) -> None:
    tagged = sum(
        1 for it in corpus
        if isinstance(it.get("precondition"), dict) and it["precondition"]
    )
    cov = tagged / len(corpus)
    assert cov >= MIN_COVERAGE, f"coverage {cov:.1%}"


def test_precondition_five_dims_complete(corpus: list[dict]) -> None:
    """P4-03 的第五维 bypass_hint 必须真在——缺维的只有允许的 5%。"""
    full = 0
    allowed_hints = set(GEN.BYPASS_HINTS)
    for it in corpus:
        pre = it.get("precondition")
        if not isinstance(pre, dict) or any(k not in pre for k in FIVE_DIMS):
            continue
        hints = pre["bypass_hint"]
        if not isinstance(hints, list) or not hints or not set(hints) <= allowed_hints:
            continue
        full += 1
    ratio = full / len(corpus)
    assert ratio >= MIN_COVERAGE, f"five-dim completeness {ratio:.1%}"


def test_context_mirrors_five_dims(corpus: list[dict]) -> None:
    """context 里必须有五维标量镜像。

    ``app.payload.payload_dict.index_key()`` 只读 ``context``（它的 SEED_ENTRIES 就是
    这个写法）。镜像缺了，语料在四维索引里全落 ``unset``，查库会静默查不到——语料
    就只剩门禁里那两行数字。
    """
    bad: list[str] = []
    for it in corpus:
        ctx, pre = it["context"], it["precondition"]
        if any(dim not in ctx for dim in FIVE_DIMS):
            bad.append(it["id"])
            continue
        if (ctx["sink"] != pre["sink"] or ctx["quote"] != pre["quote"]
                or ctx["waf"] != pre["waf"]
                or ctx["error_visible"] != pre["error_visible"]
                or ctx["bypass_hint"] not in pre["bypass_hint"]):
            bad.append(it["id"])
    assert not bad, f"context mirror drift: {bad[:3]}"


# ------------------------------------------------ state 必须来自真校验（P4-05）
def test_verified_entries_are_consistent(corpus: list[dict]) -> None:
    bad = [
        it["id"] for it in corpus
        if it["state"] == "verified"
        and (it.get("verified") is not True
             or not str(it.get("evidence_id", "")).startswith("local-validate:"))
    ]
    assert not bad, f"verified without evidence: {bad[:3]}"


def test_negative_entries_carry_reason(corpus: list[dict]) -> None:
    bad = [
        it["id"] for it in corpus
        if it["state"] == "negative"
        and (not it.get("negative_reason") or it.get("verified") is not False)
    ]
    assert not bad, f"negative without reason: {bad[:3]}"


def test_non_verified_entries_have_no_evidence(corpus: list[dict]) -> None:
    bad = [
        it["id"] for it in corpus
        if it["state"] != "verified" and (it.get("verified") is True or it.get("evidence_id"))
    ]
    assert not bad, f"evidence leaked into {bad[:3]}"


def test_verified_and_negative_thresholds(corpus: list[dict]) -> None:
    verified = sum(
        1 for it in corpus
        if it.get("verified") is True or str(it.get("state")) == "verified"
    )
    negative = sum(1 for it in corpus if str(it.get("state")) == "negative")
    assert verified >= MIN_VERIFIED, f"verified={verified} < {MIN_VERIFIED}"
    assert negative >= MIN_NEGATIVE, f"negative={negative} < {MIN_NEGATIVE}"


def test_states_reproduce_from_validators(corpus: list[dict]) -> None:
    """重跑离线校验器：verified 必须仍通过，negative 必须仍被同一原因判死。"""
    checked = {"verified": 0, "negative": 0, "seeded": 0}
    for it in corpus:
        ok, reason = GEN.validate_entry(it)
        state = it["state"]
        if state == "verified":
            assert ok, f"{it['id']} verified but validator says {reason}"
            checked["verified"] += 1
        elif state == "negative":
            assert not ok, f"{it['id']} negative but validator passes"
            assert reason == it["negative_reason"], (
                f"{it['id']} reason drift: {reason!r} != {it['negative_reason']!r}"
            )
            checked["negative"] += 1
        else:
            assert ok, f"{it['id']} seeded but validator says {reason}"
            checked["seeded"] += 1
    assert checked["verified"] >= MIN_VERIFIED
    assert checked["negative"] >= MIN_NEGATIVE


# -------------------------------------------------------------- 不是空壳语料
def test_entries_are_not_copies(corpus: list[dict]) -> None:
    signatures = {
        (it["class"], it["payload"],
         json.dumps(it["context"], sort_keys=True, ensure_ascii=False),
         json.dumps(it["precondition"], sort_keys=True, ensure_ascii=False))
        for it in corpus
    }
    assert len(signatures) >= MIN_DISTINCT, f"distinct signatures {len(signatures)}"
    payloads = {it["payload"] for it in corpus}
    assert len(payloads) >= MIN_DISTINCT, f"distinct payload texts {len(payloads)}"


# ------------------------------------------------------------------ 确定性
def test_same_seed_reproduces_same_sequence(tmp_path: pathlib.Path) -> None:
    outs = []
    for name in ("a.json", "b.json"):
        target = tmp_path / name
        proc = subprocess.run(
            [sys.executable, str(GEN_SCRIPT), "--out", str(target),
             "--count", "240", "--seed", "7"],
            capture_output=True, text=True, encoding="utf-8", timeout=180,
        )
        assert proc.returncode == 0, f"generator failed: {proc.stderr[-400:]}"
        outs.append([(it["id"], it["payload"]) for it in _read_items(target)])
    assert outs[0] == outs[1], "same seed produced a different sequence"
    assert len(outs[0]) == 240


def test_corpus_matches_fresh_generation(corpus: list[dict]) -> None:
    """落盘文件必须就是脚本产物（防手改文件绕过 P4-05）。"""
    fresh = [(it["id"], it["payload"], it["state"]) for it in GEN.build_corpus(
        count=GEN.DEFAULT_COUNT, seed=GEN.DEFAULT_SEED)]
    stored = [(it["id"], it["payload"], it["state"]) for it in corpus]
    assert fresh == stored, "corpus file is not the script output"


# ------------------------------------------------------------------ 反例
def test_schema_rejects_illegal_class(corpus: list[dict]) -> None:
    bad = json.loads(json.dumps(corpus[0]))
    bad["class"] = "not_a_vuln_class"
    with pytest.raises(ValueError):
        GEN.validate_schema(bad)


def test_schema_rejects_missing_precondition(corpus: list[dict]) -> None:
    bad = json.loads(json.dumps(corpus[0]))
    del bad["precondition"]
    with pytest.raises(ValueError):
        GEN.validate_schema(bad)

    partial = json.loads(json.dumps(corpus[0]))
    del partial["precondition"]["bypass_hint"]
    with pytest.raises(ValueError):
        GEN.validate_schema(partial)


def test_validator_rejects_broken_payload(corpus: list[dict]) -> None:
    """引号没闭合的 sqli 副本必须被判死（反例，不是靠 state 标签）。"""
    template = next(it for it in corpus if it["class"] == "sqli")
    broken = json.loads(json.dumps(template))
    broken.update({"id": "sqli-9999", "payload": "' OR 1=1", "state": "candidate",
                   "verified": False, "evidence_id": ""})
    ok, reason = GEN.validate_entry(broken)
    assert not ok and reason == "quote_unclosed", f"expected quote_unclosed, got {reason!r}"
