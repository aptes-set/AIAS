"""``app.llmrec``：LLM 请求/响应录制 + 按 prompt hash 回放（S7-02）。

用途三件：**回归复现**（同一 prompt hash 直接放录制响应，耗时与费用归零）、
**成本归因**（按 intent / provider 分桶算钱）、**prompt 调试**（归一化后的
prompt + 原始响应落盘可读）。

最小用法::

    from app.llmrec import LlmRecorder, prompt_hash, replay

    rec = LlmRecorder(db_path="data/llmrec.sqlite3",
                      prices={"deepseek-chat": {"in": 0.28, "out": 0.42}})

    # 1) 手工录一条
    row = rec.record(provider="deepseek", model="deepseek-chat",
                     messages=[{"role": "user", "content": "列出 openapi 端点"}],
                     response="GET /api/users", tokens_in=120, tokens_out=18,
                     intent_id="intent-7", task_id="task-42")

    # 2) 按 hash 回放：命中不调 fn
    res = rec.replay(row.prompt_hash, lambda: "不该被调用")
    assert res.replayed and res.response == "GET /api/users"

    # 3) 装饰式：首次执行并录制，之后回放
    @rec.wrap(provider="deepseek", model="deepseek-chat")
    def ask(messages):
        return "真实模型的回答"

    # 4) 成本归因 / 导出语料
    rec.cost_by_intent()
    rec.export_jsonl("data/llmrec.jsonl")

约定：

* 本包**从不**自行调用模型，``fn`` 一律外部注入（单测里就是计数器）。
* 回放命中时 ``fn`` 零调用；未命中才调用并落库，第二次即走回放。
* 打码发生在落库前，导出的 JSONL 可直接进仓库。
* store 两种实现（memory / sqlite）共用一套语义，可互换。
"""
from .llm_record import (
    COST_UNIT,
    MASK,
    PROMPT_HASH_SCHEMA,
    SENSITIVE_KEYS,
    VOLATILE_KEYS,
    LlmRecord,
    LlmRecorder,
    MemoryStore,
    RecordStore,
    ReplayMiss,
    ReplayResult,
    SqliteStore,
    canonical_prompt,
    default_record_id,
    get_recorder,
    normalize_prices,
    normalize_prompt,
    price_for,
    prompt_hash,
    redact_obj,
    redact_text,
    request_hash,
    reset_recorder,
)

__all__ = [
    "COST_UNIT",
    "MASK",
    "PROMPT_HASH_SCHEMA",
    "SENSITIVE_KEYS",
    "VOLATILE_KEYS",
    "LlmRecord",
    "LlmRecorder",
    "MemoryStore",
    "RecordStore",
    "ReplayMiss",
    "ReplayResult",
    "SqliteStore",
    "canonical_prompt",
    "default_record_id",
    "get_recorder",
    "normalize_prices",
    "normalize_prompt",
    "price_for",
    "prompt_hash",
    "redact_obj",
    "redact_text",
    "request_hash",
    "reset_recorder",
]
