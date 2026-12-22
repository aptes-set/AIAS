"""S5-06 验收：薯塔索引（四维键） + 回流层（record_success / merge_success / promote）。

断言的都是「真行为」，不是「名字出现过」：

* 四维建库真的用 ``payload_dict.build_index`` 的键：行数与语料条数、摄取合并数三者对得上，
  且 ``to_entries()`` 能原样喂回字典；
* 回流真的写入：``payload`` / 五维语境 / ``target_fp`` / ``evidence_id`` / 首现时间 / 命中次数
  六个字段都落库，``evidence_id`` 或 ``target_fp`` 缺失必须抛（不是记一条空记录）；
* 同形合并真去重：同 ``target_fp`` 同形 → 一行、``hits`` 累加、**首现 evidence_id 不被覆盖**；
  同 ``target_fp`` 不同 payload、同 payload 不同 ``target_fp`` → 一律不合并；
* ``promote`` 真改排序：2 次不提升、3 次提升，提升后 ``lookup`` 里 seed 排到最前；
* ``export()/load()`` 往返后行、计数器、``lookup`` 顺序全部一致；
* 与真语料（``data/payload-corpus/corpus-20261214.json``，1500 条、只读）联调，每类覆盖 > 0；
* 模块只 import 纯内存依赖（AST 检查），零网络。

断言消息里只放计数与首个反例的 id，不把上千条灌进报错。
"""
from __future__ import annotations

import ast
import inspect
import itertools
import json
import pathlib
import sys

import pytest

_AI_PLATFORM = pathlib.Path(__file__).resolve().parents[1]
if str(_AI_PLATFORM) not in sys.path:
    sys.path.insert(0, str(_AI_PLATFORM))

from app.payload import payload_dict as pd  # noqa: E402
from app.runtime import payload_index as pxi  # noqa: E402

_REPO = pathlib.Path(__file__).resolve().parents[2]
_CORPUS = _REPO / "data" / "payload-corpus" / "corpus-20261214.json"

#: 语料 1500 条里有 3 组「同键同形」，摄取时合并，所以建库后是 1497 行（只读数据的事实值）
_CORPUS_ROWS = 1497

_FP_A = "sha1:aaaa0000000000000000000000000000000000aa"
_FP_B = "sha1:bbbb0000000000000000000000000000000000bb"
_FP_C = "sha1:cccc0000000000000000000000000000000000cc"

_SQL_CTX = {"sink": "sql", "quote": "single", "error_visible": True,
            "waf": "cloudflare", "bypass_hint": "comment"}
_SHELL_CTX = {"sink": "shell", "quote": "none", "error_visible": True,
              "waf": "unknown", "bypass_hint": "separator"}


# --------------------------------------------------------------------------- 夹具
@pytest.fixture(scope="module")
def corpus() -> list[dict]:
    """真语料（只读）：1500 条 entry，字段与 P4-02 产物一致。"""
    assert _CORPUS.exists(), f"真语料缺失：{_CORPUS}"
    data = json.loads(_CORPUS.read_text(encoding="utf-8"))
    assert isinstance(data, list) and len(data) >= 1400, "语料条数不对"
    return [item for item in data if isinstance(item, dict)]


@pytest.fixture(scope="module")
def corpus_index(corpus: list[dict]) -> pxi.PayloadIndex:
    """用真语料建好的一份索引（只读用，测试内不改它）。"""
    return pxi.PayloadIndex.build(corpus)


@pytest.fixture()
def fresh() -> pxi.PayloadIndex:
    """空索引（每个用例一份，互不污染）。"""
    return pxi.PayloadIndex()


@pytest.fixture()
def ticking() -> pxi.PayloadIndex:
    """时钟按分钟递增的索引：首现/最后时间可断言，不依赖真实时钟。"""
    ticks = itertools.count(1)
    return pxi.PayloadIndex(clock=lambda: f"2026-12-14T00:{next(ticks):02d}:00+00:00")


def _entry(payload: str, *, cls: str = "cmdi", ctx: dict | None = None,
           target_fp: str = _FP_A, **extra) -> dict:
    """造一条语料形状的条目（可选 state / evidence_id / id）。"""
    entry = {"class": cls, "payload": payload, "context": dict(ctx or _SHELL_CTX),
             "target_fp": target_fp}
    entry.update(extra)
    return entry


