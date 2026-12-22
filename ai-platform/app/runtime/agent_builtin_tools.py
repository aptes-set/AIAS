"""Task/session facilities exposed to the AI as ordinary kernel tools.

None of these handlers chooses a next step or changes an AI verdict.  They are
thin, real-data adapters for conversation, live evidence, task state, graph
memory, optional matrix viewing and report drafts.
"""
from __future__ import annotations

import json
import logging
import zlib
from typing import Any, Mapping

from app.kernel.types import ToolSpec

logger = logging.getLogger(__name__)


def _text(value: Any) -> str:
    return str(value or "").strip()


def _client():
    from app.runtime.client import TaskRuntimeClient, current_task_client

    return current_task_client() or TaskRuntimeClient()


async def tool_schema(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    from app.runtime.agent_tools import full_tool_manifest

    name = _text(args.get("name") or args.get("tool"))
    if not name:
        return {"ok": False, "error": "name_required"}
    manifest = full_tool_manifest(name)
    if manifest is None:
        return {"ok": False, "error": f"unknown tool: {name}"}
    return {"ok": True, "tool": manifest}


async def say_to_user(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    if not task_id:
        return {"ok": False, "error": "task_id_required"}
    message = _text(args.get("message") or args.get("text") or args.get("content"))
    if not message:
        return {"ok": False, "error": "message_required"}
    kind = _text(args.get("kind")) or "message"
    try:
        view = await _client().post_message(
            task_id,
            sender="assistant",
            content=message,
            kind=kind,
            payload={"source": "say_to_user", "kind": kind},
        )
        return {"ok": True, "delivered": True, "message": view}
    except Exception as exc:  # noqa: BLE001
        logger.warning("say_to_user delivery failed: %s", exc)
        return {"ok": False, "error": f"message_delivery_failed: {type(exc).__name__}: {exc}"}


async def ask_user(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    if not task_id:
        return {"ok": False, "error": "task_id_required"}
    question = _text(args.get("question") or args.get("message") or args.get("text"))
    if not question:
        return {"ok": False, "error": "question_required"}
    payload = {"source": "ask_user", "kind": "question"}
    if isinstance(args.get("options"), list):
        payload["options"] = args["options"]
    if isinstance(args.get("context"), (dict, list, str)):
        payload["context"] = args["context"]
    try:
        view = await _client().post_message(
            task_id,
            sender="assistant",
            content=question,
            kind=_text(args.get("kind")) or "question",
            payload=payload,
        )
        return {"ok": True, "delivered": True, "awaiting_user": True, "message": view}
    except Exception as exc:  # noqa: BLE001
        logger.warning("ask_user delivery failed: %s", exc)
        return {"ok": False, "error": f"message_delivery_failed: {type(exc).__name__}: {exc}"}


async def end_turn(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    """Explicitly hand this turn back to the user without further model calls."""
    return {"ok": True, "ended": True, "reason": _text(args.get("reason")) or "ai ended turn"}


async def finish_task(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    """Finish the current task and finalize its report from stored evidence."""
    if not task_id:
        return {"ok": False, "error": "task_id_required"}
    reason = _text(args.get("reason") or args.get("summary")) or "task completed by AI"
    try:
        if _text(args.get("summary") or args.get("message")):
            await _client().post_message(
                task_id, sender="assistant",
                content=_text(args.get("summary") or args.get("message")),
                kind="message", payload={"source": "finish_task"},
            )
        completer = getattr(_client(), "complete", None)
        task = await (completer(task_id, reason) if callable(completer) else _client().finalize(task_id, reason))
        return {"ok": True, "finished": True, "task": task}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"finish_task_failed: {type(exc).__name__}: {exc}"}


def _subagent_manager():
    from app.runtime.subagents import current_subagent_manager

    return current_subagent_manager()


async def spawn_agent(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    manager = _subagent_manager()
    if manager is None:
        return {"ok": False, "error": "subagent_runtime_unavailable"}
    budget = args.get("budget") if isinstance(args.get("budget"), dict) else {}
    return await manager.spawn(
        brief=_text(args.get("brief") or args.get("task") or args.get("prompt")),
        name=_text(args.get("name")) or None,
        role=_text(args.get("role")) or "worker",
        budget=budget,
    )


async def wait_agent(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    manager = _subagent_manager()
    if manager is None:
        return {"ok": False, "error": "subagent_runtime_unavailable"}
    ids = args.get("ids") if isinstance(args.get("ids"), list) else None
    if ids is None and args.get("agent_id"):
        ids = [_text(args.get("agent_id"))]
    try:
        timeout = float(args.get("timeout")) if args.get("timeout") is not None else None
    except (TypeError, ValueError):
        timeout = None
    mode = _text(args.get("mode")) or "all"
    return await manager.wait(ids, mode=mode, timeout=timeout)


async def send_agent_message(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    manager = _subagent_manager()
    if manager is None:
        return {"ok": False, "error": "subagent_runtime_unavailable"}
    return await manager.send(_text(args.get("agent_id")), _text(args.get("message")))


async def cancel_agent(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    manager = _subagent_manager()
    if manager is None:
        return {"ok": False, "error": "subagent_runtime_unavailable"}
    return await manager.cancel(_text(args.get("agent_id")))


async def list_agents(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    manager = _subagent_manager()
    if manager is None:
        return {"ok": False, "error": "subagent_runtime_unavailable"}
    return manager.list()


async def task_state_get(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    if not task_id:
        return {"ok": False, "error": "task_id_required"}
    try:
        task = await _client().get_task(task_id)
        return {"ok": True, "task": task}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"task_state_unavailable: {type(exc).__name__}: {exc}"}


async def task_transition(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    if not task_id:
        return {"ok": False, "error": "task_id_required"}
    state = _text(args.get("state") or args.get("to") or args.get("status"))
    if not state:
        return {"ok": False, "error": "state_required"}
    try:
        task = await _client().transition(
            task_id,
            state,
            actor="ai",
            reason=_text(args.get("reason")) or "AI requested task state change",
            metadata=args.get("metadata") if isinstance(args.get("metadata"), dict) else {},
        )
        return {"ok": True, "task": task}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"task_transition_failed: {type(exc).__name__}: {exc}"}


def _matches_query(item: Any, query: str) -> bool:
    if not query:
        return True
    try:
        blob = json.dumps(item, ensure_ascii=False, default=str).lower()
    except Exception:  # noqa: BLE001
        blob = str(item).lower()
    return query.lower() in blob


def _asset_key_for_task(task_id: str) -> tuple[int | None, int | None]:
    """Return (resolved_graph_key, explicit_key_for_view).

    Standard numeric/UUID tasks use the same alias as the rest of runtime.
    Arbitrary non-hex task ids get a stable 60-bit alias so AI memory tools
    still have a real AssetGraph partition instead of silently writing to the
    global None partition.
    """
    from app.runtime.task_identity import resolve_task_key

    key = resolve_task_key(task_id)
    if key is not None:
        return key, None
    alias = zlib.crc32(str(task_id).encode("utf-8")) & ((1 << 60) - 1)
    return alias or 1, alias or 1


async def evidence_query(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    if not task_id:
        return {"ok": False, "error": "task_id_required"}
    query = _text(args.get("query") or args.get("q"))
    evidence_type = _text(args.get("type") or args.get("evidence_type")).lower()
    try:
        rows = await _client().get_evidence(task_id)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"evidence_unavailable: {type(exc).__name__}: {exc}"}
    rows = rows if isinstance(rows, list) else []
    filtered: list[Any] = []
    for row in rows:
        if isinstance(row, Mapping):
            row_type = _text(row.get("type") or row.get("evidence_type") or row.get("evidenceType")).lower()
            if evidence_type and evidence_type not in row_type:
                continue
        if _matches_query(row, query):
            filtered.append(row)
    try:
        offset = max(0, int(args.get("offset") or 0))
        limit = max(1, min(500, int(args.get("limit") or 100)))
    except (TypeError, ValueError):
        return {"ok": False, "error": "offset and limit must be integers"}
    items = filtered[offset:offset + limit]
    return {
        "ok": True,
        "task_id": task_id,
        "total": len(filtered),
        "all_total": len(rows),
        "offset": offset,
        "limit": limit,
        "has_more": offset + len(items) < len(filtered),
        "items": items,
    }


async def evidence_lookup(args: dict, *, user_id: int = 0, task_id: str = "") -> dict:
    """Resolve one raw evidence item or one raw task event by id/seq/query."""
    if not task_id:
        return {"ok": False, "error": "task_id_required"}
    evidence_id = _text(args.get("evidence_id") or args.get("evidenceId") or args.get("id"))
    query = _text(args.get("query") or args.get("q"))
    raw_seq = args.get("event_seq") if args.get("event_seq") is not None else args.get("eventSeq", args.get("seq"))
    client = _client()
    out: dict[str, Any] = {"ok": True, "task_id": task_id, "source": "task_runtime"}
    if evidence_id or query or args.get("include_evidence"):
        try:
            rows = await client.get_evidence(task_id)
        except Exception as exc:  # noqa: BLE001
            rows = []
            out["evidence_error"] = f"{type(exc).__name__}: {exc}"
        rows = rows if isinstance(rows, list) else []
        if evidence_id:
            matches = [row for row in rows if isinstance(row, Mapping)
                       and evidence_id in {
                           _text(row.get("id")), _text(row.get("evidenceId")),
                           _text(row.get("evidence_id")),
                           _text(row.get("payload", {}).get("evidence_id")
                                 if isinstance(row.get("payload"), Mapping) else ""),
                       }]
            out["evidence"] = matches[0] if matches else None
            out["matched"] = bool(matches)
        elif query or args.get("include_evidence"):
            out["evidence_matches"] = [row for row in rows if _matches_query(row, query)]
    if raw_seq is not None or query or args.get("include_events"):
        try:
            page = await client.get_events(task_id, 0)
        except Exception as exc:  # noqa: BLE001
            out["events_error"] = f"{type(exc).__name__}: {exc}"
            page = {}
        events = page.get("events") if isinstance(page, Mapping) else []
        events = events if isinstance(events, list) else []
        if raw_seq is not None:
            try:
                wanted = int(raw_seq)
            except (TypeError, ValueError):
                return {"ok": False, "error": "event_seq must be an integer"}
            matches = [ev for ev in events if isinstance(ev, Mapping)
                       and int(ev.get("seq") or -1) == wanted]
            out["event"] = matches[0] if matches else None
            out["event_matched"] = bool(matches)
        elif query:
            out["event_matches"] = [ev for ev in events if _matches_query(ev, query)][:50]
    if not any(k in out for k in ("evidence", "evidence_matches", "event", "event_matches")):
        return {"ok": False, "error": "provide evidence_id, event_seq, query or include_evidence"}
    return out


async def asset_query(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    if not task_id:
        return {"ok": False, "error": "task_id_required"}
    try:
        from app.runtime.asset_service import get_task_asset_view

        _graph_key, explicit = _asset_key_for_task(task_id)
        view = get_task_asset_view(task_id, asset_key=explicit)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"asset_query_failed: {type(exc).__name__}: {exc}"}
    query = _text(args.get("query") or args.get("q"))
    if query:
        # Filter only the returned view; the underlying graph is never changed.
        assets = [a for a in (view.get("assets") or []) if _matches_query(a, query)]
        hosts = [h for h in (view.get("hosts") or []) if _matches_query(h, query)]
        services = [s for s in (view.get("services") or []) if _matches_query(s, query)]
        return {"ok": True, "task_id": task_id, "query": query, "assets": assets,
                "hosts": hosts, "services": services, "version": view.get("version"),
                "edges": view.get("edges") or []}
    return {"ok": True, "task_id": task_id, **view}


async def asset_upsert(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    if not task_id:
        return {"ok": False, "error": "task_id_required"}
    try:
        from app.runtime import asset_service

        graph = asset_service.get_asset_graph()
        key, explicit = _asset_key_for_task(task_id)
        fields = dict(args)
        for camel, snake in (("assetType", "asset_type"), ("recordType", "record_type"),
                             ("recordValue", "record_value"), ("pageTitle", "page_title"),
                             ("statusCode", "status_code"), ("boundDomains", "bound_domains"),
                             ("appName", "app_name"), ("bundleId", "bundle_id")):
            if camel in fields and snake not in fields:
                fields[snake] = fields.pop(camel)
        asset_id = asset_service.upsert_asset(
            graph,
            asset_type=fields.get("asset_type") or fields.get("type") or "http_service",
            url=str(fields.get("url") or ""),
            method=str(fields.get("method") or ""),
            domain=str(fields.get("domain") or ""),
            ip=str(fields.get("ip") or ""),
            app_name=str(fields.get("app_name") or ""),
            bundle_id=str(fields.get("bundle_id") or ""),
            port=int(fields["port"]) if fields.get("port") not in (None, "") else None,
            service_name=str(fields.get("service_name") or ""),
            record_type=str(fields.get("record_type") or ""),
            record_value=fields.get("record_value") or (),
            technologies=fields.get("technologies") or (),
            page_title=str(fields.get("page_title") or ""),
            status_code=int(fields["status_code"]) if fields.get("status_code") not in (None, "") else None,
            params=fields.get("params") or (),
            bound_domains=fields.get("bound_domains") or (),
            task_id=key,
            src={"tool": "asset_upsert", "actor": "ai", "task_id": task_id},
        )
        view = asset_service.get_task_asset_view(task_id, asset_key=explicit)
        return {"ok": True, "asset_id": asset_id, "task_id": task_id,
                "view": view}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"asset_upsert_failed: {type(exc).__name__}: {exc}"}


def _load_exploration_graph(task_id: str):
    from app.runtime import graph_registry, exploration_store
    from app.runtime.exploration import ExplorationGraph

    graph = graph_registry.get_graph(task_id)
    if graph is None:
        store = exploration_store.get_exploration_store()
        snapshot = store.load(task_id)
        graph = (ExplorationGraph.from_snapshot(snapshot, clock=__import__("time").time)
                 if snapshot else ExplorationGraph(label=task_id, clock=__import__("time").time))
        graph_registry.register_graph(task_id, graph)
    def _persist(g):
        exploration_store.get_exploration_store().save(task_id, g.to_snapshot())
    graph.set_on_change(_persist)
    return graph


async def exploration_get(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    if not task_id:
        return {"ok": False, "error": "task_id_required"}
    try:
        graph = _load_exploration_graph(task_id)
        snapshot = graph.to_snapshot()
        return {"ok": True, "task_id": task_id, "graph": snapshot,
                "stats": graph.stats(), "snapshot_version": snapshot.get("version")}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"exploration_get_failed: {type(exc).__name__}: {exc}"}


async def exploration_update(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    if not task_id:
        return {"ok": False, "error": "task_id_required"}
    action = _text(args.get("action")).lower()
    try:
        from app.runtime import exploration_store

        graph = _load_exploration_graph(task_id)
        if action in ("add_intent", "intent_create", "add_goal"):
            payload = args.get("payload") if isinstance(args.get("payload"), Mapping) else {
                k: v for k, v in args.items()
                if k not in ("action", "payload", "priority", "anchors")
            }
            if action in ("add_goal",):
                node_id = graph.add_goal(dict(payload or {}))
            else:
                node_id = graph.add_intent(dict(payload or {}),
                                           priority=int(args.get("priority") or 0),
                                           anchors=args.get("anchors") or None,
                                           origin="ai")
            store = exploration_store.get_exploration_store()
            store.save(task_id, graph.to_snapshot())
            return {"ok": True, "node_id": node_id, "kind": "intent" if action != "add_goal" else "goal"}
        if action in ("add_hypothesis", "hypothesis_create"):
            intent_id = args.get("intent_id") or args.get("intentId")
            if intent_id in (None, ""):
                intent_id = graph.add_intent({"summary": "AI working memory", "origin": "ai"})
            payload = args.get("payload") if isinstance(args.get("payload"), Mapping) else {
                k: v for k, v in args.items()
                if k not in ("action", "payload", "intent_id", "intentId")
            }
            body = dict(payload or {})
            body.setdefault("status", "open")
            node_id = graph.add_hypothesis(int(intent_id), body)
            exploration_store.get_exploration_store().save(task_id, graph.to_snapshot())
            return {"ok": True, "node_id": node_id, "intent_id": int(intent_id)}
        if action in ("update_node", "update_hypothesis", "rewrite", "set_status"):
            node_id = args.get("node_id") if args.get("node_id") is not None else args.get("nodeId")
            if node_id in (None, ""):
                return {"ok": False, "error": "node_id_required"}
            node = graph.get_node(int(node_id))
            patch = args.get("patch") if isinstance(args.get("patch"), Mapping) else args.get("payload")
            if isinstance(patch, Mapping):
                if args.get("replace"):
                    node.payload = dict(patch)
                else:
                    node.payload.update(dict(patch))
            state = _text(args.get("state") or args.get("status"))
            if state:
                if node.kind.value == "intent":
                    graph.set_intent_state(node.id, state, reason=_text(args.get("reason")))
                else:
                    node.payload["status"] = state
            exploration_store.get_exploration_store().save(task_id, graph.to_snapshot())
            return {"ok": True, "node_id": node.id, "node": graph.to_snapshot()["nodes"]}
        if action in ("link", "merge", "relate"):
            src, dst = args.get("src") or args.get("from"), args.get("dst") or args.get("to")
            if src in (None, "") or dst in (None, ""):
                return {"ok": False, "error": "src_and_dst_required"}
            added = graph.link(int(src), _text(args.get("rel") or "lineage"),
                               int(dst), weight=float(args.get("weight") or 1.0))
            exploration_store.get_exploration_store().save(task_id, graph.to_snapshot())
            return {"ok": True, "added": added}
        return {"ok": False, "error": f"unknown exploration action: {action}"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"exploration_update_failed: {type(exc).__name__}: {exc}"}


async def report_draft(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    if not task_id:
        return {"ok": False, "error": "task_id_required"}
    markdown = _text(args.get("markdown") or args.get("content"))
    report = None
    error = ""
    try:
        report = await _client().get_report(task_id)
    except Exception as exc:  # noqa: BLE001
        error = f"{type(exc).__name__}: {exc}"
    existing = report.get("markdown") if isinstance(report, Mapping) else ""
    if not existing and isinstance(report, Mapping):
        existing = report.get("content") or ""
    return {
        "ok": True,
        "task_id": task_id,
        "report": report,
        "exists": bool(report),
        "draft": markdown or existing or "",
        "note": "Use report_finalize to persist the report." if not report else "Persisted report retrieved.",
        "lookup_error": error if not report else "",
    }


async def attack_matrix_get(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    """Optional view of attacker-matrix cards derived from real task assets."""
    if not task_id:
        return {"ok": False, "error": "task_id_required"}
    try:
        from app.runtime.asset_service import get_task_asset_view
        from app.runtime.attack_matrix import generate_cells

        _graph_key, explicit = _asset_key_for_task(task_id)
        view = get_task_asset_view(task_id, asset_key=explicit)
        cells = generate_cells(view.get("assets") or [])
        rows = [cell.as_dict() if hasattr(cell, "as_dict") else dict(cell) for cell in cells]
        return {"ok": True, "task_id": task_id, "cells": rows, "count": len(rows),
                "note": "Read-only view. The AI decides whether any cell is relevant."}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"attack_matrix_get_failed: {type(exc).__name__}: {exc}"}


async def session_history_get(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    """Read original session messages, including parts hidden by compaction."""
    if not task_id:
        return {"ok": False, "error": "task_id_required"}
    try:
        from app.runtime.agent_session import load_session_raw_state

        state = load_session_raw_state(task_id)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"session_history_unavailable: {type(exc).__name__}: {exc}"}
    raw = state.get("raw_messages") if isinstance(state, dict) else []
    raw = raw if isinstance(raw, list) else []
    query = _text(args.get("query") or args.get("q"))
    tool_call_id = _text(args.get("tool_call_id") or args.get("toolCallId"))
    rows: list[dict[str, Any]] = []
    for index, message in enumerate(raw):
        if not isinstance(message, Mapping):
            continue
        if query and not _matches_query(message, query):
            continue
        if tool_call_id and tool_call_id not in json.dumps(message, ensure_ascii=False, default=str):
            continue
        rows.append({"index": index, **dict(message)})
    try:
        offset = max(0, int(args.get("offset") or args.get("from_index") or 0))
        limit = max(1, min(500, int(args.get("limit") or 50)))
    except (TypeError, ValueError):
        return {"ok": False, "error": "offset/limit must be integers"}
    to_index = args.get("to_index")
    if to_index is not None:
        try:
            upper = int(to_index)
            rows = [row for row in rows if row["index"] < upper]
        except (TypeError, ValueError):
            return {"ok": False, "error": "to_index must be an integer"}
    items = rows[offset:offset + limit]
    return {
        "ok": True,
        "task_id": task_id,
        "total_messages": len(raw),
        "matched": len(rows),
        "offset": offset,
        "limit": limit,
        "has_more": offset + len(items) < len(rows),
        "items": items,
        "compactions": state.get("compactions") if isinstance(state, dict) else [],
    }


AGENT_BUILTIN_SCHEMAS: dict[str, dict[str, Any]] = {
    "tool_schema": {
        "type": "object",
        "properties": {"name": {"type": "string", "description": "Exact tool name"}},
        "required": ["name"],
    },
    "say_to_user": {
        "type": "object",
        "properties": {
            "message": {"type": "string", "description": "Message shown in the task conversation"},
            "kind": {"type": "string", "description": "Optional message kind (message/progress/note)"},
        },
        "required": ["message"],
    },
    "ask_user": {
        "type": "object",
        "properties": {
            "question": {"type": "string", "description": "Question or request for the user"},
            "options": {"type": "array", "items": {"type": "string"}},
            "context": {},
        },
        "required": ["question"],
    },
    "end_turn": {
        "type": "object",
        "properties": {"reason": {"type": "string"}},
    },
    "finish_task": {
        "type": "object",
        "properties": {
            "reason": {"type": "string"},
            "summary": {"type": "string"},
        },
    },
    "spawn_agent": {
        "type": "object",
        "properties": {
            "brief": {"type": "string", "description": "Self-contained task for the sub-agent"},
            "name": {"type": "string"},
            "role": {"type": "string"},
            "budget": {
                "type": "object",
                "properties": {"max_rounds": {"type": "integer"}, "tokens": {"type": "integer"}},
            },
        },
        "required": ["brief"],
    },
    "wait_agent": {
        "type": "object",
        "properties": {
            "ids": {"type": "array", "items": {"type": "string"}},
            "agent_id": {"type": "string"},
            "mode": {"type": "string", "enum": ["all", "any"]},
            "timeout": {"type": "number"},
        },
    },
    "send_agent_message": {
        "type": "object",
        "properties": {"agent_id": {"type": "string"}, "message": {"type": "string"}},
        "required": ["agent_id", "message"],
    },
    "cancel_agent": {
        "type": "object",
        "properties": {"agent_id": {"type": "string"}},
        "required": ["agent_id"],
    },
    "list_agents": {"type": "object", "properties": {}},
    "task_state_get": {"type": "object", "properties": {}},
    "task_transition": {
        "type": "object",
        "properties": {
            "state": {"type": "string"},
            "reason": {"type": "string"},
            "metadata": {"type": "object"},
        },
        "required": ["state"],
    },
    "evidence_query": {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "Full-text filter over raw evidence"},
            "type": {"type": "string", "description": "Optional evidence type"},
            "offset": {"type": "integer", "minimum": 0},
            "limit": {"type": "integer", "minimum": 1, "maximum": 500},
        },
    },
    "asset_query": {
        "type": "object",
        "properties": {"query": {"type": "string"}},
    },
    "asset_upsert": {
        "type": "object",
        "properties": {
            "asset_type": {"type": "string"},
            "url": {"type": "string"},
            "method": {"type": "string"},
            "domain": {"type": "string"},
            "ip": {"type": "string"},
            "port": {"type": "integer"},
            "service_name": {"type": "string"},
            "technologies": {"type": "array", "items": {"type": "string"}},
            "params": {"type": "array"},
            "page_title": {"type": "string"},
            "status_code": {"type": "integer"},
        },
    },
    "exploration_get": {"type": "object", "properties": {}},
    "exploration_update": {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": [
                "add_intent", "add_goal", "add_hypothesis", "update_node",
                "update_hypothesis", "rewrite", "set_status", "link", "merge", "relate",
            ]},
            "intent_id": {"type": "integer"},
            "node_id": {"type": "integer"},
            "payload": {"type": "object"},
            "patch": {"type": "object"},
            "state": {"type": "string"},
            "reason": {"type": "string"},
            "src": {"type": "integer"},
            "dst": {"type": "integer"},
            "rel": {"type": "string"},
        },
        "required": ["action"],
    },
    "report_draft": {
        "type": "object",
        "properties": {"markdown": {"type": "string"}},
    },
    "attack_matrix_get": {"type": "object", "properties": {}},
    "session_history_get": {
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "tool_call_id": {"type": "string"},
            "offset": {"type": "integer", "minimum": 0},
            "limit": {"type": "integer", "minimum": 1, "maximum": 500},
            "from_index": {"type": "integer", "minimum": 0},
            "to_index": {"type": "integer", "minimum": 0},
        },
    },
}


AGENT_BUILTIN_HANDLERS: dict[str, Any] = {
    "tool_schema": tool_schema,
    "say_to_user": say_to_user,
    "ask_user": ask_user,
    "end_turn": end_turn,
    "finish_task": finish_task,
    "spawn_agent": spawn_agent,
    "wait_agent": wait_agent,
    "send_agent_message": send_agent_message,
    "cancel_agent": cancel_agent,
    "list_agents": list_agents,
    "task_state_get": task_state_get,
    "task_transition": task_transition,
    "evidence_query": evidence_query,
    "asset_query": asset_query,
    "asset_upsert": asset_upsert,
    "exploration_get": exploration_get,
    "exploration_update": exploration_update,
    "report_draft": report_draft,
    "attack_matrix_get": attack_matrix_get,
    "session_history_get": session_history_get,
}

_TASK_EXTRA = ("user_id", "task_id")
_TASK_ONLY = ("task_id",)

AGENT_BUILTIN_TOOL_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec("tool_schema", tool_schema, extra=_TASK_EXTRA, side_effects="read",
             domains=("utility", "any"), description="View the complete schema and metadata of any tool by exact name."),
    ToolSpec("say_to_user", say_to_user, extra=_TASK_EXTRA, side_effects="write",
             domains=("conversation",), description="Send a progress note, conclusion, or statement to the user in this task conversation."),
    ToolSpec("ask_user", ask_user, extra=_TASK_EXTRA, side_effects="write",
             domains=("conversation",), description="Ask the user a direct question or request credentials, a choice, or input; ends this turn after delivery."),
    ToolSpec("end_turn", end_turn, extra=_TASK_EXTRA, side_effects="read",
             domains=("conversation",), description="Explicitly end this AI round and hand control back to the user; the runtime will not auto-wake you."),
    ToolSpec("finish_task", finish_task, extra=_TASK_EXTRA, side_effects="write",
             domains=("task",), description="Finish the task: finalize the report from stored evidence and transition the task to done. Use only when the objective is complete."),
    ToolSpec("spawn_agent", spawn_agent, extra=_TASK_EXTRA, side_effects="write",
             domains=("agents",), description="Spawn an independent parallel sub-agent with its own context and budget. Returns agent_id immediately."),
    ToolSpec("wait_agent", wait_agent, extra=_TASK_EXTRA, side_effects="read",
             domains=("agents",), description="Join sub-agents and return their structured results with evidence ids."),
    ToolSpec("send_agent_message", send_agent_message, extra=_TASK_EXTRA, side_effects="write",
             domains=("agents",), description="Send a follow-up instruction to a running sub-agent."),
    ToolSpec("cancel_agent", cancel_agent, extra=_TASK_EXTRA, side_effects="write",
             domains=("agents",), description="Cancel a running sub-agent."),
    ToolSpec("list_agents", list_agents, extra=_TASK_EXTRA, side_effects="read",
             domains=("agents",), description="List this task's sub-agents, states and evidence counts."),
    ToolSpec("task_state_get", task_state_get, extra=_TASK_EXTRA, side_effects="read",
             domains=("task",), description="Read the live task record, target, scope and state."),
    ToolSpec("task_transition", task_transition, extra=_TASK_EXTRA, side_effects="write",
             domains=("task",), description="Request a task state transition with a reason (AI authority, backend state machine applies)."),
    ToolSpec("evidence_query", evidence_query, extra=_TASK_EXTRA, side_effects="read",
             domains=("evidence",), description="Query raw task evidence records with full payloads; supports full-text/type filters and pagination."),
    ToolSpec("asset_query", asset_query, extra=_TASK_EXTRA, side_effects="read",
             domains=("asset",), description="Read the AssetGraph task view (assets, hosts, services, edges); optional full-text filter."),
    ToolSpec("asset_upsert", asset_upsert, extra=_TASK_EXTRA, side_effects="write",
             domains=("asset",), description="Create or merge an asset fact in the task's AssetGraph (domain/http service/ip/endpoint/etc.)."),
    ToolSpec("exploration_get", exploration_get, extra=_TASK_EXTRA, side_effects="read",
             domains=("memory",), description="Read the complete ExplorationGraph snapshot (goals, intents, hypotheses, facts, edges, activities)."),
    ToolSpec("exploration_update", exploration_update, extra=_TASK_EXTRA, side_effects="write",
             domains=("memory",), description="Write AI working memory in ExplorationGraph: add goals/intents/hypotheses, rewrite/update nodes, branch/merge/link."),
    ToolSpec("report_draft", report_draft, extra=_TASK_EXTRA, side_effects="read",
             domains=("report",), description="Read the current persisted report or return a supplied draft without changing it."),
    ToolSpec("attack_matrix_get", attack_matrix_get, extra=_TASK_EXTRA, side_effects="read",
             domains=("matrix",), description="Optional read-only attack-matrix cards derived from current task assets; never schedules work."),
    ToolSpec("session_history_get", session_history_get, extra=_TASK_EXTRA, side_effects="read",
             domains=("conversation",), description="Retrieve original stored session messages/tool results, including compacted history, by range or query."),
)


__all__ = [
    "AGENT_BUILTIN_HANDLERS",
    "AGENT_BUILTIN_SCHEMAS",
    "AGENT_BUILTIN_TOOL_SPECS",
    "evidence_lookup",
]
