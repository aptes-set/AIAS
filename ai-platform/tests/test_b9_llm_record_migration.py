"""B9-01 regression suite: legacy LLM record migration."""
from __future__ import annotations

from app.llmrec.llm_record import (
    LEGACY_FIELD_ALIASES,
    LlmRecord,
    migrate_record_dict,
    prompt_hash,
)


def test_legacy_fields_are_migrated_idempotently():
    legacy = {"id": "old-1", "prompt": [{"role": "user", "content": "hi"}],
              "input_tokens": 3, "output_tokens": 4, "created_at": "2025-01-01T00:00:00Z",
              "model": "m1", "provider": "openai"}
    migrated = migrate_record_dict(legacy)
    assert migrated["record_id"] == "old-1"
    assert migrated["request"] == [{"role": "user", "content": "hi"}]
    assert migrated["tokens_in"] == 3 and migrated["tokens_out"] == 4
    assert migrated["ts"] == "2025-01-01T00:00:00Z"
    assert migrated["prompt_hash"] == prompt_hash(migrated["request"], "m1")
    assert migrate_record_dict(migrated) == migrated  # 幂等
    assert set(LEGACY_FIELD_ALIASES) >= {"id", "prompt", "input_tokens", "output_tokens"}


def test_llm_record_from_dict_migrates_legacy_prompt_json_string():
    rec = LlmRecord.from_dict({
        "id": "r2", "prompt": '[{"role":"user","content":"hello"}]',
        "model": "m2", "input_tokens": 5, "output_tokens": 6,
    })
    assert rec.record_id == "r2"
    assert rec.request[0]["content"] == "hello"
    assert rec.tokens_in == 5 and rec.tokens_out == 6
    assert rec.prompt_hash == prompt_hash(rec.request, "m2")