# ------------------------------------------------------------------ 建库 / 覆盖
def test_build_from_real_corpus_merges_same_shape(corpus: list[dict],
                                                  corpus_index: pxi.PayloadIndex) -> None:
    """1500 条语料建库：行数 1497，摄取 1500，摄取合并 3 —— 三个数互相咬合。"""
    stats = corpus_index.reflux_stats()
    assert len(corpus_index) == _CORPUS_ROWS, f"语料建库行数 {len(corpus_index)}"
    assert len(corpus_index) < len(corpus), "同键同形的 3 组没有合并"
    assert stats["ingest_records"] == len(corpus)
    assert stats["ingest_merged"] == len(corpus) - len(corpus_index)
    assert stats["rows"] == len(corpus_index)


def test_build_accepts_payload_dict_index(corpus: list[dict],
                                          corpus_index: pxi.PayloadIndex) -> None:
    """吃 ``payload_dict.build_index`` 的输出，与直接吃条目得到同一份索引。"""
    from_dict = pxi.PayloadIndex.build(pd.build_index(corpus))
    assert len(from_dict) == len(corpus_index)
    assert from_dict.reflux_stats() == corpus_index.reflux_stats()
    left = [row["id"] for row in from_dict.lookup("sqli", {"sink": "sql"})]
    right = [row["id"] for row in corpus_index.lookup("sqli", {"sink": "sql"})]
    assert left == right and left, "两种建库入口给出的候选顺序不一致"


def test_build_accepts_another_index(corpus_index: pxi.PayloadIndex) -> None:
    """索引叠索引（语料库 + 上一轮回流导出）：行数与覆盖都不丢。"""
    copy = pxi.PayloadIndex.build(corpus_index)
    assert len(copy) == len(corpus_index)
    assert copy.coverage()["classes"] == corpus_index.coverage()["classes"]


def test_coverage_every_corpus_class_positive(corpus: list[dict],
                                              corpus_index: pxi.PayloadIndex) -> None:
    """真语料联调：每个出现过的类别覆盖 > 0，状态分布与总数自洽。"""
    cov = corpus_index.coverage()
    classes = {item["class"] for item in corpus}
    empty = [name for name in classes if cov["classes"].get(name, 0) <= 0]
    assert not empty, f"这些类别建库后一条都没有: {empty}"
    assert cov["filled_classes"] == len(classes)
    assert cov["total"] == len(corpus_index) == sum(cov["states"].values())
    assert cov["classes"]["sqli"] > 0 and cov["classes"]["xss"] > 0
    assert cov["states"].get("negative", 0) > 0, "语料里的反例条目应该被记成 negative"
    assert set(cov["classes"]) == set(pd.PAYLOAD_CLASSES)
    assert cov["target_fps"] == len({item["target_fp"] for item in corpus})


def test_zero_network_imports() -> None:
    """纯内存 / 零网络：模块的 import 只有标准库与 payload_dict。"""
    source = pathlib.Path(pxi.__file__).read_text(encoding="utf-8")
    allowed = {"__future__", "hashlib", "re", "threading", "collections.abc",
               "datetime", "typing", "app.payload"}
    imported: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.module is not None
            imported.add(node.module if not node.level else "<relative>")
    unknown = {name for name in imported if name.split(".")[0] not in
               {part.split(".")[0] for part in allowed}}
    assert not unknown, f"出现非纯内存依赖: {sorted(unknown)}"
    assert "app.payload" in imported, "索引必须复用字典的冻结键，不许自己另写一份"


# ----------------------------------------------------------------------- 查库
def test_lookup_hit_and_miss(corpus: list[dict], corpus_index: pxi.PayloadIndex) -> None:
    """命中：同类别 + 同目标指纹；未命中返回空列表（不是否决票）。"""
    target = next(item for item in corpus if item["class"] == "sqli")
    hits = corpus_index.lookup("sqli", {"sink": "sql", "quote": "single"},
                               target_fp=target["target_fp"])
    assert hits, "sqli + sql + 该目标指纹应该命中"
    assert all(row["class"] == "sqli" for row in hits)
    assert all(row["target_fp"] == target["target_fp"] for row in hits)
    assert all(row["payload"] and row["id"] for row in hits)

    assert corpus_index.lookup("sqli", {"sink": "shell"}) == []
    assert corpus_index.lookup("no_such_class", {}) == []
    assert corpus_index.lookup("sqli", {}, target_fp=_FP_C) == [], "别的目标不该被当成命中"
    assert "即兴" in pd.FALLBACK_HINT and "回流" in pd.FALLBACK_HINT


