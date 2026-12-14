"""S7-01 旁路提问（side question）验证：主上下文真的零污染。

验收判据（docs/PROMPT-FINAL-2026-12-14.md §8）：主任务跑 20 步后问 3 个旁路问题，
主任务上下文 token 不增加、回答正确且只回给提问者。

这里全部用真实行为验证，不用 mock 打桩掩盖语义：
``answer_fn`` 一律注入（绝不真实调用 LLM），主上下文用可观测的最小实现，
断言覆盖消息数 / 内容摘要 / token 计数 / 对象 id / 内容快照五个维度。
"""
import gc
import json
import threading
import weakref

import pytest

from app.sidequestion import (
    AccessDeniedError,
    IsolationBreachError,
    MainContextLeakError,
    STATE_ANSWERED,
    STATE_FAILED,
    STATE_REJECTED,
    SideQuestion,
    SideQuestionError,
    SideQuestionManager,
    build_side_prompt,
    context_fingerprint,
    slice_context,
)

_ATOMS = (str, bytes, int, float, bool, type(None))


# --------------------------------------------------------------------------- 夹具

class MainContext:
    """最小可用的主任务上下文：20 步消息 + token 记账。"""

    def __init__(self, steps: int = 20, tokens_per_step: int = 40) -> None:
        self.messages = [
            {
                "role": "user" if i % 2 == 0 else "assistant",
                "content": f"step {i:02d}: probe /admin and record finding {i}",
            }
            for i in range(steps)
        ]
        self.token_count = steps * tokens_per_step
        self.summary = "main task: enumerate admin surface of target T"

    def append(self, role: str, content: str, tokens: int = 10) -> None:
        """只给反向用例用：故意往主上下文里塞内容。"""
        self.messages.append({"role": role, "content": content})
        self.token_count += tokens

    def text(self) -> str:
        return "\n".join(m["content"] for m in self.messages)

    def state(self) -> dict:
        fingerprint = context_fingerprint(self)
        return {
            "count": fingerprint["count"],
            "digest": fingerprint["digest"],
            "tokens": fingerprint["tokens"],
            "list_id": fingerprint["list_id"],
            "ids": fingerprint["ids"],
            "messages": [dict(m) for m in self.messages],
        }


def container_ids(obj) -> set:
    """对象图里的可变容器/实例 id（字符串等原子对象不参与比对）。"""
    seen, stack = set(), [obj]
    while stack:
        cur = stack.pop()
        if isinstance(cur, _ATOMS) or id(cur) in seen:
            continue
        seen.add(id(cur))
        if isinstance(cur, dict):
            stack.extend(cur.keys())
            stack.extend(cur.values())
        elif isinstance(cur, (list, tuple, set, frozenset)):
            stack.extend(cur)
    return seen


def provider_for(ctx: MainContext, marker: str = ""):
    """只读取数口：返回摘要/事实切片，不返回上下文对象本身。"""

    def provider():
        return {
            "summary": f"main summary {marker}".strip(),
            "facts": [f"fact-A {marker}".strip(), "fact-B: /admin returns 302"],
            "messages": ctx.messages,
            "token_count": ctx.token_count,
        }

    return provider


def echo_answer(prompt: str) -> tuple:
    """不持有任何上下文：答案文本来自 prompt 本身（证明没读主上下文）。"""
    question = prompt.rsplit("## 问题", 1)[-1].split("## 回答")[0].strip()
    return (f"SIDE-ANSWER::{question}", 11)


class SliceProvider:
    """带计数的 provider，用于验证管理器不保留引用。"""

    def __init__(self, ctx: MainContext) -> None:
        self.ctx = ctx
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return {
            "summary": "slice only",
            "facts": ["f-1"],
            "messages": self.ctx.messages,
            "token_count": self.ctx.token_count,
        }


# --------------------------------------------------------------------------- 主判据

