"""S2.5-04 断言：tree 的版本号 CAS 与 evidence 的指纹去重。

必须真跑出来的行为：
- 写入成功版本号 +1，失败不落地（不是"看起来成功"）；
- 冲突重试上限 3 次，到顶 `requeue=True`（调用方据此把 intent 放回 queued）；
- 真并发下 N 个写者全部落地、最终状态等于 N（乐观锁要能收敛，不是靠串行）；
- 同一 fingerprint 的 evidence 第二次 put 返回同一 id 且 `created=False`；
- 多线程同时 put 同一 fingerprint，只创建一条。
"""
from __future__ import annotations

import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.runtime.optimistic import (  # noqa: E402
    RETRY_LIMIT,
    EvidenceDeduper,
    InMemoryEvidenceStore,
    VersionedTree,
    finding_fingerprint,
)


# ------------------------------------------------------------------ tree CAS
def test_apply_commits_and_bumps_version():
    tree = VersionedTree({"counter": 0})

    def bump(state):
        state["counter"] = state.get("counter", 0) + 1

    ok, version, attempts = tree.apply("i34", bump)      # 支持三元组解包
    assert (ok, version, attempts) == (True, 1, 1)
    assert tree.state == {"counter": 1}
    assert tree.version == 1
    assert tree.history[-1]["intent_id"] == "i34"        # 写者留痕，出问题能追人


def test_mutate_returning_new_state_is_honoured():
    tree = VersionedTree({"a": 0})
    outcome = tree.apply("i1", lambda _state: {"a": 99})
    assert outcome.ok and tree.state == {"a": 99}


def test_stale_base_version_is_a_conflict_not_a_blind_write():
    tree = VersionedTree({"counter": 0})
    tree.commit({"counter": 41}, intent_id="i-other")     # 版本已经变成 1

    outcome = tree.apply("i34", lambda s: {**s, "counter": s["counter"] + 1},
                         base_version=0)
    assert outcome.ok is True and outcome.attempts >= 2   # 发现过期后按最新版本重算
    assert tree.state == {"counter": 42}
    assert tree.version == 2


def test_conflict_retries_three_times_then_requires_requeue():
    tree = VersionedTree({"counter": 0})

    def always_conflicted(state):
        tree.commit({"counter": state.get("counter", 0)}, intent_id="i-rival")
        state["counter"] = state.get("counter", 0) + 1
        return state

    outcome = tree.apply("i34", always_conflicted)

    assert outcome.ok is False
    assert outcome.requeue is True                        # 语义：intent 回 queued
    assert outcome.attempts == RETRY_LIMIT + 1             # 1 次首试 + 3 次重试
    assert outcome.intent_id == "i34"
    assert "冲突" in (outcome.error or "")
    # 失败绝不落地：树里只有竞争者写进去的内容
    assert tree.state == {"counter": 0}
    assert tree.version == RETRY_LIMIT + 1


def test_retry_limit_is_configurable():
    tree = VersionedTree({}, retry_limit=1)
    outcome = tree.apply("i1", lambda s: (tree.commit({"x": 1}), s)[1])
    assert outcome.requeue is True and outcome.attempts == 2


def test_mutate_error_is_not_a_requeue():
    tree = VersionedTree({"counter": 0})

    def boom(_state):
        raise RuntimeError("逻辑写错了")

    outcome = tree.apply("i34", boom)
    assert outcome.ok is False and outcome.requeue is False   # 代码 bug 不该回 queued
    assert "RuntimeError" in (outcome.error or "")
    assert tree.version == 0 and tree.state == {"counter": 0}


def test_mutate_must_return_dict():
    tree = VersionedTree({})
    outcome = tree.apply("i1", lambda _s: 42)
    assert outcome.ok is False and "dict" in (outcome.error or "")


def test_two_real_competitors_converge_and_one_conflict_happens():
    tree = VersionedTree({"counter": 0})
    start = threading.Barrier(2)

    def worker(intent_id):
        start.wait()
        return tree.apply(intent_id, lambda s: (time.sleep(0.05),
                                                s.__setitem__("counter", s["counter"] + 1),
                                                s)[2])

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = [f.result() for f in [pool.submit(worker, "i-a"), pool.submit(worker, "i-b")]]

    assert all(o.ok for o in outcomes)                     # 都落地，没有丢写
    assert tree.state == {"counter": 2}
    assert tree.version == 2
    assert tree.conflicts >= 1                             # 真撞上过，才叫乐观锁
    assert sorted(o.attempts for o in outcomes) == [1, 2]  # 输的那个重试一次就成功