def test_lookup_partial_context_filters_only_given_dims(corpus_index: pxi.PayloadIndex) -> None:
    """只按给了的维过滤：只给 sink 时，quote 不同的行也要回来。"""
    wide = corpus_index.lookup("sqli", {"sink": "sql"})
    narrow = corpus_index.lookup("sqli", {"sink": "sql", "quote": "single"})
    assert wide and narrow
    assert len(wide) > len(narrow), "多给一个语境维应该收窄候选"
    assert all(row["context"]["sink"] == "sql" for row in wide)


def test_lookup_returns_copies_and_respects_flags(corpus_index: pxi.PayloadIndex) -> None:
    """返回副本（改了不污染索引）；``include_negative`` / ``limit`` 真生效。"""
    hits = corpus_index.lookup("xss", {})
    assert hits
    hits[0]["payload"] = "MUTATED"
    hits[0]["evidence_ids"].append("MUTATED")
    again = corpus_index.lookup("xss", {})
    assert all(row["payload"] != "MUTATED" for row in again)
    assert all("MUTATED" not in row["evidence_ids"] for row in again)

    clean = corpus_index.lookup("xss", {}, include_negative=False)
    assert clean and all(row["state"] != "negative" for row in clean)
    assert len(corpus_index.lookup("xss", {}, limit=2)) == 2


# ------------------------------------------------------------------- 回流：写入
def test_record_success_writes_the_six_fields(fresh: pxi.PayloadIndex) -> None:
    """回流写入：payload / 语境 / target_fp / evidence_id / 首现时间 / 命中次数。"""
    row = fresh.record_success("cmdi", "x; id", _SHELL_CTX, target_fp=_FP_A,
                              evidence_id="ev-first", mutated_from="; id",
                              observed_at="2026-12-14T01:02:03+00:00")
    assert len(fresh) == 1 and row["merged"] is False
    assert row["payload"] == "x; id"
    assert row["target_fp"] == _FP_A
    assert row["evidence_id"] == "ev-first"
    assert row["evidence_ids"] == ["ev-first"]
    assert row["first_seen_at"] == "2026-12-14T01:02:03+00:00"
    assert row["last_seen_at"] == row["first_seen_at"]
    assert row["hits"] == 1
    assert row["seed"] is False and row["source"] == "reflux" and row["state"] == "reflux"
    assert row["mutated_from"] == ["; id"]
    assert row["context"]["sink"] == "shell"
    assert row["context"]["bypass_hint"] == "separator"
    assert row["context"]["waf"] == "unknown", "语境里的 waf 维要进四维键"


def test_merge_same_shape_keeps_first_evidence(ticking: pxi.PayloadIndex) -> None:
    """同目标同形合并：一行、hits 累加、首现 evidence_id 与首现时间都不动。"""
    first = ticking.record_success("cmdi", "' OR 1=1-- -", _SQL_CTX, target_fp=_FP_A,
                                   evidence_id="ev-1")
    second = ticking.record_success("cmdi", "'  OR  1=1-- -", _SQL_CTX, target_fp=_FP_A,
                                    evidence_id="ev-2")
    third = ticking.record_success("cmdi", "' OR 1=1-- -", _SQL_CTX, target_fp=_FP_A,
                                   evidence_id="ev-3")
    assert len(ticking) == 1, "同形 payload 在库里只该有一条"
    assert second["merged"] is True and third["merged"] is True
    assert second["id"] == first["id"] == third["id"]
    assert third["hits"] == 3
    assert third["evidence_id"] == "ev-1", "首现 evidence_id 被后来者覆盖了"
    assert third["evidence_ids"] == ["ev-1", "ev-2", "ev-3"]
    assert third["first_seen_at"] == first["first_seen_at"] != third["last_seen_at"]


def test_same_target_different_payload_not_merged(fresh: pxi.PayloadIndex) -> None:
    """同 target_fp、同语境，但 payload 形状不同 → 两条独立回流行。"""
    fresh.record_success("cmdi", "; id", _SHELL_CTX, target_fp=_FP_A, evidence_id="ev-1")
    fresh.record_success("cmdi", "| whoami", _SHELL_CTX, target_fp=_FP_A, evidence_id="ev-2")
    rows = fresh.lookup("cmdi", {"sink": "shell"}, target_fp=_FP_A)
    assert len(rows) == 2 and len(fresh) == 2
    assert sorted(row["hits"] for row in rows) == [1, 1]
    stats = fresh.reflux_stats()
    assert stats["writes"] == 2 and stats["merged"] == 0 and stats["records"] == 2