def test_twenty_steps_then_three_side_questions_keep_main_context_bitwise_stable():
    """验收判据：20 步主任务 + 3 个旁路问题 → 主上下文逐位不变。"""
    ctx = MainContext(steps=20)
    manager = SideQuestionManager(task_id="task-20", answer_fn=echo_answer)
    manager.bind_main_context(ctx)
    before = ctx.state()

    questions = [
        "这个 CVE 影响哪些版本",
        "admin 面板的默认口令是什么",
        "还有哪些未授权访问的接口",
    ]
    asked = [
        manager.ask(q, asker="alice", context_provider=provider_for(ctx))
        for q in questions
    ]

    for sq in asked:
        assert isinstance(sq, SideQuestion)
        assert sq.state == STATE_ANSWERED
        assert sq.tokens == 11
        assert sq.answer == f"SIDE-ANSWER::{sq.question}"

    after = ctx.state()
    assert after == before, "主上下文被旁路提问改动了"
    assert after["count"] == 20
    assert after["tokens"] == before["tokens"] == 800

    stats = manager.stats()
    assert stats["answered"] == 3
    assert stats["side_tokens"] == 33
    assert stats["main_tokens_charged"] == 0
    assert manager.main_tokens_charged == 0
    assert manager.main_context_untouched(ctx) is True
    assert manager.assert_isolated(ctx) is True


def test_answers_land_in_side_store_and_never_show_up_in_main_context():
    ctx = MainContext(steps=20)
    manager = SideQuestionManager(task_id="task-store", answer_fn=echo_answer)
    manager.bind_main_context(ctx)

    asked = [
        manager.ask("泄漏面在哪", asker="alice", context_provider=provider_for(ctx)),
        manager.ask("版本区间是多少", asker="alice", context_provider=provider_for(ctx)),
    ]
    main_text = ctx.text()
    for sq in asked:
        assert sq.answer not in main_text
        assert sq.question not in main_text
        assert "SIDE-ANSWER" not in main_text
        assert manager.store.get(sq.id) is sq

    exported = manager.export_for_asker("alice")
    assert [item["id"] for item in exported] == [sq.id for sq in asked]
    assert [item["answer"] for item in exported] == [sq.answer for sq in asked]
    assert len(manager.store) == 2


def test_two_askers_are_mutually_invisible():
    ctx = MainContext(steps=20)
    manager = SideQuestionManager(task_id="task-askers", answer_fn=echo_answer)
    manager.bind_main_context(ctx)

    alice_q = manager.ask("alice 的旁路问题", asker="alice",
                          context_provider=provider_for(ctx, "for-alice"))
    bob_q = manager.ask("bob 的旁路问题", asker="bob",
                        context_provider=provider_for(ctx, "for-bob"))

    alice_view = manager.export_for_asker("alice")
    bob_view = manager.export_for_asker("bob")
    assert [item["id"] for item in alice_view] == [alice_q.id]
    assert [item["id"] for item in bob_view] == [bob_q.id]
    assert "bob 的旁路问题" not in json.dumps(alice_view, ensure_ascii=False)
    assert "alice 的旁路问题" not in json.dumps(bob_view, ensure_ascii=False)

    assert manager.get(alice_q.id, asker="alice") is alice_q
    with pytest.raises(AccessDeniedError):
        manager.get(alice_q.id, asker="bob")
    with pytest.raises(AccessDeniedError):
        manager.export_for_asker("")


def test_five_concurrent_questions_each_get_an_independent_context():
    """并发 5 个提问：每个用独立快照，互不含对方内容，主上下文不变。"""
    ctx = MainContext(steps=20)
    manager = SideQuestionManager(
        task_id="task-conc",
        answer_fn=echo_answer,
        per_task_quota=8,
        max_concurrency=2,
        queue_timeout=10.0,
    )
    manager.bind_main_context(ctx)
    before = ctx.state()

    results: dict[int, SideQuestion] = {}
    errors: list = []
    lock = threading.Lock()

    def worker(index: int) -> None:
        try:
            sq = manager.ask(
                f"concurrent question {index}",
                asker=f"asker-{index}",
                context_provider=provider_for(ctx, f"THREAD-{index}"),
            )
        except Exception as exc:  # noqa: BLE001 - 并发错误要回收再断言
            with lock:
                errors.append((index, exc))
            return
        with lock:
            results[index] = sq

    threads = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(20)
        assert not thread.is_alive()

    assert errors == [], f"并发提问失败: {errors}"
    assert sorted(results) == [0, 1, 2, 3, 4]
    assert all(sq.state == STATE_ANSWERED for sq in results.values())

    snapshots = [results[i].context for i in range(5)]
    blob_by_index = {
        i: json.dumps(snapshots[i], ensure_ascii=False, sort_keys=True) for i in range(5)
    }
    for i in range(5):
        assert f"THREAD-{i}" in blob_by_index[i]
        assert results[i].answer == f"SIDE-ANSWER::concurrent question {i}"
        for j in range(5):
            if j != i:
                assert f"THREAD-{j}" not in blob_by_index[i]

    id_sets = [container_ids(snapshot) for snapshot in snapshots]
    for i in range(5):
        for j in range(i + 1, 5):
            assert not (id_sets[i] & id_sets[j]), "两个旁路提问共享了快照容器"

    assert ctx.state() == before
    assert manager.main_context_untouched(ctx) is True
    assert manager.assert_isolated(ctx) is True


