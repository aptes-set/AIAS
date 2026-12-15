"""S2.5-05 断言：token 记在 intent 上，再汇总到 task。

关键点不是"有个函数叫 intent_token_rollup"，而是：
- 只绑 task 不绑 intent 的记账直接被拒（否则精度永久丢失，成本墙只能整任务停）；
- 两个 intent 的账互不污染，`by_task()` 是把 intent 加总上来的（不是另一本账）；
- `top_intents()` 能指出哪个 intent 在烧钱；
- 快照 `to_dict()` / `from_dict()` 往返后账目一字不差；
- 并发记账不丢数。
"""
from __future__ import annotations

import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from reference.legacy.intent_rollup import (  # noqa: E402
    InMemoryTokenLedger,
    IntentRollup,
    IntentScopeError,
    TokenBucket,
    intent_token_rollup,
)


@pytest.fixture()
def ledger():
    return InMemoryTokenLedger()


def test_record_requires_intent_not_just_task(ledger):
    with pytest.raises(IntentScopeError):
        IntentRollup("T1", ledger=ledger).record(10, 20, "openai", "gpt-4o")
    with pytest.raises(IntentScopeError):
        IntentRollup(None, "i1", ledger=ledger).record(10, 20, "openai", "gpt-4o")
    assert ledger.buckets() == []          # 被拒的记账绝不落账


def test_record_accumulates_per_intent(ledger):
    rollup = IntentRollup("T1", "i1", ledger=ledger)
    rollup.record(100, 50, "openai", "gpt-4o")
    snapshot = rollup.record(10, 5, "openai", "gpt-4o-mini")

    assert snapshot["tokens_in"] == 110 and snapshot["tokens_out"] == 55
    assert snapshot["calls"] == 2 and snapshot["total"] == 165
    assert snapshot["by_model"] == {"gpt-4o": 150, "gpt-4o-mini": 15}


def test_two_intents_do_not_share_a_bucket(ledger):
    root = IntentRollup("T1", "i1", ledger=ledger)
    root.record(100, 50, "openai", "gpt-4o")
    root.for_intent("i2").record(1, 2, "openai", "gpt-4o")
    root.for_intent("i3", task_id="T2").record(7, 8, "deepseek", "deepseek-v3")

    by_intent = root.by_intent()                     # 绑了任务，只看 T1
    assert set(by_intent) == {"i1", "i2"}
    assert by_intent["i1"]["total"] == 150 and by_intent["i2"]["total"] == 3

    by_task = root.by_task()
    assert by_task["T1"] == {"task_id": "T1", "tokens_in": 101, "tokens_out": 52,
                             "total": 153, "calls": 2, "intents": 2}
    assert by_task["T2"]["total"] == 15 and by_task["T2"]["intents"] == 1
    # by_task 必须等于各 intent 之和（同一本账，不是另算一遍）
    assert by_task["T1"]["total"] == sum(v["total"] for v in by_intent.values())


def test_top_intents_ranks_by_total_and_respects_limit(ledger):
    root = IntentRollup("T1", ledger=ledger)
    root.for_intent("cheap").record(1, 1, "openai", "gpt-4o-mini")
    root.for_intent("expensive").record(900, 100, "openai", "gpt-4o")
    root.for_intent("middle").record(10, 10, "openai", "gpt-4o-mini")

    assert [row["intent_id"] for row in root.top_intents()] == ["expensive", "middle", "cheap"]
    assert [row["intent_id"] for row in root.top_intents(limit=2)] == ["expensive", "middle"]
    assert root.top_intents(limit=0) == []


def test_total_sums_bound_scope(ledger):
    root = IntentRollup("T1", "i1", ledger=ledger)
    root.record(4, 6, "openai", "gpt-4o")
    root.for_intent("i2").record(1, 1, "openai", "gpt-4o")
    root.for_intent("i9", task_id="T2").record(1000, 1000, "openai", "gpt-4o")

    assert root.total() == {"tokens_in": 5, "tokens_out": 7, "total": 12, "calls": 2}