def test_different_target_same_payload_not_merged(fresh: pxi.PayloadIndex) -> None:
    """同 payload、不同 target_fp → 不合并，且各自只对得上自己的目标。"""
    fresh.record_success("cmdi", "; id", _SHELL_CTX, target_fp=_FP_A, evidence_id="ev-a")
    fresh.record_success("cmdi", "; id", _SHELL_CTX, target_fp=_FP_B, evidence_id="ev-b")
    assert len(fresh) == 2
    assert fresh.reflux_stats()["target_fps"] == 2
    assert fresh.reflux_stats()["reflux_target_fps"] == 2
    only_a = fresh.lookup("cmdi", {"sink": "shell"}, target_fp=_FP_A)
    only_b = fresh.lookup("cmdi", {"sink": "shell"}, target_fp=_FP_B)
    assert [row["evidence_id"] for row in only_a] == ["ev-a"]
    assert [row["evidence_id"] for row in only_b] == ["ev-b"]
    assert len(fresh.lookup("cmdi", {"sink": "shell"})) == 2, "不给指纹时两个目标都可见"


def test_one_payload_can_land_on_multiple_contexts(fresh: pxi.PayloadIndex) -> None:
    """同 payload + 同目标但语境不同 → 不同四维键，分开记（语境是维度，不是注释）。"""
    fresh.record_success("cmdi", "; id", _SHELL_CTX, target_fp=_FP_A, evidence_id="ev-1")
    fresh.record_success("cmdi", "; id", {**_SHELL_CTX, "sink": "sql"}, target_fp=_FP_A,
                         evidence_id="ev-2")
    assert len(fresh) == 2
    assert len(fresh.lookup("cmdi", {"sink": "shell"})) == 1
    assert len(fresh.lookup("cmdi", {"sink": "sql"})) == 1


def test_negative_corpus_row_upgrades_when_it_really_hits(fresh: pxi.PayloadIndex) -> None:
    """语料里的 negative 行（本来没打通）被真回流打通：状态升级、hits 从 0 起算。"""
    entry = _entry("; id", state="negative")
    stored = fresh.add(entry)
    assert stored["state"] == "negative" and stored["hits"] == 0
    assert stored["evidence_id"] == "" and stored["evidence_ids"] == []

    row = fresh.record_success("cmdi", "; id", _SHELL_CTX, target_fp=_FP_A, evidence_id="ev-real")
    assert row["merged"] is True
    assert row["hits"] == 1, "negative 行不该享受首建 +1"
    assert row["state"] == "reflux" and row["source"] == "reflux"
    assert row["evidence_id"] == "ev-real"


# ------------------------------------------------------------------- 回流：提升
def test_promote_threshold_boundary(ticking: pxi.PayloadIndex) -> None:
    """阈值边界：2 次不提升，第 3 次提升，重复 promote 幂等。"""
    for index in range(2):
        ticking.record_success("cmdi", "; id", _SHELL_CTX, target_fp=_FP_A,
                               evidence_id=f"ev-{index}")
    assert ticking.promote(3) == []
    assert ticking.seeds() == []
    assert ticking.lookup("cmdi", {"sink": "shell"}, target_fp=_FP_A)[0]["seed"] is False

    ticking.record_success("cmdi", "; id", _SHELL_CTX, target_fp=_FP_A, evidence_id="ev-2")
    promoted = ticking.promote(3)
    assert len(promoted) == 1
    assert promoted[0]["payload"] == "; id" and promoted[0]["hits"] == 3
    assert promoted[0]["seed"] is True and promoted[0]["promoted_at"]
    assert ticking.reflux_stats()["promoted"] == 1
    assert ticking.promote(3) == [], "已经提升过的不该重复提升"
    assert ticking.reflux_stats()["promoted"] == 1
    assert len(ticking.seeds()) == 1