# --------------------------------------------------------------------------- 配额 / 并发门

def test_quota_exceeded_is_rejected_with_reason():
    ctx = MainContext(steps=20)
    manager = SideQuestionManager(
        task_id="task-quota", answer_fn=echo_answer, per_task_quota=2
    )
    manager.bind_main_context(ctx)
    before = ctx.state()

    ok = [
        manager.ask(f"quota question {i}", asker="alice",
                    context_provider=provider_for(ctx))
        for i in range(2)
    ]
    assert all(sq.state == STATE_ANSWERED for sq in ok)

    rejected = manager.ask("over quota", asker="alice", context_provider=provider_for(ctx))
    assert rejected.state == STATE_REJECTED
    assert "quota_exceeded" in rejected.reason
    assert "2/2" in rejected.reason
    assert rejected.answer is None and rejected.tokens == 0
    assert len(manager.store) == 2          # 被拒的不进旁路存
    assert manager.stats()["rejected"] == 1
    assert manager.stats()["quota_left"] == 0
    assert [item["reason"] for item in manager.rejections()][0].startswith("quota_exceeded")
    assert ctx.state() == before


def test_concurrency_limit_rejects_with_reason():
    ctx = MainContext(steps=20)
    started = threading.Event()
    release = threading.Event()

    def slow_answer(prompt: str) -> tuple:
        started.set()
        release.wait(5.0)
        return ("slow answer", 5)

    manager = SideQuestionManager(
        task_id="task-slot",
        answer_fn=slow_answer,
        max_concurrency=1,
        queue_timeout=0.2,
        per_task_quota=4,
    )
    manager.bind_main_context(ctx)

    captured: dict = {}

    def first() -> None:
        captured["sq"] = manager.ask("first slot holder", asker="alice",
                                    context_provider=provider_for(ctx))

    holder = threading.Thread(target=first, daemon=True)
    holder.start()
    try:
        assert started.wait(5.0), "第一个提问没有进入 answer_fn"
        rejected = manager.ask("second while busy", asker="bob",
                               context_provider=provider_for(ctx))
        assert rejected.state == STATE_REJECTED
        assert "concurrency_limit" in rejected.reason
        assert "max_concurrency=1" in rejected.reason or ">=" in rejected.reason
    finally:
        release.set()
        holder.join(5.0)

    assert captured["sq"].state == STATE_ANSWERED
    assert manager.stats()["answered"] == 1
    assert manager.stats()["rejected"] == 1
    assert manager.main_context_untouched(ctx) is True


# --------------------------------------------------------------------------- 删除 / 生命周期

def test_delete_history_does_not_touch_main_task():
    ctx = MainContext(steps=20)
    manager = SideQuestionManager(task_id="task-del", answer_fn=echo_answer)
    manager.bind_main_context(ctx)
    before = ctx.state()

    manager.ask("alice 删除前的问题", asker="alice", context_provider=provider_for(ctx))
    manager.ask("bob 删除前的问题", asker="bob", context_provider=provider_for(ctx))
    assert len(manager.store) == 2

    removed = manager.delete_history(asker="alice")
    assert removed == 1
    assert [item.asker for item in manager.store.all()] == ["bob"]
    assert manager.export_for_asker("alice") == []

    removed_all = manager.delete_history()
    assert removed_all == 1
    assert len(manager.store) == 0

    assert ctx.state() == before
    assert manager.main_context_untouched(ctx) is True
    assert manager.assert_isolated(ctx) is True


