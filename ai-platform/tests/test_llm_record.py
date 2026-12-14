"""S7-02 单测：LLM 录制 + prompt hash + 回放（真实行为，无网络、无真实模型）。

覆盖点：

1. 同一 messages 在不同 ``timestamp`` / ``request_id`` / 随机 ``nonce`` 下 hash 相同；
2. 换 model 或换内容 hash 必变；
3. ``replay`` 命中时 ``fn`` **零调用**（计数器断言），未命中才调用并落库，第二次走回放；
4. memory 与 sqlite 两个 store 用**同一套用例**参数化跑，行为一致；
5. 成本按 intent / provider 分桶且金额精确；
6. 脱敏后原文（保留字面量）不出现在任何落库/导出内容里；
7. JSONL 导出可再导入（round-trip），导入后仍能零调用回放。
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from app.llmrec import (
    MASK,
    LlmRecorder,
    MemoryStore,
    ReplayMiss,
    SqliteStore,
    canonical_prompt,
    normalize_prompt,
    prompt_hash,
    request_hash,
)

SECRET = "sk-live-SUPERSECRET-9f9f9f"


# --------------------------------------------------------------------- 夹具
@pytest.fixture(params=["memory", "sqlite"])
def recorder(request, tmp_path):
    """两个 store 跑同一套用例：这就是"行为一致"的证据。"""
    if request.param == "memory":
        rec = LlmRecorder(store=MemoryStore())
    else:
        rec = LlmRecorder(db_path=str(tmp_path / "llmrec.sqlite3"))
    yield rec
    rec.close()


def msgs(text="列出 10.0.0.5 的 8080 端口上暴露的接口", *,
         request_id="req-aaa", timestamp="2026-12-14T00:00:00Z", nonce="n-1a2b"):
    """构造带 volatile 噪声的 messages（模拟真实harness每轮都会改的字段）。"""
    return [
        {"role": "system", "content": "你是渗透测试规划器",
         "request_id": request_id, "timestamp": timestamp},
        {"role": "user", "content": text,
         "meta": {"timestamp": timestamp, "request_id": request_id, "nonce": nonce}},
    ]


class Counter:
    def __init__(self, reply=("answer", 100, 20)):
        self.calls = 0
        self.reply = reply

    def __call__(self, *args, **kwargs):
        self.calls += 1
        return self.reply


# --------------------------------------------------------------------- hash
def test_normalize_prompt_drops_volatile_keys_and_sorts():
    payload = normalize_prompt(msgs())
    msg = payload["messages"][0]
    assert set(msg) == {"content", "role"}          # request_id / timestamp 已剥掉
    assert list(msg) == ["content", "role"]         # 键排序稳定
    assert payload["messages"][1]["meta"] == {}     # 嵌套 volatile 也剥掉
    assert payload["schema"]


def test_same_messages_different_noise_same_hash():
    a = msgs(request_id="req-aaa", timestamp="2026-12-14T00:00:00Z", nonce="n-1a2b")
    b = msgs(request_id="req-zzz", timestamp="2027-01-01T09:09:09Z", nonce="n-9f8e")
    assert prompt_hash(a) == prompt_hash(b)
    assert prompt_hash(a, "gpt-x") == prompt_hash(b, "gpt-x")
    assert request_hash(a) == prompt_hash(a)


def test_inline_nonce_in_text_is_scrubbed():
    a = [{"role": "user", "content": "nonce=abc123def login"}]
    b = [{"role": "user", "content": "nonce=zzz999yyy login"}]
    assert prompt_hash(a) == prompt_hash(b)


def test_hash_changes_with_model_and_content():
    base = msgs()
    assert prompt_hash(base, "gpt-x") != prompt_hash(base, "claude-y")
    assert prompt_hash(base) != prompt_hash(base, "gpt-x")
    assert prompt_hash(base) != prompt_hash(msgs(text="换一段完全不同的提示词"))


def test_canonical_prompt_is_order_insensitive():
    one = [{"role": "user", "content": "x", "a": 1, "b": 2}]
    two = [{"b": 2, "content": "x", "a": 1, "role": "user"}]
    assert canonical_prompt(one) == canonical_prompt(two)


# ---------------------------------------------------------------- 录制 + 回放
def test_record_request_then_response_persists(recorder):
    m = msgs()
    row = recorder.record_request("openai", "gpt-x", m, params={"temperature": 0},
                                  intent_id="intent-7", task_id="task-42")
    assert row.prompt_hash == prompt_hash(m, "gpt-x")
    assert recorder.store.count() == 0             # 还没响应，不落库
    recorder.record_response(row, "GET /api/users", tokens_in=120, tokens_out=18,
                             latency_ms=42.5)
    assert recorder.store.count() == 1
    stored = recorder.lookup(row.prompt_hash)
    assert stored is not None
    assert stored.provider == "openai" and stored.model == "gpt-x"
    assert stored.tokens_in == 120 and stored.tokens_out == 18
    assert stored.response == "GET /api/users"
    assert stored.intent_id == "intent-7" and stored.task_id == "task-42"
    assert stored.latency_ms == 42.5
    assert stored.ts and stored.ok


def test_replay_hit_never_calls_fn(recorder):
    m = msgs()
    row = recorder.record("openai", "gpt-x", m, "已录制响应", tokens_in=10, tokens_out=2)
    fn = Counter()
    before = recorder.store.count()
    result = recorder.replay(row.prompt_hash, fn)
    assert result.replayed is True
    assert result.response == "已录制响应"
    assert fn.calls == 0                          # 回放的定义：fn 一次都不跑
    assert recorder.store.count() == before       # 命中不写新行


def test_replay_hit_does_not_touch_fn_even_if_fn_explodes(recorder):
    """比计数器更硬的证据：命中路径根本没进 fn，所以 fn 抛异常也传不到外面。"""
    m = msgs(text="命中时 fn 一旦被调用就爆炸")
    row = recorder.record("openai", "gpt-x", m, "录制值", tokens_in=9, tokens_out=3)

    def boom(*args, **kwargs):
        raise AssertionError("命中时 fn 被调用了：回放退化成了执行")

    result = recorder.replay(row.prompt_hash, boom)
    assert result.replayed is True
    assert result.response == "录制值"
    assert result.record is not None and result.record.tokens_in == 9


def test_replay_miss_calls_fn_then_hits(recorder):
    m = msgs(text="未录制过的提示词")
    fn = Counter(("现场生成的答案", 300, 40))
    h = prompt_hash(m, "gpt-x")
    assert recorder.lookup(h) is None
    first = recorder.replay(h, fn, provider="openai", model="gpt-x", messages=m,
                            intent_id="intent-9")
    assert first.replayed is False and fn.calls == 1
    assert first.response == "现场生成的答案"
    row = recorder.lookup(h)
    assert row is not None and row.tokens_in == 300 and row.tokens_out == 40
    assert row.intent_id == "intent-9"
    second = recorder.replay(h, fn, provider="openai", model="gpt-x", messages=m)
    assert second.replayed is True and second.response == "现场生成的答案"
    assert fn.calls == 1                          # 第二次走回放，fn 没被再调用
    assert recorder.store.count() == 1


def test_replay_miss_without_fn_raises(recorder):
    with pytest.raises(ReplayMiss):
        recorder.replay("0" * 64)


def test_replay_of_error_record_is_deterministic(recorder):
    m = msgs(text="会超时的请求")
    row = recorder.record("openai", "gpt-x", m, "", tokens_in=5, tokens_out=0,
                          error="ReadTimeout")
    result = recorder.replay(row.prompt_hash, Counter())
    assert result.replayed is True and result.response == ""
    assert result.record is not None and result.record.error == "ReadTimeout"


def test_wrap_executes_once_then_replays(recorder):
    fn = Counter(("wrap-答案", 50, 5))

    @recorder.wrap(provider="openai", model="gpt-x", intent_id="intent-w")
    def ask(messages):
        fn.calls += 1
        return "wrap-答案"

    assert ask(msgs(text="wrap 场景 A")) == "wrap-答案"
    assert fn.calls == 1
    assert ask(msgs(text="wrap 场景 A", request_id="req-other")) == "wrap-答案"
    assert fn.calls == 1                          # 同 prompt → 回放，不执行
    assert ask(msgs(text="wrap 场景 B")) == "wrap-答案"
    assert fn.calls == 2
    assert recorder.store.count() == 2


def test_lookup_all_returns_every_version(recorder):
    m = msgs(text="同一提示词两次调用")
    h = prompt_hash(m, "gpt-x")
    recorder.record("openai", "gpt-x", m, "第一次", tokens_in=1, tokens_out=1)
    recorder.record("openai", "gpt-x", m, "第二次", tokens_in=1, tokens_out=1)
    assert len(recorder.lookup_all(h)) == 2
    assert recorder.lookup(h).response == "第二次"   # 取最近一次
    assert recorder.lookup("f" * 64) is None


def test_store_count_and_get(recorder):
    row = recorder.record("openai", "gpt-x", msgs(), "x")
    assert recorder.store.count() == 1
    got = recorder.store.get(row.record_id)
    assert got is not None and got.response == "x"
    recorder.store.clear()
    assert recorder.store.count() == 0


def test_stats(recorder):
    recorder.record("openai", "gpt-x", msgs(), "a", tokens_in=10, tokens_out=5)
    recorder.record("openai", "gpt-x", msgs(text="另一条"), "b", tokens_in=7,
                    tokens_out=3, error="boom")
    stats = recorder.stats()
    assert stats == {"records": 2, "hashes": 2, "errors": 1,
                     "tokens_in": 17, "tokens_out": 8}


# --------------------------------------------------------------------- 成本
PRICES = {"gpt-x": {"in": 2.0, "out": 8.0}, "claude-y": {"in": 3.0, "out": 15.0}}


def _seed_cost_rows(recorder):
    recorder.record("openai", "gpt-x", msgs(text="c1"), "r1", tokens_in=1000,
                    tokens_out=500, intent_id="intent-A")
    recorder.record("openai", "gpt-x", msgs(text="c2"), "r2", tokens_in=2000,
                    tokens_out=1000, intent_id="intent-A")
    recorder.record("anthropic", "claude-y", msgs(text="c3"), "r3", tokens_in=500,
                    tokens_out=100, intent_id="intent-B")


def test_cost_by_intent(recorder):
    _seed_cost_rows(recorder)
    by_intent = recorder.cost_by_intent(PRICES)
    # A: 1*2.0 + 0.5*8.0 = 6.0；+ 2*2.0 + 1*8.0 = 12.0 → 18.0
    assert by_intent["intent-A"] == {"calls": 2, "tokens_in": 3000,
                                     "tokens_out": 1500, "cost": 18.0}
    # B: 0.5*3.0 + 0.1*15.0 = 1.5 + 1.5 = 3.0
    assert by_intent["intent-B"] == {"calls": 1, "tokens_in": 500,
                                     "tokens_out": 100, "cost": 3.0}
    assert recorder.total_cost(PRICES) == 21.0


def test_cost_by_provider_separates_and_uses_constructor_prices(tmp_path):
    rec = LlmRecorder(db_path=str(tmp_path / "cost.sqlite3"), prices=PRICES)
    try:
        _seed_cost_rows(rec)
        by_provider = rec.cost_by_provider()
        assert by_provider["openai"]["cost"] == 18.0
        assert by_provider["anthropic"]["cost"] == 3.0
        assert by_provider["openai"]["calls"] == 2
        # 调用期注入的单价覆盖构造期
        assert rec.cost_by_provider({"gpt-x": {"in": 1.0, "out": 1.0}})["openai"]["cost"] == 4.5
    finally:
        rec.close()


def test_record_cost_helper():
    rec = LlmRecorder(store=MemoryStore(), prices=PRICES)
    row = rec.record("openai", "gpt-x", msgs(), "x", tokens_in=1000, tokens_out=1000)
    assert row.cost(PRICES) == 10.0
    assert row.tokens_total == 2000


# --------------------------------------------------------------------- 脱敏
def test_redaction_masks_secrets_before_store(recorder):
    m = [{"role": "user", "content": f"用 Authorization: Bearer {SECRET} 调接口"}]
    params = {"headers": {"Authorization": f"Bearer {SECRET}", "Cookie": "sid=abc"},
              "api_key": SECRET, "temperature": 0}
    row = recorder.record("openai", "gpt-x", m, f"token={SECRET}",
                          params=params, intent_id="intent-redact")
    stored = recorder.lookup(row.prompt_hash)
    assert stored.params["headers"]["Authorization"] == MASK
    assert stored.params["headers"]["Cookie"] == MASK
    assert stored.params["api_key"] == MASK
    assert stored.params["temperature"] == 0                 # 非敏感值不误伤
    blob = recorder.export_jsonl()
    assert SECRET not in blob                                # 原文彻底不出现
    assert "sid=abc" not in blob
    assert MASK in blob
    assert str(stored.request).find(SECRET) == -1


def test_redaction_can_be_disabled(tmp_path):
    rec = LlmRecorder(db_path=str(tmp_path / "raw.sqlite3"), redact=False)
    try:
        row = rec.record("openai", "gpt-x", msgs(), "x",
                         params={"api_key": SECRET})
        assert rec.lookup(row.prompt_hash).params["api_key"] == SECRET
    finally:
        rec.close()


# -------------------------------------------------------------- JSONL round-trip
def test_jsonl_roundtrip_and_replay(recorder, tmp_path):
    _seed_cost_rows(recorder)
    path = tmp_path / "llmrec.jsonl"
    text = recorder.export_jsonl(path)
    assert path.read_text(encoding="utf-8") == text
    lines = [line for line in text.splitlines() if line.strip()]
    assert len(lines) == 3
    assert json.loads(lines[0])["prompt_hash"]

    replay_store = SqliteStore(tmp_path / "reimport.sqlite3")
    try:
        cloned = LlmRecorder.from_jsonl(path, store=replay_store, prices=PRICES)
        assert cloned.store.count() == 3
        assert cloned.cost_by_intent() == recorder.cost_by_intent(PRICES)
        assert cloned.cost_by_intent()["intent-A"]["cost"] == 18.0
        m = msgs(text="c1")
        h = prompt_hash(m, "gpt-x")
        fn = Counter()
        result = cloned.replay(h, fn)
        assert result.replayed is True and fn.calls == 0
        assert result.response == "r1"
    finally:
        replay_store.close()


def test_import_jsonl_accepts_text(recorder):
    row = recorder.record("openai", "gpt-x", msgs(), "文本导入", intent_id="intent-i")
    text = recorder.export_jsonl()
    target = LlmRecorder(store=MemoryStore())
    assert target.import_jsonl(text) == 1
    assert target.lookup(row.prompt_hash).response == "文本导入"


# ------------------------------------------------------------------ sqlite 细节
def test_sqlite_store_has_prompt_hash_index(tmp_path):
    store = SqliteStore(tmp_path / "idx.sqlite3")
    try:
        rows = store.index_rows()
        assert ("idx_llm_records_prompt_hash", "prompt_hash") in rows
        rec = LlmRecorder(store=store)
        rec.record("openai", "gpt-x", msgs(), "x")
        # 索引真的在 sqlite 元数据里，而不是只写在注释里
        names = {name for name, _ in rows}
        assert "idx_llm_records_prompt_hash" in names
    finally:
        store.close()


def test_sqlite_rows_survive_reopen(tmp_path):
    db = tmp_path / "persist.sqlite3"
    rec = LlmRecorder(db_path=str(db))
    row = rec.record("openai", "gpt-x", msgs(), "落盘响应", tokens_in=3, tokens_out=4)
    rec.close()
    again = LlmRecorder(db_path=str(db))
    try:
        hit = again.lookup(row.prompt_hash)
        assert hit is not None and hit.response == "落盘响应"
        assert hit.tokens_in == 3 and hit.tokens_out == 4
    finally:
        again.close()


def test_sqlite_table_columns(tmp_path):
    db = tmp_path / "cols.sqlite3"
    rec = LlmRecorder(db_path=str(db))
    rec.record("openai", "gpt-x", msgs(), "x")
    rec.close()
    conn = sqlite3.connect(str(db))
    try:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(llm_records)")}
    finally:
        conn.close()
    assert {"record_id", "prompt_hash", "provider", "model", "params", "tokens_in",
            "tokens_out", "response", "latency_ms", "ts", "intent_id", "task_id",
            "error"} <= cols


# ------------------------------------------------------------------ store 直测
def test_memory_store_deepcopies():
    store = MemoryStore()
    rec = LlmRecorder(store=store)
    row = rec.record("openai", "gpt-x", msgs(), "原值")
    row.response = "外部改写"
    assert store.lookup(row.prompt_hash).response == "原值"   # 读写隔离