def test_promote_reorders_lookup(ticking: pxi.PayloadIndex) -> None:
    """提升真的改排序：低命中但成 seed 的排在高命中前面。"""
    ticking.record_success("cmdi", "a-shape", _SHELL_CTX, target_fp=_FP_A, evidence_id="ev-a1")
    ticking.record_success("cmdi", "b-shape", _SHELL_CTX, target_fp=_FP_A, evidence_id="ev-b1")
    ticking.record_success("cmdi", "b-shape", _SHELL_CTX, target_fp=_FP_A, evidence_id="ev-b2")
    before = [row["payload"] for row in ticking.lookup("cmdi", {"sink": "shell"}, _FP_A)]
    assert before == ["b-shape", "a-shape"], "提升前按命中次数排"

    ticking.record_success("cmdi", "a-shape", _SHELL_CTX, target_fp=_FP_A, evidence_id="ev-a2")
    ticking.record_success("cmdi", "a-shape", _SHELL_CTX, target_fp=_FP_A, evidence_id="ev-a3")
    ticking.promote(3)
    after = [(row["payload"], row["seed"], row["hits"]) for row in
             ticking.lookup("cmdi", {"sink": "shell"}, _FP_A)]
    assert after == [("a-shape", True, 3), ("b-shape", False, 2)], "seed 必须排到最前"


def test_promote_rejects_bad_threshold(fresh: pxi.PayloadIndex) -> None:
    """阈值非法（0 / 负数 / 非整数 / 布尔）直接抛，不许「提升一切」。"""
    for bad in (0, -1, "3", 2.5, True, None):
        with pytest.raises(ValueError):
            fresh.promote(bad)  # type: ignore[arg-type]


def test_promote_requires_evidence_binding(fresh: pxi.PayloadIndex) -> None:
    """没有 evidence_id 的行不许提升成 seed（语料假设 ≠ 真成功）。"""
    fresh.add(_entry("; id", state="seeded", evidence_id=""))
    assert fresh.lookup("cmdi", {"sink": "shell"}, _FP_A)[0]["hits"] == 1
    assert fresh.promote(1) == []
    assert fresh.seeds() == []
    assert fresh.reflux_stats()["promoted"] == 0


# ------------------------------------------------------------------ 回流：记账
def test_reflux_stats_numbers(ticking: pxi.PayloadIndex) -> None:
    """记账数字对：3 条新建 + 2 次合并 = 5 条记录，覆盖 2 个 target_fp。"""
    ticking.record_success("cmdi", "; id", _SHELL_CTX, target_fp=_FP_A, evidence_id="ev-1")
    ticking.record_success("cmdi", "; id", _SHELL_CTX, target_fp=_FP_A, evidence_id="ev-2")
    ticking.record_success("cmdi", "; id", _SHELL_CTX, target_fp=_FP_A, evidence_id="ev-3")
    ticking.record_success("cmdi", "| whoami", _SHELL_CTX, target_fp=_FP_A, evidence_id="ev-4")
    ticking.record_success("xss", "| whoami", _SHELL_CTX, target_fp=_FP_B, evidence_id="ev-5")
    stats = ticking.reflux_stats()
    assert stats["records"] == 5
    assert stats["writes"] == 3, "两个 paylaod 各一条 + 另一目标的 xss 一条"
    assert stats["merged"] == 2
    assert stats["records"] == stats["writes"] + stats["merged"]
    assert stats["target_fps"] == 2 and stats["reflux_target_fps"] == 2
    assert stats["rows"] == 3 and stats["reflux_rows"] == 3 and stats["seed_rows"] == 0
    assert stats["mutations"] == 0


def test_reflux_stats_counts_mutations(ticking: pxi.PayloadIndex) -> None:
    """``mutated_from`` 记账：同一行多次合并只记一次来源，``mutations`` 数是行数不是次数。"""
    ticking.record_success("cmdi", "; id", _SHELL_CTX, target_fp=_FP_A, evidence_id="ev-1",
                           mutated_from="; id", observed_at="2026-12-14T00:01:00+00:00")
    ticking.record_success("cmdi", "; id", _SHELL_CTX, target_fp=_FP_A, evidence_id="ev-2",
                           mutated_from="; id")
    ticking.record_success("cmdi", "; id", _SHELL_CTX, target_fp=_FP_A, evidence_id="ev-3",
                           mutated_from="$(id)")
    row = ticking.lookup("cmdi", {"sink": "shell"}, _FP_A)[0]
    assert row["mutated_from"] == ["; id", "$(id)"]
    assert ticking.reflux_stats()["mutations"] == 1