def test_manager_keeps_no_reference_to_main_context_or_provider():
    ctx = MainContext(steps=20)
    manager = SideQuestionManager(task_id="task-ref", answer_fn=echo_answer)
    manager.bind_main_context(ctx)

    provider = SliceProvider(ctx)
    sq = manager.ask("this must not retain me", asker="alice", context_provider=provider)
    assert sq.state == STATE_ANSWERED
    assert provider.calls == 1, "provider 只应被读取一次"

    ctx_ref = weakref.ref(ctx)
    provider_ref = weakref.ref(provider)
    del ctx, provider
    gc.collect()

    assert ctx_ref() is None, "管理器持有主上下文强引用"
    assert provider_ref() is None, "管理器持有 provider 强引用"
    assert manager.main_context_untouched() is True
    assert manager.stats()["main_tokens_charged"] == 0


# --------------------------------------------------------------------------- 快照语义

def test_snapshot_mutation_never_reaches_main_context():
    ctx = MainContext(steps=20)
    manager = SideQuestionManager(task_id="task-alias", answer_fn=echo_answer)
    manager.bind_main_context(ctx)
    before = ctx.state()

    sq = manager.ask("mutate me", asker="alice", context_provider=provider_for(ctx))
    snapshot = sq.context
    assert snapshot["kind"] == "side-snapshot"
    assert snapshot["facts"]

    assert not (container_ids(snapshot) & set(context_fingerprint(ctx)["ids"]))
    snapshot["facts"].append("INJECTED FACT")
    snapshot["facts"][0] = "rewritten"
    snapshot["summary"] = "hijacked"

    assert ctx.state() == before
    assert "INJECTED FACT" not in ctx.text()
    assert "hijacked" not in ctx.text()
    assert manager.main_context_untouched(ctx) is True


def test_slice_context_is_plain_data_without_source_objects():
    ctx = MainContext(steps=20)
    snapshot = slice_context(ctx, max_messages=3, max_chars=60)

    assert snapshot["kind"] == "side-snapshot"
    assert snapshot["message_count"] == 20
    assert snapshot["source_tokens"] == ctx.token_count
    assert snapshot["facts"] == []
    assert "step 19" in snapshot["summary"]
    assert "step 01" not in snapshot["summary"]      # 只取尾部切片，不整份搬运
    assert not (container_ids(snapshot) & container_ids(ctx))
    assert ctx.token_count == 800


def test_prompt_is_built_from_the_snapshot_only():
    ctx = MainContext(steps=20)
    captured: list = []

    def builder(question: str, snapshot: dict, *, asker: str = "") -> str:
        captured.append({"question": question, "snapshot": snapshot, "asker": asker})
        return build_side_prompt(question, snapshot, asker=asker)

    manager = SideQuestionManager(
        task_id="task-prompt", answer_fn=echo_answer, prompt_builder=builder
    )
    manager.bind_main_context(ctx)
    before = ctx.state()

    manager.ask("这个 CVE 影响哪些版本", asker="alice", context_provider=provider_for(ctx))

    assert len(captured) == 1
    assert captured[0]["question"] == "这个 CVE 影响哪些版本"
    assert captured[0]["asker"] == "alice"
    assert isinstance(captured[0]["snapshot"], dict)
    assert captured[0]["snapshot"]["kind"] == "side-snapshot"
    assert captured[0]["snapshot"]["source_digest"]
    assert ctx.state() == before


# --------------------------------------------------------------------------- 失败与反向用例

def test_answer_fn_failure_is_recorded_and_main_context_stays_clean():
    ctx = MainContext(steps=20)
    before = ctx.state()

    def boom(prompt: str) -> tuple:
        raise RuntimeError("provider exploded")

    manager = SideQuestionManager(task_id="task-fail", answer_fn=boom)
    manager.bind_main_context(ctx)

    with pytest.raises(SideQuestionError) as excinfo:
        manager.ask("will this fail", asker="alice", context_provider=provider_for(ctx))
    assert "provider exploded" in str(excinfo.value)

    stored = manager.store.all()
    assert len(stored) == 1
    assert stored[0].state == STATE_FAILED
    assert stored[0].answer is None and stored[0].tokens == 0
    assert "RuntimeError" in stored[0].error
    assert manager.export_for_asker("alice") == []
    assert manager.stats()["failed"] == 1
    assert ctx.state() == before
    assert manager.main_context_untouched(ctx) is True


