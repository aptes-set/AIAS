"""A9-05：命令 / 工具统计 / LLM 记录与用量 / webui 资源清单（ARTEX commands.go 对照）。

AIAS 已经有 ``llmrec``（录制+回放）与 ``tool_usage``（工具调用账本），但没有把它们
暴露成 ARTEX 的运维/用量 HTTP 面。本模块只做**只读聚合**，唯一写操作是删除录制：

* ``/commands``：从 ``tool_usage`` 读命令/工具调用历史（task/tool 过滤 + 分页）；
* ``/tool-stats``：复用 ``tool_usage_stats`` 的全工具汇总；
* ``/llm-records``：从 ``get_recorder().store`` 读录制，支持 task/intent/provider/model/ok
  过滤、分页与单条查询/删除（不返回 request/response 原文，避免带出 prompt 敏感内容）；
* ``/llm-usage`` / ``/llm-token-by-model`` / ``/llm-tasks``：请求数、成功失败、token、
  平均耗时、按模型/提供商/任务聚合；
* ``/webui/manifest``：前端静态资源存在性清单（默认 ``ai-platform/dist/webui``，缺失时
  ``available=false``，不伪造资源）。

边界：LLM 录制存储是进程内/llmrec 自身选择（SQLite 由调用方装配）；commands 历史粒度是
工具调用行；webui 清单不负责真正托管静态文件。
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Mapping

from app.llmrec.llm_record import LlmRecorder, get_recorder
from app.runtime.tool_usage import get_store as get_usage_store, tool_usage_stats

logger = logging.getLogger(__name__)
MAX_LIST_LIMIT = 500
MAX_WEBUI_FILES = 2000


def _recorder(recorder: LlmRecorder | None = None) -> LlmRecorder:
    return recorder if recorder is not None else get_recorder()


def _record_public(record: Any) -> dict[str, Any]:
    """录制行的对外视图：不含 request/response 原文。"""
    return {
        "record_id": record.record_id,
        "prompt_hash": record.prompt_hash,
        "provider": record.provider,
        "model": record.model,
        "tokens_in": int(record.tokens_in),
        "tokens_out": int(record.tokens_out),
        "tokens_total": int(record.tokens_total),
        "latency_ms": float(record.latency_ms),
        "ts": record.ts,
        "intent_id": record.intent_id,
        "task_id": record.task_id,
        "error": record.error,
        "ok": bool(record.ok),
        "cost": float(record.cost()),
    }


def _clamp_limit(limit: int) -> int:
    try:
        value = int(limit)
    except (TypeError, ValueError):
        value = 50
    return max(1, min(MAX_LIST_LIMIT, value))


def list_llm_records(*, recorder: LlmRecorder | None = None, task_id: str = "",
                     intent_id: str = "", provider: str = "", model: str = "",
                     ok: bool | None = None, limit: int = 50, offset: int = 0
                     ) -> dict[str, Any]:
    rec = _recorder(recorder)
    rows = rec.store.all()
    if task_id:
        rows = [r for r in rows if str(r.task_id) == str(task_id)]
    if intent_id:
        rows = [r for r in rows if str(r.intent_id) == str(intent_id)]
    if provider:
        rows = [r for r in rows if str(r.provider).lower() == str(provider).lower()]
    if model:
        rows = [r for r in rows if str(r.model) == str(model)]
    if ok is not None:
        rows = [r for r in rows if bool(r.ok) is bool(ok)]
    rows = sorted(rows, key=lambda r: (str(r.ts), str(r.record_id)), reverse=True)
    total = len(rows)
    start = max(0, int(offset or 0))
    limit = _clamp_limit(limit)
    page = rows[start:start + limit]
    return {
        "items": [_record_public(r) for r in page],
        "total": total,
        "limit": limit,
        "offset": start,
        "count": len(page),
    }


def get_llm_record(record_id: str, *, recorder: LlmRecorder | None = None
                   ) -> dict[str, Any] | None:
    rec = _recorder(recorder).store.get(str(record_id))
    return _record_public(rec) if rec is not None else None


def delete_llm_record(record_id: str, *, recorder: LlmRecorder | None = None) -> bool:
    rec = _recorder(recorder)
    return bool(rec.store.delete(str(record_id)))


def token_by_model(*, recorder: LlmRecorder | None = None) -> list[dict[str, Any]]:
    buckets: dict[tuple[str, str], dict[str, Any]] = {}
    for rec in _recorder(recorder).store.all():
        key = (str(rec.model or ""), str(rec.provider or ""))
        row = buckets.setdefault(key, {
            "model": key[0], "provider": key[1], "requests": 0,
            "tokens_in": 0, "tokens_out": 0, "tokens_total": 0,
        })
        row["requests"] += 1
        row["tokens_in"] += int(rec.tokens_in)
        row["tokens_out"] += int(rec.tokens_out)
        row["tokens_total"] += int(rec.tokens_total)
    return sorted(buckets.values(), key=lambda r: (-r["tokens_total"], r["model"], r["provider"]))


def llm_tasks(*, recorder: LlmRecorder | None = None, limit: int = 100
              ) -> list[dict[str, Any]]:
    buckets: dict[str, dict[str, Any]] = {}
    for rec in _recorder(recorder).store.all():
        task = str(rec.task_id or "")
        if not task:
            continue
        row = buckets.setdefault(task, {
            "task_id": task, "requests": 0, "ok": 0, "failed": 0,
            "tokens_in": 0, "tokens_out": 0, "tokens_total": 0, "last_ts": "",
        })
        row["requests"] += 1
        row["ok" if rec.ok else "failed"] += 1
        row["tokens_in"] += int(rec.tokens_in)
        row["tokens_out"] += int(rec.tokens_out)
        row["tokens_total"] += int(rec.tokens_total)
        row["last_ts"] = max(row["last_ts"], str(rec.ts or ""))
    rows = sorted(buckets.values(), key=lambda r: (-r["requests"], r["task_id"]))
    return rows[:max(1, min(MAX_LIST_LIMIT, int(limit or 100)))]


def llm_usage_stats(*, recorder: LlmRecorder | None = None) -> dict[str, Any]:
    records = _recorder(recorder).store.all()
    requests = len(records)
    ok_count = sum(1 for r in records if r.ok)
    tokens_in = sum(int(r.tokens_in) for r in records)
    tokens_out = sum(int(r.tokens_out) for r in records)
    latencies = [float(r.latency_ms or 0.0) for r in records]
    by_provider: dict[str, dict[str, Any]] = {}
    for rec in records:
        name = str(rec.provider or "")
        row = by_provider.setdefault(name, {
            "provider": name, "requests": 0, "tokens_total": 0,
        })
        row["requests"] += 1
        row["tokens_total"] += int(rec.tokens_total)
    return {
        "requests": requests,
        "ok": ok_count,
        "failed": requests - ok_count,
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "tokens_total": tokens_in + tokens_out,
        "latency_ms_avg": round(sum(latencies) / requests, 2) if requests else 0.0,
        "by_model": token_by_model(recorder=recorder),
        "by_provider": sorted(by_provider.values(),
                              key=lambda r: (-r["requests"], r["provider"])),
        "by_task": llm_tasks(recorder=recorder),
    }


def list_commands(*, store: Any | None = None, task_id: str = "", tool: str = "",
                  limit: int = 100, offset: int = 0) -> dict[str, Any]:
    usage_store = store or get_usage_store()
    rows = usage_store.rows(tool=(tool or None), task_id=(task_id or None))
    total = len(rows)
    ordered = sorted(rows, key=lambda r: float(r.get("at") or 0.0), reverse=True)
    start = max(0, int(offset or 0))
    limit = _clamp_limit(limit)
    page = ordered[start:start + limit]
    items = [{
        "command": str(r.get("tool") or ""),
        "tool": str(r.get("tool") or ""),
        "task_id": str(r.get("task_id") or ""),
        "ok": bool(r.get("ok")),
        "elapsed_ms": float(r.get("elapsed_ms") or 0.0),
        "error": str(r.get("error") or ""),
        "kind": str(r.get("kind") or ""),
        "at": float(r.get("at") or 0.0),
    } for r in page]
    return {"items": items, "total": total, "limit": limit, "offset": start,
            "count": len(items)}


def tool_stats(*, store: Any | None = None) -> dict[str, Any]:
    return tool_usage_stats(store=store or get_usage_store())


def webui_manifest(base_dir: str | Path | None = None) -> dict[str, Any]:
    root = Path(base_dir) if base_dir is not None else (
        Path(__file__).resolve().parents[2] / "dist" / "webui")
    files: list[dict[str, Any]] = []
    available = root.is_dir()
    if available:
        for path in sorted(root.rglob("*")):
            if len(files) >= MAX_WEBUI_FILES:
                break
            if path.is_file():
                try:
                    files.append({
                        "path": path.relative_to(root).as_posix(),
                        "size": path.stat().st_size,
                    })
                except OSError:
                    continue
    return {"available": available, "dir": str(root), "files": files,
            "count": len(files)}


__all__ = [
    "delete_llm_record", "get_llm_record", "list_commands", "list_llm_records",
    "llm_tasks", "llm_usage_stats", "token_by_model", "tool_stats", "webui_manifest",
]