# ----------------------------------------------------------------- 必填字段校验
@pytest.mark.parametrize("bad", [None, "", "   "])
def test_evidence_id_required(fresh: pxi.PayloadIndex, bad: object) -> None:
    """evidence_id 缺失/空/纯空白：必须抛，且不许落一条空证据的行。"""
    with pytest.raises(ValueError, match="evidence_id"):
        fresh.record_success("cmdi", "; id", _SHELL_CTX, target_fp=_FP_A, evidence_id=bad)
    assert len(fresh) == 0
    assert fresh.reflux_stats()["records"] == 0


@pytest.mark.parametrize("bad", [None, "", "   "])
def test_target_fp_required(fresh: pxi.PayloadIndex, bad: object) -> None:
    """target_fp 缺失/空/纯空白：必须抛（没有指纹就无法同形合并与迁移）。"""
    with pytest.raises(ValueError, match="target_fp"):
        fresh.record_success("cmdi", "; id", _SHELL_CTX, target_fp=bad, evidence_id="ev-1")
    assert len(fresh) == 0


def test_payload_and_class_required(fresh: pxi.PayloadIndex) -> None:
    """payload 空、class 空、class 不在 17 类里：都要抛。"""
    with pytest.raises(ValueError, match="payload"):
        fresh.record_success("cmdi", "   ", _SHELL_CTX, target_fp=_FP_A, evidence_id="ev-1")
    with pytest.raises(ValueError, match="class"):
        fresh.record_success("", "; id", _SHELL_CTX, target_fp=_FP_A, evidence_id="ev-1")
    with pytest.raises(ValueError, match="未知攻击类别"):
        fresh.record_success("not_a_class", "; id", {}, target_fp=_FP_A, evidence_id="ev-1")
    with pytest.raises(TypeError, match="Mapping"):
        fresh.merge_success([("cmdi", "; id")])  # type: ignore[arg-type]
    assert len(fresh) == 0


def test_merge_success_accepts_corpus_shaped_record(fresh: pxi.PayloadIndex) -> None:
    """``merge_success`` 也能吃语料形状的记录（evidence_id 取自 record 本身）。"""
    record = {"class": "sqli", "payload": "' OR 1=1-- -", "context": dict(_SQL_CTX),
              "target_fp": _FP_A, "evidence_id": "ev-from-record", "state": "verified"}
    row = fresh.merge_success(record)
    assert row["evidence_id"] == "ev-from-record" and row["hits"] == 1
    assert row["merged"] is False
    again = fresh.merge_success(record, evidence_id="ev-explicit")
    assert again["merged"] is True and again["hits"] == 2
    assert again["evidence_id"] == "ev-from-record", "首现证据不该被 kwargs 盖掉"


# ------------------------------------------------------------------ 持久化往返
def test_export_load_roundtrip(corpus: list[dict], ticking: pxi.PayloadIndex) -> None:
    """export → JSON → load：行、计数器、候选顺序、seed 全都不变。"""
    for item in corpus[:5]:
        ticking.add(item)
    ticking.record_success("cmdi", "; id", _SHELL_CTX, target_fp=_FP_A, evidence_id="ev-1")
    ticking.record_success("cmdi", "; id", _SHELL_CTX, target_fp=_FP_A, evidence_id="ev-2")
    ticking.record_success("cmdi", "; id", _SHELL_CTX, target_fp=_FP_A, evidence_id="ev-3")
    ticking.promote(3)

    exported = ticking.export()
    assert exported["version"] == pxi.EXPORT_VERSION
    assert exported["axes"] == list(pd.INDEX_AXES)
    assert exported["shape_rule"] == pxi.SHAPE_RULE

    restored = pxi.PayloadIndex.load(json.loads(json.dumps(exported, ensure_ascii=False)))
    assert len(restored) == len(ticking)
    assert restored.reflux_stats() == ticking.reflux_stats()
    assert [row["id"] for row in restored.seeds()] == [row["id"] for row in ticking.seeds()]
    for cls, ctx in (("cmdi", {"sink": "shell"}), ("sqli", {"sink": "sql"})):
        assert ([row["id"] for row in restored.lookup(cls, ctx, _FP_A)]
                == [row["id"] for row in ticking.lookup(cls, ctx, _FP_A)])
    assert restored.export() == exported, "二次导出应与首次逐键一致"