def test_assert_isolated_detects_a_leaked_answer():
    """反向用例：证明隔离断言不是恒真的空壳。"""
    ctx = MainContext(steps=20)
    manager = SideQuestionManager(task_id="task-leak", answer_fn=echo_answer)
    manager.bind_main_context(ctx)
    sq = manager.ask("泄漏检测", asker="alice", context_provider=provider_for(ctx))
    assert manager.assert_isolated(ctx) is True

    ctx.append("assistant", f"顺手把旁路答案写回主任务：{sq.answer}")

    assert manager.main_context_untouched(ctx) is False
    with pytest.raises(IsolationBreachError):
        manager.assert_isolated(ctx)
    with pytest.raises(MainContextLeakError):
        manager.assert_untouched(ctx)
    assert manager.main_context_untouched(ctx) is False


def test_answer_fn_is_mandatory_and_never_defaulted_to_a_live_model():
    with pytest.raises(SideQuestionError):
        SideQuestionManager(task_id="task-no-answer-fn")
    with pytest.raises(SideQuestionError):
        SideQuestionManager(task_id="task-bad-quota", answer_fn=echo_answer,
                            per_task_quota=0)

    ctx = MainContext(steps=20)
    manager = SideQuestionManager(task_id="task-signature", answer_fn=lambda p: "not-a-tuple")
    manager.bind_main_context(ctx)
    before = ctx.state()
    with pytest.raises(SideQuestionError):
        manager.ask("bad signature", asker="alice", context_provider=provider_for(ctx))
    assert ctx.state() == before
    with pytest.raises(SideQuestionError):
        manager.ask("no asker", asker="", context_provider=provider_for(ctx))
    with pytest.raises(SideQuestionError):
        manager.ask("no provider", asker="alice", context_provider=None)


# --------------------------------------------------------------------------- 生产形态

def test_production_task_context_shape_is_supported():
    """用 app.runtime.models.TaskContext（pydantic）验证生产形态同样零污染。

    生产上下文没有 messages：上下文流是 recent_decisions / evidence_digest，
    token 记在 budget 里。旁路提问必须对这两种形态一视同仁。
    """
    from app.runtime.models import TaskContext

    ctx = TaskContext(task_id="task-prod", target="https://target.test")
    ctx.recent_decisions.extend(
        {"step": i, "action": f"probe /p/{i}", "reason": "enumerate"} for i in range(20)
    )
    ctx.budget = {"tokens_spent": 4096, "steps": 20}
    ctx.user_intent = "enumerate admin surface"

    fingerprint = context_fingerprint(ctx)
    assert fingerprint["count"] == 20
    assert fingerprint["tokens"] == 4096

    snapshot = slice_context(ctx, max_messages=3, max_chars=80)
    assert snapshot["kind"] == "side-snapshot"
    assert snapshot["message_count"] == 20
    assert snapshot["source_tokens"] == 4096
    assert "enumerate admin surface" in snapshot["summary"]
    assert "probe /p/19" in snapshot["summary"]
    assert not (container_ids(snapshot) & container_ids(ctx))

    manager = SideQuestionManager(task_id="task-prod", answer_fn=echo_answer)
    manager.bind_main_context(ctx)
    before = context_fingerprint(ctx)

    asked = [
        manager.ask(f"生产形态旁路问题 {i}", asker="alice", context_provider=lambda: ctx)
        for i in range(3)
    ]
    assert all(sq.state == STATE_ANSWERED for sq in asked)

    after = context_fingerprint(ctx)
    assert after == before
    assert ctx.budget["tokens_spent"] == 4096
    assert len(ctx.recent_decisions) == 20
    assert manager.main_context_untouched(ctx) is True
    assert manager.assert_isolated(ctx) is True

    # 反向：主任务真的往前走一步 → 必须被识别为「主上下文被改动」
    ctx.recent_decisions.append({"step": 20, "action": "probe /p/20", "reason": "more"})
    assert manager.main_context_untouched(ctx) is False
