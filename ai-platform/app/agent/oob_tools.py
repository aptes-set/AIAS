"""P6 OOB 工具：oob_probe / oob_poll。

- ``oob_probe``：给当前任务分配一个 OOB token，返回可直接注入的模板（SSRF/Log4j/XXE/DNS）。
- ``oob_poll``：长轮询等待回连；命中后用 backend 内部 API 写 ``task_evidence``
  （evidence_type=``oob_callback``），把"盲打"变成可引用的证据。

设计口径：
- 一切以 token 为边界：token 属于任务，跨任务查询在服务层就是 403，这里再挡一层；
- 回连正文只当数据，不拼进指令，不做任何"看到 body 就执行"的事；
- 没有回连不是错误：返回 ``hit=false`` + 可执行建议，让模型继续换机制，而不是失败收场。
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from app.oob.store import get_store
from app.oob.templates import templates

logger = logging.getLogger(__name__)

TOOL_OOB_PROBE = {
    "type": "function",
    "function": {
        "name": "oob_probe",
        "description": (
            "Allocate an out-of-band (OOB) callback token for the current task and return "
            "ready-to-inject payload templates (HTTP URL, DNS name, Log4j JNDI, XXE entity). "
            "Use it for BLIND vulnerabilities (blind SSRF/XXE/RCE/Log4j) where the response "
            "gives no signal. After injecting a template, call oob_poll with the returned token."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": ["http", "dns", "both"],
                         "description": "Which callback channel to use (default both)"},
                "ttl": {"type": "integer", "minimum": 30, "maximum": 86400,
                        "description": "Token lifetime in seconds (default 3600)"},
                "note": {"type": "string",
                         "description": "Why this token exists, e.g. 'blind ssrf on /fetch?url='"},
            },
            "required": [],
        },
    },
}

TOOL_OOB_POLL = {
    "type": "function",
    "function": {
        "name": "oob_poll",
        "description": (
            "Poll an OOB token for callbacks. On a hit the callback is persisted as task evidence "
            "(evidence_type=oob_callback) and its evidence id is returned, which is what turns a "
            "blind finding into a confirmed one. Returns hit=false when nothing arrived yet."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "token": {"type": "string", "description": "Token returned by oob_probe"},
                "timeout": {"type": "integer", "minimum": 0, "maximum": 60,
                            "description": "Seconds to wait for a callback (default 20)"},
            },
            "required": ["token"],
        },
    },
}

OOB_TOOL_SCHEMAS = [TOOL_OOB_PROBE, TOOL_OOB_POLL]


def _task_id_of(args: dict, task_id: str) -> str:
    return str(args.get("task_id") or task_id or "").strip()


async def _oob_probe(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    tid = _task_id_of(args, task_id)
    if not tid:
        return {"error": "task_id_required",
                "hint": "oob_probe must run inside a task (no task_id in context)"}
    kind = str(args.get("kind") or "both")
    if kind not in ("http", "dns", "both"):
        kind = "both"
    ttl = args.get("ttl")
    try:
        record = await get_store().create_token(
            tid, kind=kind,
            ttl=int(ttl) if ttl is not None else None,
            note=str(args.get("note") or ""),
        )
    except Exception as exc:  # noqa: BLE001 工具层不抛异常
        logger.exception("oob_probe failed")
        return {"error": f"oob_token_create_failed:{type(exc).__name__}"}
    payload = templates(record["token"])
    return {
        "ok": True,
        "token": record["token"],
        "task_id": tid,
        "kind": record["kind"],
        "expires_at": record["expires_at"],
        "ttl": record["ttl"],
        "templates": payload,
        "next": "inject a template into the vulnerable parameter, then call oob_poll with this token",
    }


def _summarize(entry: dict) -> dict:
    return {
        "protocol": entry.get("protocol"),
        "method": entry.get("method"),
        "path": str(entry.get("path") or "")[:300],
        "source_ip": entry.get("source_ip"),
        "body_preview": str(entry.get("body") or "")[:400],
        "received_at": entry.get("received_at"),
    }


async def _oob_poll(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    token = str(args.get("token") or "").strip()
    if not token:
        return {"error": "token_required"}
    tid = _task_id_of(args, task_id)
    timeout = args.get("timeout")
    try:
        wait_seconds = min(max(int(timeout if timeout is not None else 20), 0), 60)
    except (TypeError, ValueError):
        wait_seconds = 20

    store = get_store()
    deadline = time.monotonic() + wait_seconds
    items: list[dict] = []
    info: dict[str, Any] | None = None
    while True:
        info = await store.get_token(token)
        if info is None:
            return {"error": "token_not_found_or_expired",
                    "hint": "token TTL elapsed or token belongs to another run; call oob_probe again"}
        if tid and str(info.get("task_id") or "") != tid:
            return {"error": "cross_task_forbidden",
                    "hint": "this token belongs to another task; never read other tasks' callbacks"}
        items = await store.list_callbacks(token)
        if items or time.monotonic() >= deadline:
            break
        await asyncio.sleep(1.0)

    if not items:
        return {
            "ok": True,
            "hit": False,
            "count": 0,
            "token": token,
            "waited_seconds": wait_seconds,
            "hint": "no callback yet: verify the injected payload actually reached the target, "
                    "try the DNS template or a different injection point, then poll again",
        }

    evidence_ids: list[str] = []
    if tid:
        try:
            from app.runtime.client import TaskRuntimeClient

            client = TaskRuntimeClient()
            for entry in items[:5]:
                resp = await client.add_evidence(
                    tid,
                    "oob_callback",
                    source=f"{entry.get('protocol')}://{entry.get('path') or entry.get('qname') or token}",
                    summary=(f"OOB {entry.get('protocol')} callback from {entry.get('source_ip')} "
                             f"method={entry.get('method')}"),
                    payload={
                        "token": token,
                        "protocol": entry.get("protocol"),
                        "method": entry.get("method"),
                        "path": entry.get("path"),
                        "source_ip": entry.get("source_ip"),
                        "body": str(entry.get("body") or "")[:2000],
                        "received_at": entry.get("received_at"),
                    },
                )
                evidence_id = str((resp or {}).get("id") or "")
                if evidence_id:
                    evidence_ids.append(evidence_id)
        except Exception as exc:  # noqa: BLE001 证据写入失败要显式告诉模型
            logger.exception("oob_poll evidence write failed")
            return {
                "ok": True,
                "hit": True,
                "count": len(items),
                "callbacks": [_summarize(i) for i in items[:5]],
                "evidence_ids": [],
                "evidence_error": f"{type(exc).__name__}: {exc}",
            }

    return {
        "ok": True,
        "hit": True,
        "count": len(items),
        "token": token,
        "callbacks": [_summarize(i) for i in items[:5]],
        "evidence_ids": evidence_ids,
        "verdict": "confirmed" if evidence_ids else "observed_without_evidence",
        "reason": ("OOB 回连由目标侧发起（服务端/带外协议），请求不经过我方主动探测，"
                   "因此可证明盲漏洞真实存在" if evidence_ids else
                   "收到回连但证据写入失败，先修证据链再宣称 confirmed"),
    }


OOB_HANDLERS = {
    "oob_probe": _oob_probe,
    "oob_poll": _oob_poll,
}
