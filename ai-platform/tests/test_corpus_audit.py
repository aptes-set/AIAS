"""P4-05 语料审计（``scripts/audit_payload_corpus.py``）的验收测试。

审计脚本存在的理由：门禁 ``c_P4_05`` 只数两个数字，数字本身不证明任何事。
所以这里钉住的不是「报告里 pass 是不是 True」，而是**三个真东西真的被调用了**：

1. ``suspects`` 来自 ``scripts/gen_payload_corpus.py`` 的按类校验器重跑——
   把一条 verified 的 payload 换成校验器判死的形态，必须立刻红；
2. ``negative_reason`` 是逐字复算的——reason 漂移必须被抓到，不能被当成无事发生；
3. 索引与查库走的是 ``app.payload.payload_dict`` 的 ``build_index`` / ``lookup``，
   语料必须真的能被这四维索引编进去、并且能查出来。

另外钉住阈值语义（299 条 verified 必须 FAIL）和 CLI 的落盘产物，避免「脚本
跑绿了但产物是手写的」。
"""
from __future__ import annotations

import copy
import json
import pathlib
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
AUDIT_PATH = ROOT / "scripts" / "audit_payload_corpus.py"
CORPUS_FILE = ROOT / "data" / "payload-corpus" / "corpus-20261214.json"
EVIDENCE_FILE = ROOT / "docs" / "evidence" / "p4-05-corpus-audit.json"

MIN_VERIFIED = 300
MIN_NEGATIVE = 100
REQUIRED_KEYS = (
    "generated_at", "corpus", "total", "verified", "negative", "seeded", "suspects",
    "negative_reason_mismatch", "precondition_coverage", "index_by_class",
    "lookup_probe", "pass",
)


def _load(path: pathlib.Path, name: str):
    """按路径装载单文件模块（脚本不在包里，测试也不许改 sys.path 的顺序）。

    ``sys.modules`` 要先登记：``@dataclass`` 是按 ``cls.__module__`` 回查模块字典的。
    """
    import importlib.util

    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader, f"cannot load {path}"
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    try:
        spec.loader.exec_module(mod)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return mod


AUDIT = _load(AUDIT_PATH, "audit_payload_corpus")
GEN = AUDIT.load_generator()
PDD = AUDIT.load_payload_dict()
SPEC = AUDIT.load_spec(GEN, PDD)
VALIDATORS = AUDIT.build_validators(GEN)


def _clone(items: list[dict]) -> list[dict]:
    return copy.deepcopy(items)


def _run_audit(items: list[dict]) -> dict:
    """统一入口：索引也要真编（审计报告里的索引统计不是摆设）。"""
    return AUDIT.audit(items, VALIDATORS, PDD.build_index(items), spec=SPEC,
                       corpus_label="test:corpus")


# ------------------------------------------------------------------ fixtures
@pytest.fixture(scope="module")
def corpus() -> list[dict]:
    assert CORPUS_FILE.exists(), f"语料文件缺失：{CORPUS_FILE}"
    items = AUDIT.read_corpus(CORPUS_FILE)
    assert items, "语料为空"
    return items


@pytest.fixture(scope="module")
def report(corpus: list[dict]) -> dict:
    return _run_audit(corpus)


# --------------------------------------------------------- 真语料上的审计结论
def test_real_corpus_audit_passes(report: dict, corpus: list[dict]) -> None:
    """真语料必须 pass，且 suspects 是干净的空列表（不是「抽样没抽到」）。"""
    assert report["pass"] is True, f"checks={report['checks']} warnings={report['warnings']}"
    assert report["suspects"] == [], f"suspects: {report['suspects'][:3]}"
    assert report["total"] == len(corpus)
    assert report["verified"] >= MIN_VERIFIED, f"verified={report['verified']}"
    assert report["negative"] >= MIN_NEGATIVE, f"negative={report['negative']}"
    assert report["suspects_total"] == 0


def test_report_carries_required_fields(report: dict) -> None:
    """产物字段名是证据链的接口，缺一个下游就串不起来。"""
    missing = [k for k in REQUIRED_KEYS if k not in report]
    assert not missing, f"report missing keys: {missing}"
    assert isinstance(report["suspects"], list)
    assert isinstance(report["negative_reason_mismatch"], list)
    assert isinstance(report["index_by_class"], dict)
    assert isinstance(report["lookup_probe"], dict)
    assert isinstance(report["pass"], bool)
    assert isinstance(report["generated_at"], str) and "T" in report["generated_at"]
    for key in ("total", "verified", "negative", "seeded"):
        assert isinstance(report[key], int), f"{key} is not an int"