def test_load_rejects_bad_payload(fresh: pxi.PayloadIndex) -> None:
    """load 的反例：不是 export 产物、缺 rows、行缺 payload、重复行，全部抛。"""
    with pytest.raises(TypeError, match="Mapping"):
        pxi.PayloadIndex.load("not-an-export")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="rows"):
        pxi.PayloadIndex.load({"version": pxi.EXPORT_VERSION})
    base_row = {"id": "px-x", "class": "cmdi", "payload": "; id", "context": dict(_SHELL_CTX),
                "target_fp": _FP_A, "hits": 1, "state": "reflux", "evidence_ids": ["ev-1"]}
    with pytest.raises(ValueError, match="payload"):
        pxi.PayloadIndex.load({"rows": [{**base_row, "payload": ""}]})
    with pytest.raises(ValueError, match="target_fp"):
        pxi.PayloadIndex.load({"rows": [{**base_row, "target_fp": " "}]})
    with pytest.raises(ValueError, match="重复行"):
        pxi.PayloadIndex.load({"rows": [base_row, dict(base_row)]})
    with pytest.raises(TypeError, match="Mapping"):
        pxi.PayloadIndex.load({"rows": [42]})


def test_to_entries_feeds_payload_dict(corpus: list[dict],
                                      corpus_index: pxi.PayloadIndex) -> None:
    """回流行能导回语料形状，重新过一遍字典的 build_index 不丢键。"""
    entries = corpus_index.to_entries()
    assert len(entries) == len(corpus_index)
    rebuilt = pd.build_index(entries)
    assert set(rebuilt) == set(pd.build_index(corpus)), "导出的条目应覆盖同一套四维键"
    row = entries[0]
    assert set(row) >= {"id", "class", "context", "target_fp", "payload", "evidence_ids"}
    assert pd.index_key(row)[0] == row["class"]


# ------------------------------------------------------------------- 其他契约
def test_add_and_build_reject_bad_inputs(fresh: pxi.PayloadIndex) -> None:
    """坏输入一律抛，不许静默吞掉。"""
    with pytest.raises(TypeError, match="Mapping"):
        fresh.add(42)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="可迭代"):
        fresh.ingest_many("not-a-list")  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="build"):
        pxi.PayloadIndex.build(42)
    with pytest.raises(TypeError, match="Mapping"):
        pxi.PayloadIndex.build([42])
    with pytest.raises(ValueError, match="payload"):
        fresh.add(_entry(""))
    with pytest.raises(ValueError, match="target_fp"):
        fresh.add(_entry("; id", target_fp=""))


def test_payload_shape_folds_whitespace_only() -> None:
    """同形规则：只折叠空白，大小写与混淆手段都算不同形状。"""
    assert pxi.payload_shape("  ' OR  1=1-- -  ") == "' OR 1=1-- -"
    assert pxi.payload_shape("' OR\n1=1-- -") == pxi.payload_shape("' OR 1=1-- -")
    assert pxi.payload_shape("' OR 1=1-- -") != pxi.payload_shape("'/**/OR 1=1-- -")
    assert pxi.payload_shape("' OR 1=1-- -") != pxi.payload_shape("' or 1=1-- -")
    assert pxi.payload_shape(None) == ""


def test_reset_and_contains(fresh: pxi.PayloadIndex) -> None:
    """``reset`` 清干净；``in`` 认形状也认 id。"""
    row = fresh.record_success("cmdi", "; id", _SHELL_CTX, target_fp=_FP_A, evidence_id="ev-1")
    assert pxi.payload_shape(";  id") in fresh
    assert row["id"] in fresh
    fresh.reset()
    assert len(fresh) == 0 and "; id" not in fresh
    assert fresh.reflux_stats()["records"] == 0


def test_module_positioning_and_constants() -> None:
    """定位句与常量：回流层是「查 → 变异 → 回流」的第三段，不是记账口号。"""
    doc = inspect.getdoc(pxi) or ""
    for line in ("查 → 变异 → 回流", "不命中不是否决票", "纯内存 / 零网络", "同形"):
        assert line in doc, f"模块 docstring 缺定位内容: {line}"
    assert pxi.IDX_VERSION.startswith("s5-06")
    assert pxi.SEED_PROMOTE_THRESHOLD == 3
    assert pxi.ROW_ID_PREFIX == "px"
    assert pxi.SHAPE_RULE == "whitespace-collapsed/case-sensitive"
    assert issubclass(pxi.EvidenceIdRequired, ValueError)
    assert issubclass(pxi.TargetFpRequired, ValueError)
    assert issubclass(pxi.PayloadTextRequired, ValueError)
