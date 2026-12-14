"""S2-04：提示词只吃聚合 digest 与最近意图，不再逐条读假设的 status。

这些用例全部是**真调用**（不是 grep 源码）：

* 树上真的写了聚合块（``record_attempt`` → ``recompute_stats`` → ``tree["digest"]``）；
* 不同 digest → 不同的提示词文本；
* 同一个 digest 下把逐条状态改成一个上游根本不会用的名字，提示词逐字不变
  ——这正是"状态字段一改名提示词就废"这个故障的反面；
* ``recent_intents`` 被压成 confirmed/refuted/exhausted/duplicate 的计数；
* 两者都缺时退化到"无树摘要"，而不是抛异常。
"""
from __future__ import annotations

import copy
from types import SimpleNamespace

from app.agent.tree import (
    STATUS_EXHAUSTED,
    add_hypothesis,
    digest_of,
    initial_tree,
    intent_memory,
    mark_hypothesis,
    record_attempt,
    summary,
)

DIGEST_LOW = {
    "total": 2, "open": 1, "verifying": 0, "verified": 0, "exhausted": 1,
    "rejected": 0, "candidate": 0, "duplicates": 0, "attempts": 1,
    "frontier_top1": {},
}
DIGEST_HIGH = {
    "total": 7, "open": 0, "verifying": 3, "verified": 4, "exhausted": 0,
    "rejected": 0, "candidate": 0, "duplicates": 5, "attempts": 9,
    "frontier_top1": {},
}


def _tree() -> dict:
    """一棵走过一次真实梳理的树：H1 成功一次（verifying），H2 新建（open）。"""
    tree = initial_tree("http://target/", "find flag")
    record_attempt(tree, "crawl_website", {"url": "http://target/"}, status="success")
    add_hypothesis(tree, "probe /api/admin", dimension="authz")
    return tree


def test_the_tree_really_carries_an_aggregate_block() -> None:
    tree = _tree()

    digest = tree["digest"]                    # recompute_stats 真的写进去了
    assert digest["total"] == 2
    assert (digest["open"], digest["verifying"]) == (1, 1)
    assert digest["attempts"] == 1
    assert digest["frontier"] == 2             # 前沿 = open + verifying
    assert digest["frontier_top1"]["id"] == "H2"
    assert digest_of(tree)["total"] == 2       # 读口读的就是它


def test_prompt_renders_aggregate_counts_from_the_digest() -> None:
    text = summary(_tree())

    assert "树摘要：" in text
    assert "total=2" in text
    assert "open=1" in text and "verifying=1" in text
    assert "前沿=2" in text and "证据=1" in text
    assert "当前推进：H2 probe /api/admin" in text


def test_different_digest_yields_a_different_prompt() -> None:
    low, high = _tree(), _tree()
    low["digest"] = dict(DIGEST_LOW)
    high["digest"] = dict(DIGEST_HIGH)

    a, b = summary(low), summary(high)

    assert a != b
    assert "exhausted=1" in a and "exhausted=0" in b
    assert "重复=0" in a and "重复=5" in b
    assert "前沿=1" in a and "前沿=3" in b
    assert "证据=1" in a and "证据=9" in b


def test_prompt_ignores_per_hypothesis_status_values() -> None:
    """逐条状态改名 + stats 变成假数据：只要聚合块不变，提示词逐字不变。"""
    tree = _tree()
    tree["digest"] = {
        "total": 2, "open": 1, "verifying": 1, "verified": 0, "exhausted": 0,
        "rejected": 0, "candidate": 0, "duplicates": 0, "attempts": 0,
        "frontier_top1": {"id": "H2", "claim": "probe /api/admin", "dimension": "authz"},
    }
    before = summary(tree)

    for index, hyp in enumerate(tree["hypotheses"]):
        hyp["status"] = f"renamed-status-{index}"     # 上游再也不认识的写法
    tree["stats"] = {"total": 999, "open": 999, "verifying": 0, "verified": 0,
                     STATUS_EXHAUSTED: 0, "duplicates": 42}

    assert summary(tree) == before


def test_exhausted_claims_are_counted_not_listed_one_by_one() -> None:
    tree = _tree()
    retired = add_hypothesis(tree, "已排除：盲打 upload", dimension="upload")
    mark_hypothesis(tree, retired["id"], STATUS_EXHAUSTED)

    text = summary(tree)

    assert "exhausted=1" in text          # 仍然体现在聚合计数里
    assert "盲打 upload" not in text       # 但提示词不再逐条列假设


def test_recent_intents_are_aggregated_into_result_counts() -> None:
    tree = _tree()
    ctx = SimpleNamespace(recent_intents=[
        {"intent_id": "i1", "goal": "读取 /api/orders/1", "result": "confirmed"},
        {"intent_id": "i2", "goal": "越权读取 /api/orders/9", "result": "refuted"},
        {"intent_id": "i3", "goal": "重放同一请求", "result": "duplicate"},
        {"intent_id": "i4", "goal": "盲打上传", "outcome": "exhausted"},
    ])

    text = summary(tree, ctx)

    assert "最近意图 4 次：" in text
    assert "confirmed=1" in text
    assert "refuted=1" in text
    assert "exhausted=1" in text
    assert "duplicate=1" in text
    assert "- refuted: 越权读取 /api/orders/9" in text

    other = SimpleNamespace(recent_intents=[
        {"intent_id": "x1", "goal": "换一个攻击面", "result": "confirmed"}])
    assert summary(tree, other) != text                     # 记忆变了 → 提示词变了
    assert intent_memory(other)["counts"]["confirmed"] == 1


def test_intent_memory_reads_the_session_summary_too() -> None:
    ctx = SimpleNamespace(session={"recent_intents": [
        {"intent_id": "s1", "goal": "只做收集", "result": "refuted"}]})

    memory = intent_memory(ctx)

    assert memory["counts"]["refuted"] == 1
    assert memory["total"] == 1


def test_intents_carried_by_the_tree_are_used_without_a_context() -> None:
    """planner 只传树：树自己带着记忆时，不传 context 也能读出来。"""
    tree = _tree()
    tree["recent_intents"] = [
        {"intent_id": "t1", "goal": "重放同一请求", "result": "duplicate"},
        {"intent_id": "t2", "goal": "换攻击面", "result": "confirmed"},
    ]

    text = summary(tree)

    assert "最近意图 2 次：" in text
    assert "duplicate=1" in text and "confirmed=1" in text
    assert intent_memory(tree)["total"] == 2


def test_fallback_when_neither_digest_nor_intents_exist() -> None:
    assert "无树摘要" in summary(None)
    assert "无树摘要" in summary({})

    bare = initial_tree("http://target/")
    bare.pop("stats")                    # 没有 stats，也没有 digest
    assert digest_of(bare) == {}
    assert "无树摘要" in summary(bare)
    assert "无树摘要" in summary(bare, SimpleNamespace(recent_intents=[]))


def test_single_argument_call_still_works() -> None:
    """planner 里只有 ``tree_summary(tree)``——context 必须是可选参数。"""
    tree = _tree()
    text = summary(tree)                 # 不传 context 也不炸
    assert isinstance(text, str) and text.strip()
    frozen = copy.deepcopy(tree)
    assert summary(frozen) == text       # 纯函数：同一棵树读两次结果一致