def test_rechecked_every_verified_and_negative(corpus: list[dict], report: dict) -> None:
    """复核条数必须等于该 state 的总条数——漏一条就说明循环提前退出了。"""
    verified = sum(1 for it in corpus if it.get("state") == "verified")
    negative = sum(1 for it in corpus if it.get("state") == "negative")
    seeded = sum(1 for it in corpus if it.get("state") == "seeded")
    assert report["rechecked"] == {"verified": verified, "negative": negative, "seeded": seeded}
    assert verified >= MIN_VERIFIED and negative >= MIN_NEGATIVE


def test_validators_are_the_generator_algorithms(corpus: list[dict]) -> None:
    """复核器与生成脚本的 ``validate_entry`` 逐条同判：证明是复用，不是另写一份。"""
    sample = corpus[::37]
    assert len(sample) > 30
    for it in sample:
        ours = VALIDATORS[it["class"]](it)
        theirs = GEN.validate_entry(it)
        assert ours == theirs, f"{it['id']}: {ours} != {theirs}"
    assert AUDIT.validator_table(VALIDATORS)["sqli"] == "_v_sqli"


# --------------------------------------------------------------- suspects 会红
def test_broken_verified_payload_becomes_suspect(corpus: list[dict]) -> None:
    """负例：verified 条目换成校验器判死的 payload → suspects 非空、pass=False。

    这里换的是「引号没闭合的 sqli」（``quote_unclosed``），理由由生成脚本的
    ``_v_sqli`` 给出；如果审计只是回读 state 标签，这条用例必绿不了。
    """
    items = _clone(corpus)
    target = next(it for it in items if it["class"] == "sqli" and it["state"] == "verified")
    target["payload"] = "' OR 1=1"
    bad = _run_audit(items)
    assert bad["pass"] is False
    assert bad["checks"]["no_suspects"] is False
    assert bad["checks"]["verified_ge_min"] is True      # 计数没动
    assert bad["checks"]["negative_ge_min"] is True
    ids = [s["id"] for s in bad["suspects"]]
    assert target["id"] in ids, f"suspects={ids[:5]}"
    row = next(s for s in bad["suspects"] if s["id"] == target["id"])
    assert row["reason"] == "quote_unclosed", row
    assert bad["suspects_total"] == 1


def test_class_without_validator_is_suspect(corpus: list[dict]) -> None:
    """派不上校验器的条目（class 不在 ``_VALIDATORS`` 里）也必须判 suspect。"""
    items = _clone(corpus)
    target = next(it for it in items if it["state"] == "verified")
    target["class"] = "nosqli"           # 字典里有这一类，但生成脚本没有它的校验器
    bad = _run_audit(items)
    assert bad["pass"] is False
    row = next(s for s in bad["suspects"] if s["id"] == target["id"])
    assert row["reason"].startswith("no_validator_for_class:"), row


def test_verified_threshold_299_fails(corpus: list[dict]) -> None:
    """299 条 verified 的假语料必须 FAIL（阈值是真的在判，不是摆设）。"""
    verified = [it for it in corpus if it["state"] == "verified"][:MIN_VERIFIED - 1]
    assert len(verified) == 299
    bad = _run_audit(verified)
    assert bad["verified"] == 299
    assert bad["checks"]["verified_ge_min"] is False
    assert bad["pass"] is False
    assert bad["suspects"] == []          # 干净的 299 条也会 FAIL：说明红的不是 suspects


# --------------------------------------------------- negative_reason 漂移可抓
def test_negative_reason_drift_is_caught(corpus: list[dict]) -> None:
    items = _clone(corpus)
    target = next(it for it in items if it["state"] == "negative")
    original = target["negative_reason"]
    assert original, "negative 条目必须自带 reason"
    target["negative_reason"] = "drifted_reason_for_test"
    bad = _run_audit(items)
    assert bad["negative_reason_match"] is False
    assert bad["negative_reason_mismatch_total"] >= 1
    row = next(m for m in bad["negative_reason_mismatch"] if m["id"] == target["id"])
    assert row["expected"] == "drifted_reason_for_test"
    assert row["actual"] == original, row
    assert any("negative_reason_mismatch" in w for w in bad["warnings"])


def test_negative_turned_passing_is_caught(corpus: list[dict]) -> None:
    """把 negative 的 payload 改成能过的形态 → 校验器通过，必须记成 mismatch。"""
    items = _clone(corpus)
    target = next(it for it in items
                  if it["state"] == "negative" and it["class"] == "sqli")
    target["payload"] = "' OR 1=1-- -"
    bad = _run_audit(items)
    assert bad["negative_reason_match"] is False
    row = next(m for m in bad["negative_reason_mismatch"] if m["id"] == target["id"])
    assert row["actual"] == "validator_passed", row


