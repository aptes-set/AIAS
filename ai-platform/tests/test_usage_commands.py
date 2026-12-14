"""A9-05 regression suite: commands/tool stats + LLM records/usage + webui manifest."""
from __future__ import annotations

import importlib

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.llmrec.llm_record import LlmRecorder, MemoryStore
from app.runtime import usage_views
from app.runtime.tool_usage import MemoryToolUsageStore
from app.runtime.usage_views import (
    delete_llm_record,
    get_llm_record,
    list_commands,
    list_llm_records,
    llm_tasks,
    llm_usage_stats,
    token_by_model,
    tool_stats,
    webui_manifest,
)


def _recorder():
    clock = iter(["2026-01-01T00:00:01Z", "2026-01-01T00:00:02Z", "2026-01-01T00:00:03Z"])
    ids = iter(["rec-1", "rec-2", "rec-3"])
    return LlmRecorder(store=MemoryStore(), clock=lambda: next(clock),
                       id_factory=lambda: next(ids))


def _seed_records():
    rec = _recorder()
    rec.record(provider="openai", model="gpt-a", messages=[{"role": "user", "content": "a"}],
               response="RA", tokens_in=10, tokens_out=5, latency_ms=20,
               task_id="t1", intent_id="i1")
    rec.record(provider="openai", model="gpt-a", messages=[{"role": "user", "content": "b"}],
               response="RB", tokens_in=20, tokens_out=10, latency_ms=40,
               task_id="t1", intent_id="i2")
    rec.record(provider="deepseek", model="ds", messages=[{"role": "user", "content": "c"}],
               response="", tokens_in=7, tokens_out=0, latency_ms=10,
               task_id="t2", error="quota")
    return rec


def test_list_get_delete_records_and_hide_content():
    rec = _seed_records()
    assert get_llm_record("rec-1", recorder=rec)["model"] == "gpt-a"
    page = list_llm_records(recorder=rec, task_id="t1", limit=1, offset=0)
    assert page["total"] == 2 and page["count"] == 1
    first = page["items"][0]
    assert first["record_id"] == "rec-2"  # ts 倒序
    assert "request" not in first and "response" not in first and "content" not in str(first)
    failed = list_llm_records(recorder=rec, ok=False)
    assert failed["total"] == 1 and failed["items"][0]["record_id"] == "rec-3"
    assert list_llm_records(recorder=rec, provider="deepseek")["total"] == 1
    assert get_llm_record("missing", recorder=rec) is None
    assert delete_llm_record("rec-3", recorder=rec) is True
    assert delete_llm_record("rec-3", recorder=rec) is False
    assert list_llm_records(recorder=rec)["total"] == 2


def test_llm_usage_token_by_model_and_tasks():
    rec = _seed_records()
    stats = llm_usage_stats(recorder=rec)
    assert stats["requests"] == 3 and stats["ok"] == 2 and stats["failed"] == 1
    assert stats["tokens_in"] == 37 and stats["tokens_out"] == 15
    assert stats["tokens_total"] == 52
    assert stats["by_provider"][0]["provider"] == "openai"
    models = {row["model"]: row for row in token_by_model(recorder=rec)}
    assert models["gpt-a"]["requests"] == 2 and models["gpt-a"]["tokens_total"] == 45
    assert models["ds"]["tokens_total"] == 7
    tasks = {row["task_id"]: row for row in llm_tasks(recorder=rec)}
    assert tasks["t1"]["requests"] == 2 and tasks["t1"]["tokens_total"] == 45
    assert tasks["t2"]["failed"] == 1


def test_commands_and_tool_stats():
    store = MemoryToolUsageStore()
    store.record({"tool": "sqlmap_run", "task_id": "t1", "ok": True,
                  "elapsed_ms": 12.0, "error": "", "kind": "tool", "at": 100.0})
    store.record({"tool": "http_get", "task_id": "t1", "ok": False,
                  "elapsed_ms": 30.0, "error": "timeout", "kind": "tool", "at": 200.0})
    store.record({"tool": "sqlmap_run", "task_id": "t2", "ok": True,
                  "elapsed_ms": 8.0, "error": "", "kind": "tool", "at": 150.0})
    page = list_commands(store=store, limit=2)
    assert page["total"] == 3 and page["items"][0]["command"] == "http_get"  # 最新
    assert page["items"][0]["ok"] is False
    by_task = list_commands(store=store, task_id="t1")
    assert by_task["total"] == 2
    by_tool = list_commands(store=store, tool="sqlmap_run")
    assert by_tool["total"] == 2
    stats = tool_stats(store=store)
    assert stats["total_calls"] == 3 and {t["tool"] for t in stats["tools"]} == {
        "sqlmap_run", "http_get"}


def test_webui_manifest(tmp_path):
    missing = webui_manifest(tmp_path / "nope")
    assert missing["available"] is False and missing["files"] == []
    root = tmp_path / "webui"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text("<html></html>", encoding="utf-8")
    (root / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
    manifest = webui_manifest(root)
    assert manifest["available"] is True and manifest["count"] == 2
    assert {f["path"] for f in manifest["files"]} == {"index.html", "assets/app.js"}


def test_usage_http_routes(monkeypatch):
    usage_api = importlib.import_module("app.routers.usage_api")
    rec = _seed_records()
    store = MemoryToolUsageStore()
    store.record({"tool": "http_get", "task_id": "t1", "ok": True,
                  "elapsed_ms": 5.0, "error": "", "kind": "tool", "at": 1.0})
    monkeypatch.setattr(usage_views, "get_recorder", lambda: rec)
    monkeypatch.setattr(usage_views, "get_usage_store", lambda: store)
    app = FastAPI()
    app.include_router(usage_api.router)
    client = TestClient(app)
    assert client.get("/api/v1/llm-records").status_code == 200
    assert client.get("/api/v1/llm-records", params={"task_id": "t1"}).json()["total"] == 2
    assert client.get("/api/v1/llm-records/rec-1").json()["record_id"] == "rec-1"
    assert client.get("/api/v1/llm-records/missing").status_code == 404
    assert client.delete("/api/v1/llm-records/rec-1").status_code == 200
    assert client.delete("/api/v1/llm-records/rec-1").status_code == 404
    assert client.get("/api/v1/llm-usage").json()["requests"] == 2
    assert client.get("/api/v1/llm-token-by-model").json()["count"] == 2
    assert client.get("/api/v1/llm-tasks").json()["count"] == 2
    assert client.get("/api/v1/commands").json()["total"] == 1
    assert client.get("/api/v1/tool-stats").json()["total_calls"] == 1
    assert "available" in client.get("/api/v1/webui/manifest").json()