def test_many_writers_all_land():
    tree = VersionedTree({"counter": 0})
    start = threading.Barrier(8)

    def worker(intent_id):
        start.wait()
        return tree.apply(intent_id, lambda s: (time.sleep(0.001),
                                                s.__setitem__("counter", s["counter"] + 1),
                                                s)[2], max_retries=30)

    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(worker, [f"i{n}" for n in range(8)]))

    assert all(o.ok for o in outcomes)
    assert tree.state == {"counter": 8}
    assert tree.version == 8
    assert len({o.new_version for o in outcomes}) == 8       # 每个写者拿到唯一版本号


# ------------------------------------------------------------- 指纹 / 去重
def test_fingerprint_normalises_url_case_and_order():
    base = finding_fingerprint("T1", "sql_injection", "http://e.com/a/b?id=1", "id")
    variants = [
        finding_fingerprint("t1", "SQL Injection", "HTTP://E.COM/a/b/?id=1", "ID"),
        finding_fingerprint(" T1 ", "sql-injection", "http://e.com/a/b?id=1#frag", "id"),
        finding_fingerprint("T1", "sql_injection", "http://e.com:80/a/b?id=1", "id"),
        finding_fingerprint("T1", "sql_injection", "http://e.com/a/b/?id=1&", "id"),
    ]
    assert all(v == base for v in variants)
    assert base.startswith("fp_")


def test_fingerprint_sorts_query_and_keeps_discriminating():
    ordered = finding_fingerprint("T1", "xss", "http://e.com/s?a=1&b=2", "q")
    assert finding_fingerprint("T1", "xss", "http://e.com/s?b=2&a=1", "q") == ordered
    assert finding_fingerprint("T1", "xss", "http://e.com/s?a=1&b=3", "q") != ordered
    assert finding_fingerprint("T1", "sqli", "http://e.com/s?a=1&b=2", "q") != ordered
    assert finding_fingerprint("T2", "xss", "http://e.com/s?a=1&b=2", "q") != ordered
    assert finding_fingerprint("T1", "xss", "http://e.com/s?a=1&b=2", "other") != ordered
    assert finding_fingerprint("T1", "xss", "http://e.com/s?a=1&b=2#f", "q") == ordered


def test_fingerprint_requires_url():
    with pytest.raises(ValueError):
        finding_fingerprint("T1", "xss", "", "q")


def test_put_is_idempotent_per_fingerprint():
    deduper = EvidenceDeduper()
    first = deduper.put(task_id="T1", vuln_type="sqli", url="http://e.com/x?id=1", param="id")
    second = deduper.put(task_id="T1", vuln_type="sqli", url="http://e.com/x?id=1#frag", param="ID")

    assert first.created is True
    assert second.created is False
    assert second.evidence_id == first.evidence_id          # 幂等：同一 id
    assert len(deduper) == 1
    assert deduper.created_count == 1 and deduper.duplicate_count == 1


def test_different_finding_creates_second_evidence():
    deduper = EvidenceDeduper()
    a = deduper.put({"task_id": "T1", "vuln_type": "sqli", "url": "http://e.com/x", "param": "id"})
    b = deduper.put({"task_id": "T1", "vuln_type": "sqli", "url": "http://e.com/y", "param": "id"})
    assert a.created and b.created and a.evidence_id != b.evidence_id
    assert len(deduper) == 2


def test_injectable_store_shares_dedup_across_instances():
    store = InMemoryEvidenceStore()
    first = EvidenceDeduper(store).put(task_id="T1", vuln_type="xss", url="http://e.com/q", param="q")
    second = EvidenceDeduper(store).put(task_id="T1", vuln_type="xss", url="http://e.com/q", param="q")

    assert first.created is True and second.created is False
    assert second.evidence_id == first.evidence_id
    assert len(store) == 1


def test_concurrent_put_creates_exactly_one():
    deduper = EvidenceDeduper()
    start = threading.Barrier(16)

    def worker(_n):
        start.wait()
        return deduper.put(task_id="T1", vuln_type="sqli", url="http://e.com/x?id=1",
                           param="id")

    with ThreadPoolExecutor(max_workers=16) as pool:
        outcomes = list(pool.map(worker, range(16)))

    assert sum(1 for o in outcomes if o.created) == 1        # 只有一条真的建了
    assert len({o.evidence_id for o in outcomes}) == 1       # 所有调用拿到同一个 id
    assert len(deduper) == 1
    assert deduper.created_count == 1 and deduper.duplicate_count == 15