# ------------------------------------------------------- 五维覆盖 / 索引挂接
def test_precondition_five_dim_coverage_recomputed(report: dict) -> None:
    cov = report["precondition_coverage"]
    assert set(cov["by_dim"]) == set(GEN.PRECONDITION_KEYS)
    assert cov["total"] == report["total"]
    assert cov["full"] <= cov["total"]
    assert cov["ratio"] == round(cov["full"] / cov["total"], 6)
    assert cov["ok"] is True and cov["ratio"] >= 0.95
    assert cov["sink_matches_class"] == cov["total"]
    for dim, n in cov["by_dim"].items():
        assert n == cov["total"], f"dim {dim} only {n}/{cov['total']}"


def test_index_by_class_positive_for_every_class(report: dict, corpus: list[dict]) -> None:
    """每类在四维索引里都真有条目（>0），且总数与语料条数一致。"""
    by_class = report["index_by_class"]
    classes = {it["class"] for it in corpus}
    assert set(by_class) == classes, f"index classes {sorted(by_class)} != corpus {sorted(classes)}"
    empty = [cls for cls, n in by_class.items() if n <= 0]
    assert not empty, f"classes with no indexed entry: {empty}"
    assert sum(by_class.values()) == report["total"]
    assert report["index"]["matches_item_count"] is True
    assert report["index"]["drift_vs_coverage_by_class"] == {}


def test_lookup_probe_hits_real_entries(report: dict, corpus: list[dict]) -> None:
    """``lookup()`` 必须真能查回语料条目——查不回来就说明语料没挂进字典。"""
    probe = report["lookup_probe"]
    assert probe["hits"] > 0, probe
    assert probe["class"] in {it["class"] for it in corpus}
    ids = {it["id"] for it in corpus}
    assert probe["sample_ids"], probe
    assert set(probe["sample_ids"]) <= ids, probe["sample_ids"]
    assert probe["zero_classes"] == [], f"classes unqueryable: {probe['zero_classes']}"


# ------------------------------------------------------------------- CLI 真产物
def test_cli_writes_report_and_exits_zero(tmp_path: pathlib.Path) -> None:
    out = tmp_path / "audit.json"
    proc = subprocess.run(
        [sys.executable, str(AUDIT_PATH), "--corpus", str(CORPUS_FILE),
         "--out", str(out), "--quiet"],
        capture_output=True, text=True, encoding="utf-8", timeout=300, cwd=str(ROOT),
    )
    assert proc.returncode == 0, f"exit={proc.returncode} err={proc.stderr[-600:]}"
    data = json.loads(out.read_text(encoding="utf-8"))
    for key in REQUIRED_KEYS:
        assert key in data, f"CLI report missing {key}"
    assert data["pass"] is True
    assert data["suspects"] == []
    assert data["verified"] >= MIN_VERIFIED and data["negative"] >= MIN_NEGATIVE
    assert len(data["corpus_sha256"]) == 64


def test_cli_exits_nonzero_when_suspects(corpus: list[dict], tmp_path: pathlib.Path) -> None:
    """CLI 的退出码必须跟着 suspects 走（否则门禁里那行 exit 0 毫无意义）。"""
    items = _clone(corpus)
    target = next(it for it in items if it["class"] == "cmdi" and it["state"] == "verified")
    target["payload"] = "id"                  # 没有分隔符 → separator_missing
    corpus_path = tmp_path / "bad.json"
    corpus_path.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "bad-audit.json"
    proc = subprocess.run(
        [sys.executable, str(AUDIT_PATH), "--corpus", str(corpus_path),
         "--out", str(out), "--quiet"],
        capture_output=True, text=True, encoding="utf-8", timeout=300, cwd=str(ROOT),
    )
    assert proc.returncode == 1, f"exit={proc.returncode} err={proc.stderr[-600:]}"
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["pass"] is False
    assert data["suspects_total"] >= 1
    assert target["id"] in [s["id"] for s in data["suspects"]]


def test_committed_evidence_matches_live_audit(report: dict) -> None:
    """落盘的 evidence 必须与现场复算一致（防手改报告、防语料漂移）。"""
    assert EVIDENCE_FILE.exists(), f"缺少 {EVIDENCE_FILE}（先跑 python scripts/audit_payload_corpus.py）"
    stored = json.loads(EVIDENCE_FILE.read_text(encoding="utf-8"))
    for key in ("total", "verified", "negative", "seeded", "pass",
                "suspects_total", "index_by_class", "validator_table"):
        assert stored[key] == report[key], f"{key} drifted between file and live audit"
    assert stored["corpus"].endswith("corpus-20261214.json")