def test_audit_trail_keeps_provider_and_model(ledger):
    root = IntentRollup("T1", "i1", ledger=ledger)
    root.record(10, 0, "openai", "gpt-4o")
    root.record(0, 5, "deepseek", "deepseek-v3")
    root.for_intent("i2").record(7, 7, "openai", "gpt-4o")

    trail = root.audit_trail()
    assert len(trail) == 2                                   # 只看本 intent
    assert [(r["provider"], r["model"]) for r in trail] == [("openai", "gpt-4o"),
                                                            ("deepseek", "deepseek-v3")]
    assert len(root.for_intent("i2").audit_trail()) == 1


@pytest.mark.parametrize("bad_in,bad_out", [(-1, 0), (0, -5), ("10", 0), (1.5, 0), (True, 0)])
def test_illegal_token_amounts_are_rejected(ledger, bad_in, bad_out):
    rollup = IntentRollup("T1", "i1", ledger=ledger)
    with pytest.raises(ValueError):
        rollup.record(bad_in, bad_out, "openai", "gpt-4o")
    assert ledger.buckets() == []


def test_empty_provider_and_model_fall_back_to_unknown(ledger):
    bucket = IntentRollup("T1", "i1", ledger=ledger).record(1, 1, "", "")
    assert bucket["by_provider"] == {"unknown": 2}
    assert bucket["by_model"] == {"unknown": 2}


def test_snapshot_round_trip(ledger):
    root = IntentRollup("T1", "i1", ledger=ledger)
    root.record(100, 20, "openai", "gpt-4o")
    root.for_intent("i2").record(3, 4, "deepseek", "deepseek-v3")

    restored = IntentRollup.from_dict(root.to_dict())
    assert restored.task_id == "T1" and restored.intent_id == "i1"
    assert restored.by_intent() == root.by_intent()
    assert restored.by_task() == root.by_task()
    assert restored.audit_trail() == root.audit_trail()
    assert restored.top_intents() == root.top_intents()

    restored.for_intent("i1").record(1, 1, "openai", "gpt-4o")   # 恢复后还能接着记
    assert restored.by_intent()["i1"]["total"] == 122


def test_token_bucket_dict_round_trip():
    bucket = TokenBucket("T1", "i1")
    bucket.add(5, 6, "openai", "gpt-4o")
    again = TokenBucket.from_dict(bucket.to_dict())
    assert again == bucket and again.total == 11


def test_module_level_rollup_reads_shared_ledger():
    task = "T-S25-05-gate"
    IntentRollup(task, "i1").record(30, 20, "openai", "gpt-4o")
    IntentRollup(task, "i2").record(1, 2, "openai", "gpt-4o-mini")

    one = intent_token_rollup(task, "i1")
    assert one["intent_id"] == "i1" and one["total"] == 50 and one["calls"] == 1

    whole = intent_token_rollup(task)
    assert whole["task_id"] == task and whole["total"] == 53
    assert set(whole["intents"]) == {"i1", "i2"}
    assert whole["total"] == sum(v["total"] for v in whole["intents"].values())


def test_module_level_rollup_zero_fills_unknown_intent():
    assert intent_token_rollup("T-S25-05-empty", "never") == {
        "task_id": "T-S25-05-empty", "intent_id": "never",
        "tokens_in": 0, "tokens_out": 0, "total": 0, "calls": 0}


def test_concurrent_records_are_not_lost(ledger):
    rollup = IntentRollup("T1", "i1", ledger=ledger)
    start = threading.Barrier(8)

    def worker(_n):
        start.wait()
        for _ in range(25):
            rollup.record(2, 3, "openai", "gpt-4o")

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(worker, range(8)))

    bucket = ledger.bucket("T1", "i1")
    assert bucket.calls == 200                       # 8 线程 x 25 次，一次都不能丢
    assert bucket.tokens_in == 400 and bucket.tokens_out == 600
    assert bucket.total == 1000
    assert len(ledger.audit()) == 200
