"""
Agent Tool 执行器：根据 tool 名分发到本地 service 或 backend HTTP。

- LOCAL tool：直接 import ai-platform 内的 service（零 HTTP 开销）
- HTTP tool：调用 backend 的 REST 接口（跨进程）

所有 tool 执行**不抛异常**，失败返回 {"error": "..."}，让 LLM 看到并决策。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import traceback
import uuid
from typing import Any

import httpx

from app.agent.tools import TOOL_NAMES
from app.agent.utility_tools import UTILITY_TOOL_SCHEMAS, dispatch as utility_dispatch
from app.agent.ctf_tools import CTF_HANDLERS, CTF_TOOL_SCHEMAS
from app.agent.web_tools import WEB_HANDLERS, WEB_TOOL_SCHEMAS
from app.agent.binary_tools import BINARY_HANDLERS, BINARY_TOOL_SCHEMAS
from app.agent.forensics_tools import FORENSICS_HANDLERS, FORENSICS_TOOL_SCHEMAS
from app.agent.cloud_tools import CLOUD_HANDLERS, CLOUD_TOOL_SCHEMAS
from app.agent.crypto_tools import CRYPTO_HANDLERS, CRYPTO_TOOL_SCHEMAS
from app.agent.network_tools import NETWORK_HANDLERS, NETWORK_TOOL_SCHEMAS
from app.agent.web3_tools import WEB3_HANDLERS, WEB3_TOOL_SCHEMAS
from app.agent.ics_tools import ICS_HANDLERS, ICS_TOOL_SCHEMAS
from app.agent.ad_endpoint_tools import (
    AD_HANDLERS, AD_TOOL_SCHEMAS, ENDPOINT_HANDLERS, ENDPOINT_TOOL_SCHEMAS)
from app.agent.privacy_tools import PRIVACY_HANDLERS, PRIVACY_TOOL_SCHEMAS
from app.agent.oob_tools import OOB_HANDLERS, OOB_TOOL_SCHEMAS
from app.agent.authz_tools import AUTHZ_HANDLERS, AUTHZ_TOOL_SCHEMAS
from app.agent.construct_tools import CONSTRUCT_HANDLERS, CONSTRUCT_TOOL_SCHEMAS
from app.agent.logic_tools import LOGIC_HANDLERS, LOGIC_TOOL_SCHEMAS
from app.agent.mechanism_tools import MECHANISM_HANDLERS, MECHANISM_TOOL_SCHEMAS
from app.agent.platform_tools import PLATFORM_HANDLERS, PLATFORM_TOOL_SCHEMAS
from app.agent.pivot_tools import PIVOT_HANDLERS, PIVOT_TOOL_SCHEMAS
from app.agent.login_handoff_tool import LOGIN_HANDOFF_HANDLERS, LOGIN_HANDOFF_TOOL_SCHEMAS
from app.agent.report_tools import REPORT_HANDLERS, REPORT_TOOL_SCHEMAS
from app.runtime.agent_builtin_tools import (
    AGENT_BUILTIN_TOOL_SPECS,
    evidence_lookup,
)
from app.kernel import InvocationContext, ToolSpec, register
from app.kernel.context import current_extra, take_once_approval
from app.kernel.invoke import invoke_tool
from app.runtime.verification_gate import (
    record_backend_result,
    verify_finding_claim,
)


logger = logging.getLogger(__name__)


BACKEND_URL = os.getenv("BACKEND_URL", "http://backend:8080")
INTERNAL_API_TOKEN = os.getenv("INTERNAL_API_TOKEN", "")
HTTP_TIMEOUT = 120.0

# 内部服务认证头（调用 backend 内部接口用）
_INTERNAL_HEADERS = {"X-Internal-Token": INTERNAL_API_TOKEN} if INTERNAL_API_TOKEN else {}


async def execute_tool(name: str, args: dict, user_id: int = 0, task_id: str = "") -> dict:
    """执行 tool（薄适配器）。

    真正的流程在 :mod:`app.kernel.invoke`（ADR-004）：
    ``resolve -> policy -> execute -> post-hooks``。
    本函数只负责把旧签名 ``(name, args, user_id, task_id)`` 映射成 InvocationContext，
    保证对外行为与重构前逐字一致。
    """
    ctx = InvocationContext(
        user_id=user_id,
        task_id=task_id,
        # P1：把"当前交战/已批准动作"从 contextvar 带进策略层（见 app.kernel.context）
        extra=current_extra(),
    )
    # 自定义工具也走 invoke_tool：kernel.catalog 解析动态源，策略链、审批与
    # tool_usage 记账因此与内置工具共用同一条执行路径，没有旁路可漏。
    result = await invoke_tool(name, args, ctx)
    # 一次性审批：执行成功后才消费；失败/挂起不消费
    if isinstance(result, dict) and not result.get("blocked") and not result.get("pending_approval") \
            and not result.get("error"):
        approval_id = take_once_approval(name)
        if approval_id:
            try:
                from app.clients import backend as backend_client

                await backend_client.consume_approval(user_id, int(approval_id))
            except Exception:  # noqa: BLE001 消费失败不改变工具结果
                logger.exception("consume once approval failed id=%s", approval_id)
    return result


# ---------------------------------------------------------------- 内联工具 dispatcher
# 这几个原本直接写在 execute_tool 里；抽出来才能进注册表（工具与 invoke 解耦）。

async def _dispatch_crawl_website(args: dict) -> dict:
    return await _http_post("/api/crawler/sync-crawl", {
        "url": args.get("url", ""),
        "maxDepth": args.get("max_depth", 3),
        "maxUrls": args.get("max_urls", 200),
    })


async def _dispatch_fetch_js_content(args: dict) -> dict:
    return await _http_get("/api/crawler/fetch-js", {"url": args.get("url", "")})


async def _dispatch_search_knowledge(args: dict) -> dict:
    """知识检索（含无题解护栏，ADR-006 / P1 Step 5）。

    护栏在**发请求之前**判：命中即拒，不消耗检索预算，也不把题解拉进上下文。
    """
    from app.kb.governance import TenantRequired
    from app.guard import check_query, check_result, record_stat
    from app.kernel.context import get_ctf

    # P14 fail-closed：没有租户身份就不检索。以前这里会静默用 public，
    # 结果"任何没带头的调用方都能读到公共知识以外的东西"（实测跨交战可见）。
    # 身份来源：X-Tenant（中间件已装好）→ 任务上下文（worker 的 engagement）。
    from app.tenant import current_or_resolved_actor
    actor = current_or_resolved_actor()
    if actor is None:
        from app.tenant import tenant_error_payload
        return tenant_error_payload(TenantRequired("missing_actor", purpose="search_knowledge"))

    ctf = get_ctf()
    raw_query = str(args.get("query", "") or "")
    decision = check_query(raw_query, ctf=ctf)
    if not decision.allowed:
        record_stat(decision.rule)
        return {
            "error": "guard_blocked",
            "rule": decision.rule,
            "reason": decision.reason,
        }
    query = decision.sanitized or raw_query

    from app.kb.retriever import hybrid_search
    from app.kb.governance import acting_as
    with acting_as(actor):
        hits = await hybrid_search(
            query=query,
            top_k=min(int(args.get("top_k") or 5), 20),
        )
    results = []
    dropped = 0
    for hit in (hits or []):
        text = getattr(hit, "text", "") or ""
        if not check_result(text, query=query, ctf=ctf):
            dropped += 1
            continue
        results.append({
            "text": text[:2000],
            "score": float(getattr(hit, "score", 0.0) or 0.0),
            "metadata": getattr(hit, "metadata", {}) or {},
        })
    out = {"results": results, "tenant": actor.tenant}
    if decision.action == "redact":
        out["guard"] = {"action": "redact", "rule": decision.rule}
    if dropped:
        out["guard_dropped"] = dropped
    return out


async def _dispatch_execute_code(args: dict, task_id: str = "") -> dict:
    """执行代码。

    P4（ADR-007）：由 ``app.sandbox.client`` 选后端——``process`` 是旧沙箱，
    ``runner`` 是任务级 bwrap 命名空间（可装包/编译/起服务）。``task_id`` 决定
    复用哪个任务环境；为空时 runner 建临时环境、跑完即销毁。
    """
    from app.sandbox.client import execute_code
    # P4.5：任务有目标时，沙箱默认允许出网（不再要求模型显式传 network=true）。
    # 白名单仍只放“本任务已登记的目标 + runner 全局镜像源”，不是无限制出网。
    from app.security.egress import current_task_hosts

    task_hosts = sorted(current_task_hosts())
    network = args.get("network")
    if network is None:
        network = bool(task_hosts)
    allow_hosts = task_hosts if network else None
    return await execute_code(
        task_id=task_id or "",
        language=args.get("language", "python"),
        code=args.get("code", ""),
        timeout=int(args.get("timeout", 60)),
        stdin=args.get("stdin", ""),
        network=bool(network),
        profile=args.get("profile"),
        snapshot_before=args.get("snapshot_before"),
        allow_hosts=allow_hosts,
    )


async def _dispatch_forge_tool(args: dict, task_id: str = "") -> dict:
    """P4-4 ToolForge：脚本必须先过回归，才注册成临时工具。"""
    from app.forge import get_forge

    forge = get_forge()
    await forge.ensure_loaded()
    return await forge.forge(
        name=str(args.get("name") or ""),
        description=str(args.get("description") or ""),
        language=str(args.get("language") or "python"),
        code=str(args.get("code") or ""),
        cases=args.get("cases") or [],
        timeout=int(args.get("timeout") or 60),
        task_id=task_id or "",
    )


async def _dispatch_sandbox_http(args: dict, task_id: str = "") -> dict:
    """P4-6：在任务沙箱里发 HTTP（实现器默认走这里）。"""
    from app.sandbox.client import http_in_sandbox
    from app.security.egress import current_task_hosts

    return await http_in_sandbox(
        task_id=task_id or "",
        method=str(args.get("method") or "GET"),
        url=str(args.get("url") or ""),
        headers=args.get("headers") or {},
        body=str(args.get("body") or ""),
        timeout=int(args.get("timeout") or 30),
        allow_hosts=sorted(current_task_hosts()),
    )


async def _http_post(path: str, body: dict) -> dict:
    url = BACKEND_URL.rstrip("/") + path
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=HTTP_TIMEOUT) as client:
            r = await client.post(url, json=body, headers=_INTERNAL_HEADERS)
            r.raise_for_status()
            data = r.json()
            # backend 返回 {"code":200,"data":{...}} → 解包 data
            if isinstance(data, dict) and "data" in data and data.get("code") == 200:
                return data["data"] if data["data"] is not None else {}
            return data if isinstance(data, dict) else {"raw": str(data)}
    except Exception as e:
        return {"error": f"HTTP POST {path} failed: {type(e).__name__}: {e}"}


async def _http_get(path: str, params: dict) -> dict:
    url = BACKEND_URL.rstrip("/") + path
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=HTTP_TIMEOUT) as client:
            r = await client.get(url, params=params, headers=_INTERNAL_HEADERS)
            r.raise_for_status()
            data = r.json()
            if isinstance(data, dict) and "data" in data and data.get("code") == 200:
                return data["data"] if data["data"] is not None else {}
            return data if isinstance(data, dict) else {"raw": str(data)}
    except Exception as e:
        return {"error": f"HTTP GET {path} failed: {type(e).__name__}: {e}"}


# =====================================================
# M4 新工具实现
# =====================================================

async def _dispatch_http_request(args: dict, user_id: int, task_id: str) -> dict:
    from app.collector.http_engine import get_engine
    from app.collector.session import get_store, _extract_set_cookies
    from app.collector.spec import RequestSpec

    # M9.7 档位B: resume_mode guard — 拒绝执行 step < cursor 的剧本调用
    _lbl = args.get("label") or ""
    if _lbl.startswith("playbook:") and task_id:
        try:
            _parts = _lbl.split(":")
            if len(_parts) >= 4:
                _n = int(_parts[2].replace("step", ""))
                from app.agent.task_registry import get_registry
                try:
                    _t = get_registry().get(task_id)
                except RuntimeError:
                    _t = None  # registry 未初始化（测试环境），跳过 guard
                if _t and getattr(_t, "resume_mode", False) and _n < getattr(_t, "playbook_cursor", 0):
                    return {
                        "error": f"resume_mode guard: step{_n} 已完成（cursor={_t.playbook_cursor}），请从 step{_t.playbook_cursor} 继续",
                        "resume_blocked": True,
                    }
        except (ValueError, AttributeError):
            pass

    store = get_store()
    cur = store.current(user_id)
    # 自动带上登录态：没有显式 sessionId、当前也没选中会话时，
    # 尝试恢复本任务落库过的会话（画面登录产生的 screen-login）。
    # 为什么需要：内存会话是进程内的，worker 重启/多进程后 current 就是空，
    # 工具会悄悄变成匿名请求 —— 用户要的是"登录一次，后面自动带着"。
    # 2A/T4：画面会话按 label 拆成 screen-login-<label>；默认先试 primary，
    # 再回落到老键（未带 label 的历史会话），保证旧任务不断。
    if cur is None and not args.get("sessionId") and task_id:
        for candidate in ("screen-login-primary", "screen-login"):
            try:
                await _dispatch_session_switch({"sessionId": candidate},
                                               user_id=user_id, task_id=task_id)
                cur = store.current(user_id)
            except Exception:  # noqa: BLE001 恢复失败就按匿名走，不阻塞
                cur = None
            if cur is not None:
                break
    sid = args.get("sessionId") or (cur.session_id if cur else None)
    sess = store.get(sid, user_id) if sid else None

    headers = dict(args.get("headers") or {})
    cookies = dict(args.get("cookies") or {})
    if sess:
        cookies = {**sess.cookies, **cookies}
        headers = {**sess.headers, **headers}

    body = args.get("body")
    if args.get("bodyBase64"):
        import base64 as _b64

        try:
            body = _b64.b64decode(str(args["bodyBase64"]))
        except Exception as e:  # noqa: BLE001
            return {"error": f"bodyBase64 解码失败: {type(e).__name__}: {e}"}
        # 由 httpx 重新计算长度，避免手写 Content-Length 与二进制体不一致
        headers.pop("Content-Length", headers.pop("content-length", None))

    spec = RequestSpec(
        method=(args.get("method") or "GET").upper(),
        url=args.get("url") or "",
        headers=headers,
        cookies=cookies,
        body=body,
        body_encoding=args.get("bodyEncoding") or "raw",
        http_version=args.get("httpVersion") or "1.1",
        follow_redirects=args.get("followRedirects", True),
        timeout=float(args.get("timeout") or 30.0),
        proxy=args.get("proxy"),
        verify_tls=args.get("verifyTls", True),
        session_id=sid,
        label=args.get("label"),
        tags=args.get("tags") or [],
    )
    resp = await get_engine().execute(spec, user_id=user_id, task_id=task_id)

    if sess and resp.set_cookies and user_id:
        new_cookies = _extract_set_cookies(resp.set_cookies)
        if new_cookies:
            try:
                await store.update_cookies(sid, new_cookies, user_id=user_id)
            except Exception:
                pass

    # M5: 检测验证码，命中则返回暂停信号
    # 2026-12-10 审计 NEW-03：旧实现 `return {"__pause__": pause}` 把整个响应丢掉 →
    # 新 ReasoningRuntime 不认识 __pause__ → normalize 出 "ok=true 但 data 全 null" 的假证据。
    # 改成"响应照常返回 + 附带 pause 标记"：
    #   · 旧 planner 仍然靠 result 里有 __pause__ 键触发暂停；
    #   · 新 runtime 由 runtime/pause.py 翻成 captcha_required（证据仍然带 url/status/body）。
    r = resp.to_dict()
    if args.get("label"):
        r["label"] = args["label"]
    try:
        from app.collector.captcha import detect_captcha
        pause = detect_captcha(resp)
        if pause:
            r["__pause__"] = pause
    except Exception:
        pass
    return r


async def _dispatch_session_create(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    """建会话：内存缓存（http_request 立刻可用）+ auth_session 加密落库（P7-1）。

    P7 起认证态的**持久化真相源**是 backend 的 auth_session（AES-256-GCM 密文、
    带 task_id/expires_at）。这里把刚登录拿到的 cookies/headers 写进去，返回
    ``auth_session_id``，后续 pivot_open 用它开通道。

    没拿到 task 上下文时仍返回内存会话，但显式标注 ``auth_session_error``——
    "存不下来"必须让模型看得见，而不是静默降级成"只有本次进程可用"。
    """
    from app.collector.session import get_store, SessionSpec

    spec = SessionSpec(
        session_id=args.get("sessionId") or "",
        label=args.get("label") or "",
        role_tag=args.get("roleTag") or "anonymous",
        username=args.get("username"),
        password=args.get("password"),
        login_url=args.get("loginUrl"),
        login_payload=args.get("loginPayload"),
        headers=args.get("headers") or {},
        auto_login=bool(args.get("autoLogin")),
    )
    result = await get_store().create(spec, user_id=user_id)
    if not isinstance(result, dict) or result.get("error"):
        return result if isinstance(result, dict) else {"error": "session_create_failed"}

    tid = str(args.get("task_id") or task_id or "").strip()
    if not tid:
        result["auth_session_error"] = "task_context_missing"
        return result
    try:
        ttl = args.get("ttlSeconds", args.get("ttl_seconds"))
        # auth_session 主键由 (task_id, sessionId) 派生：跨进程/重启可复算，
        # session_switch 才能用同一个 sessionId 回来验归属，模型也不用记两个 id。
        session_key = spec.session_id or spec.label
        payload = {
            "id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"aias://task/{tid}/session/{session_key}")),
            "label": spec.label or spec.session_id,
            "roleTag": spec.role_tag,
            "cookies": {**dict(args.get("cookies") or {}), **dict(spec.cookies or {})},
            "headers": {**dict(args.get("headers") or {}), **dict(spec.headers or {})},
        }
        if ttl is not None:
            payload["ttlSeconds"] = ttl
        headers = dict(_INTERNAL_HEADERS)
        if user_id:
            headers["X-User-Id"] = str(user_id)
        async with httpx.AsyncClient(timeout=30.0, trust_env=False) as client:
            resp = await client.post(
                f"{BACKEND_URL}/api/internal/v1/tasks/{tid}/sessions",
                headers=headers,
                json=payload,
            )
        body = resp.json() if resp.content else {}
        data = (body or {}).get("data") or {}
        if resp.status_code != 200 or not data.get("id"):
            result["auth_session_error"] = f"HTTP {resp.status_code}: {(body or {}).get('message', '')}"
        else:
            result["auth_session_id"] = data.get("id")
            result["auth_session_expires_at"] = data.get("expires_at")
    except Exception as exc:  # noqa: BLE001 落库失败不改变内存会话可用
        logger.warning("auth_session 落库失败 task=%s: %s", tid, exc)
        result["auth_session_error"] = f"{type(exc).__name__}: {exc}"
    return result


async def _dispatch_credential_use(args: dict, user_id: int, task_id: str = "") -> dict:
    """凭据经纪：按 principal(label)/kind 从保险箱取明文，只在工具层用于登录。

    明文不返回给模型、不写日志、不进沙箱；登录成功后会话存进 session store。
    """
    from app.clients import backend as backend_client

    principal = str(args.get("principal") or "").strip()
    if not principal:
        return {"status": 400, "body": json.dumps({"ok": False, "error": "principal required"})}
    kind = str(args.get("kind") or "basic").strip()
    fields = await backend_client.resolve_credential_by_label(user_id, principal, kind)
    if not fields or fields.get("error"):
        return {"status": 404, "body": json.dumps({"ok": False, "error": "credential_not_found"})}
    login_payload = args.get("loginPayload") or {"username": "{{username}}", "password": "{{password}}"}
    if isinstance(login_payload, dict):
        login_payload = {
            k: _substitute_secret(v, fields) if isinstance(v, str) else v
            for k, v in login_payload.items()
        }
    session_id = str(args.get("sessionId") or f"cred-{uuid.uuid4().hex[:8]}")
    result = await _dispatch_session_create({
        "sessionId": session_id,
        "label": principal,
        "roleTag": args.get("roleTag") or "user",
        "username": fields.get("username") or fields.get("user") or "",
        "password": fields.get("password") or fields.get("secret") or "",
        "loginUrl": args.get("loginUrl"),
        "loginPayload": login_payload,
        "autoLogin": True,
    }, user_id, task_id)
    if result.get("error"):
        return {"status": 401, "body": json.dumps({"ok": False, "error": result["error"]})}
    return {
        "status": 200,
        "sessionId": session_id,
        "body": json.dumps({
            "ok": True,
            "roleTag": result.get("roleTag"),
            "cookiesCount": result.get("cookiesCount"),
        }, ensure_ascii=False),
    }


def _substitute_secret(value: str, fields: dict) -> str:
    for key in ("username", "password", "token", "user", "secret"):
        if key in fields:
            value = value.replace("{{" + key + "}}", str(fields[key]))
    return value


async def _dispatch_session_switch(args: dict, user_id: int = 0, task_id: str = "") -> dict:
    """切换当前会话：先验归属（auth_session），再切内存指针。

    P7 起"这条会话属于哪个任务"由 backend 判定：跨 task / 已过期 → 内部端点 404，
    这里直接拒绝切换（返回 ``session_not_available``），不去猜、不降级。
    """
    from app.collector.session import get_store

    session_id = args.get("sessionId") or ""
    tid = str(args.get("task_id") or task_id or "").strip()
    if tid and session_id:
        try:
            headers = dict(_INTERNAL_HEADERS)
            if user_id:
                headers["X-User-Id"] = str(user_id)
            # 与 _dispatch_session_create 同一套派生规则：sessionId -> auth_session 主键
            derived = str(uuid.uuid5(uuid.NAMESPACE_URL,
                                     f"aias://task/{tid}/session/{session_id}"))
            async with httpx.AsyncClient(timeout=15.0, trust_env=False) as client:
                resp = await client.get(
                    f"{BACKEND_URL}/api/internal/v1/tasks/{tid}/sessions/{derived}",
                    headers=headers,
                )
            if resp.status_code == 404:
                return {"error": "session_not_available",
                        "reason": "会话不存在、不属于当前任务或已过期（auth_session 404）",
                        "sessionId": session_id}
            if resp.status_code != 200:
                return {"error": "session_not_available",
                        "reason": f"auth_session 内部端点 HTTP {resp.status_code}",
                        "sessionId": session_id}
        except Exception as exc:  # noqa: BLE001 后端不可达时 fail-closed
            return {"error": "session_not_available",
                    "reason": f"{type(exc).__name__}: {exc}", "sessionId": session_id}
    store = get_store()
    # 内存里没有就先把 auth_session 解密装回来（worker 重启 / 多进程场景必需）
    if session_id and store.get(session_id, user_id=user_id) is None and tid:
        try:
            from app.collector.session import SessionSpec

            headers = dict(_INTERNAL_HEADERS)
            if user_id:
                headers["X-User-Id"] = str(user_id)
            derived = str(uuid.uuid5(uuid.NAMESPACE_URL,
                                     f"aias://task/{tid}/session/{session_id}"))
            async with httpx.AsyncClient(timeout=15.0, trust_env=False) as client:
                resp = await client.get(
                    f"{BACKEND_URL}/api/internal/v1/tasks/{tid}/sessions/{derived}",
                    headers=headers,
                )
            if resp.status_code == 200:
                raw = (resp.json() or {}).get("data") or {}
                cookies = raw.get("cookies") or {}
                if isinstance(cookies, dict) and cookies:
                    store.adopt(SessionSpec(
                        session_id=session_id,
                        label=str(raw.get("label") or session_id),
                        role_tag=str(raw.get("roleTag") or raw.get("role_tag") or "user"),
                        cookies={str(k): str(v) for k, v in cookies.items()},
                        headers=dict(raw.get("headers") or {}),
                    ), user_id)
                    logger.info("auth_session 恢复进内存: %s (cookies=%d)",
                                session_id, len(cookies))
        except Exception as exc:  # noqa: BLE001 恢复失败不阻塞，后面 switch 会报清楚
            logger.warning("auth_session 恢复到内存失败 %s: %s", session_id, exc)

    return await store.switch(session_id, user_id=user_id)


async def _dispatch_evidence_get(args: dict, user_id: int, task_id: str = "") -> dict:
    from app.clients import backend as backend_client
    if task_id and any(
        args.get(key) not in (None, "") for key in
        ("evidence_id", "evidenceId", "id", "event_seq", "eventSeq", "seq",
         "query", "q", "include_evidence", "include_events")
    ):
        return await evidence_lookup(args, user_id=user_id, task_id=task_id)
    eid = args.get("exchangeId")
    if not eid:
        return {
            "error": "evidence_get requires evidence_id/event_seq/query in a task, "
                     "or a legacy exchangeId"
        }
    return await backend_client.get_http_exchange(eid, user_id=user_id)


async def _dispatch_captcha_submit(args: dict, task_id: str = "") -> dict:
    """Resume a paused LLM-Core task with human captcha input."""
    from app.agent.task_registry import get_registry

    code = str(args.get("captchaCode") or "").strip()
    if not code:
        return {"error": "captchaCode required"}
    registry = get_registry()
    task = registry.get(task_id)
    if task is None:
        return {"error": "task not found"}
    if task.paused_at is None:
        return {"error": "task is not paused"}
    registry.mark_resumed(task_id, {
        "resumeType": "captcha",
        "payload": {"captchaCode": code, "input": code},
    })
    return {"ok": True, "resumed": True, "task_id": task_id}


def _legacy_task_id(task_id: str) -> int:
    hexstr = str(task_id or "").replace("-", "")
    if len(hexstr) >= 15 and all(c in "0123456789abcdefABCDEF" for c in hexstr):
        return int(hexstr[:15], 16)
    try:
        return int(task_id)
    except (TypeError, ValueError):
        return 0


def _backend_result(resp) -> tuple[bool, object, str, object]:
    """内部接口统一返回 {code,message,data}：HTTP 200 也可能带业务错误码（如 40002）。"""
    if resp.status_code >= 400:
        return False, resp.status_code, resp.text[:200], None
    try:
        body = resp.json() or {}
    except ValueError:
        return True, 200, "", None
    code = body.get("code")
    if code is not None:
        try:
            numeric = int(code)
        except (TypeError, ValueError):
            numeric = 200
        if numeric != 200:
            return False, numeric, str(body.get("message") or "")[:200], None
    return True, code if code is not None else 200, "", body.get("data")


async def _persist_backend_verification(task_id: str, record: dict) -> tuple[bool, str]:
    """把验证记录写入 backend 事实表；失败时由调用方 fail-closed。"""
    import httpx

    try:
        async with httpx.AsyncClient(trust_env=False, timeout=30.0) as client:
            resp = await client.post(
                f"{BACKEND_URL}/api/internal/v1/tasks/{task_id}/tree/verification",
                headers={"X-Internal-Token": INTERNAL_API_TOKEN},
                json={"record": record},
            )
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"
    ok, code, message, _data = _backend_result(resp)
    if not ok:
        return False, f"code={code}: {message}"
    return True, ""


async def _dispatch_finding_create_ai(args: dict, user_id: int, task_id: str) -> dict:
    """Persist the AI's finding verdict verbatim.

    Independent verification is an optional side record only. critic/verifier/
    proof/PoC/matrix conditions never change the AI-written status.
    """
    import httpx

    if not task_id:
        return {"error": "finding_create requires task context (task_id missing)"}
    evidence_ids = [
        str(item) for item in (args.get("evidenceIds") or args.get("evidence_ids") or [])
        if item
    ]
    title = args.get("title") or "(untitled)"
    severity = str(args.get("severity") or "medium").lower()
    # Omitted status defaults to candidate; an explicit AI status (including
    # confirmed for high/critical) is persisted verbatim.
    status = str(args.get("status") or "candidate").lower()
    if status not in ("candidate", "confirmed", "rejected"):
        status = "candidate"
    ai_verdict = str(args.get("ai_verdict") or args.get("aiVerdict") or status).lower()
    verification_summary = None
    proof_id = str(
        args.get("verification_proof_id") or args.get("verificationProofId")
        or args.get("proof_id") or ""
    ).strip()
    run_verifier = str(
        args.get("run_verifier") or args.get("runVerifier") or ""
    ).strip().lower() in ("1", "true", "yes", "on")
    if run_verifier and proof_id:
        try:
            outcome = await verify_finding_claim(
                task_id=task_id, user_id=user_id, title=title,
                claim=str(args.get("claim") or title), proof_id=proof_id,
                requested_status=status,
            )
            verification_summary = dict(outcome.verification or {})
            if outcome.record is not None:
                stored_ok, stored_error = await _persist_backend_verification(
                    task_id, outcome.record)
                verification_summary["audit_persisted"] = stored_ok
                if not stored_ok:
                    verification_summary["audit_persist_error"] = stored_error
        except Exception as exc:  # noqa: BLE001 - an optional opinion cannot veto AI
            verification_summary = {
                "verdict": "unavailable",
                "reason": f"{type(exc).__name__}: {exc}",
                "sidecar_only": True,
            }
    verification_ref = str((verification_summary or {}).get("evidence_ref") or "")
    verification_verdict = str((verification_summary or {}).get("verdict") or "")
    independent_ok = bool(
        status == "confirmed"
        and isinstance(verification_summary, dict)
        and verification_summary.get("verdict") == "confirmed"
        and (verification_summary.get("audit_persisted") is True)
    )
    verification_level = (
        ("independent_verified" if independent_ok else "ai_confirmed")
        if status == "confirmed"
        else ("ai_rejected" if status == "rejected" else "candidate")
    )
    payload: dict[str, Any] = {
        "title": title,
        "severity": severity,
        "status": status,
        "evidence_ids": evidence_ids,
        "ai_verdict": ai_verdict,
        "verification_ref": verification_ref,
        "verification_level": verification_level,
        "verification_verdict": verification_verdict,
    }
    hypothesis_id = args.get("hypothesisId") or args.get("hypothesis_id")
    if hypothesis_id:
        payload["hypothesis_id"] = str(hypothesis_id)
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=30.0) as client:
            response = await client.post(
                f"{BACKEND_URL}/api/internal/v1/tasks/{task_id}/tree/finding",
                headers={"X-Internal-Token": INTERNAL_API_TOKEN, "X-User-Id": str(user_id)},
                json=payload,
            )
    except Exception as exc:  # noqa: BLE001 - execution errors are tool results
        logger.exception("finding_create request failed task=%s", task_id)
        return {"ok": False, "error": f"finding_create request failed: {type(exc).__name__}: {exc}"}
    ok, code, message, data = _backend_result(response)
    if not ok:
        result: dict[str, Any] = {"ok": False, "error": f"finding_create code={code}: {message}"}
        if verification_summary is not None:
            result["optional_verifier"] = verification_summary
        result["verification_level"] = verification_level
        return result
    data = data if isinstance(data, dict) else {}
    result = {
        "ok": True,
        "finding": data,
        "finding_id": data.get("id"),
        "status": data.get("status"),
        "ai_verdict": ai_verdict,
        "evidence_ids": data.get("evidence_ids") or evidence_ids,
        "verification_level": str(data.get("verification_level") or verification_level),
        "verification_verdict": str(
            data.get("verification_verdict") or verification_verdict or ""
        ),
    }
    if verification_summary is not None:
        result["optional_verifier"] = verification_summary
    result["evidence_ref"] = str(
        data.get("verification_evidence_ref") or data.get("evidence_ref")
        or verification_ref or ""
    )
    return result


async def _dispatch_finding_create(args: dict, user_id: int, task_id: str) -> dict:
    return await _dispatch_finding_create_ai(args, user_id, task_id)


async def _dispatch_finding_create_legacy_block(args: dict, user_id: int, task_id: str) -> dict:
    """P1-2：Finding 只写 task_finding（经 backend task-tree 内部接口）。

    旧实现把 UUID 任务号截断成 int 再写旧表 finding，导致新 UI（读 task_finding）
    看不到 AI 产出的 finding、还可能挂到别的任务上。现在：
     - 任务号原样透传（UUID 不截断）；
     - 证据必须属于当前任务（backend 侧门禁）；
     - confirmed 必须有 evidence，否则 backend 直接 40002，绝不静默降级。

    独立验证闸门（本阶段）：工具真实执行后在服务端登记 EvidenceProof；finding_create
    只按 ``verification_proof_id`` 或已绑定的 evidence_id 取证明。调用方自报的
    ``evidence_group`` / ``verify`` / verdict / confidence 一律不采信。高风险
    confirmed 没有服务端证明时 Python 直接降级 candidate；低/中风险保留 critic_only
    语义，最终由 backend 再校验 verification_ref。
    """
    import httpx

    if not task_id:
        return {"error": "finding_create 需要任务上下文（task_id 缺失）"}
    evidence_ids = [str(x) for x in (args.get("evidenceIds") or args.get("evidence_ids") or []) if x]
    title = args.get("title") or "(untitled)"
    severity = str(args.get("severity") or "medium").lower()
    status = str(args.get("status") or ("confirmed" if evidence_ids else "candidate")).lower()
    verification_outcome = None
    verification_summary = None
    verification_level = "candidate"
    claim_text = str(args.get("claim") or title)
    proof_id = str(
        args.get("verification_proof_id") or args.get("verificationProofId")
        or args.get("proof_id") or ""
    ).strip()
    if not proof_id and evidence_ids:
        from app.runtime.evidence_proofs import lookup_proof_for_evidence  # noqa: PLC0415

        proof = lookup_proof_for_evidence(task_id, evidence_ids)
        proof_id = proof.proof_id if proof is not None else ""
    forged_inputs_ignored = bool(
        args.get("evidence_group") or args.get("evidenceGroup")
        or args.get("verify") or args.get("verification"))
    if status == "confirmed" and proof_id:
        verification_outcome = await verify_finding_claim(
            task_id=task_id,
            user_id=user_id,
            title=title,
            claim=claim_text,
            proof_id=proof_id,
            requested_status=status,
        )
        verification_summary = verification_outcome.verification
        status = "confirmed" if verification_outcome.confirmed else "candidate"
        verification_level = verification_outcome.verification_level
        logger.info(
            "finding_create verification task=%s finding=%s verdict=%s status=%s "
            "evidence_ref=%s confidence=%s stored=%s",
            task_id, verification_outcome.finding_id, verification_outcome.verdict, status,
            (verification_outcome.record or {}).get("evidence_ref"),
            (verification_outcome.record or {}).get("confidence"),
            verification_outcome.stored,
        )
        if not verification_outcome.confirmed:
            logger.warning(
                "finding_create downgraded to candidate task=%s finding=%s reason=%s",
                task_id, verification_outcome.finding_id, verification_outcome.reason)
    elif status == "confirmed":
        # 无服务端证明的新调用不能再产生高风险 confirmed；低/中风险允许保留，
        # 但必须诚实标记 critic_only，绝不能被报告为 independent_verified。
        verification_level = "critic_only"
        if severity in ("high", "critical"):
            status = "candidate"
            reason = ("high/critical confirmed finding requires a server-registered "
                      "independent verification proof")
            verification_summary = {
                "verdict": "blocked", "verification_level": "critic_only",
                "reason": reason, "evidence_ref": "", "budget": 0, "budget_used": 0,
                "calls": [], "negative": [reason],
            }
        elif forged_inputs_ignored:
            verification_summary = {
                "verdict": "critic_only", "verification_level": "critic_only",
                "reason": "caller-supplied evidence_group/verify ignored; no server proof",
                "budget": 0, "budget_used": 0, "calls": [], "negative": [],
            }
    elif status == "candidate":
        verification_level = "critic_only" if evidence_ids else "candidate"

    # 验证记录先写 backend（不是只写本地 SQLite）。写失败时 confirmed fail-closed。
    if verification_outcome is not None and verification_outcome.record is not None:
        stored_ok, stored_error = await _persist_backend_verification(
            task_id, verification_outcome.record)
        if not stored_ok:
            verification_summary = {
                **(verification_summary or {}),
                "verdict": "blocked",
                "verification_level": "candidate",
                "reason": f"backend verification persistence failed: {stored_error}",
                "backend_persist_error": stored_error,
            }
            verification_level = "candidate"
            status = "candidate"
            if verification_outcome.record is not None:
                verification_outcome.record["backend_persist_error"] = stored_error
    verification_ref = ""
    verification_verdict = ""
    if verification_outcome is not None:
        verification_ref = str((verification_outcome.record or {}).get("evidence_ref") or "")
        verification_verdict = str(verification_outcome.verdict or "")
    elif isinstance(verification_summary, dict):
        verification_ref = str(verification_summary.get("evidence_ref") or "")
        verification_verdict = str(verification_summary.get("verdict") or "")
    payload = {
        "title": title,
        "severity": severity,
        "status": status,
        "evidence_ids": evidence_ids,
        "verification_ref": verification_ref,
        "verification_level": verification_level
        if status == "confirmed" else ("candidate" if verification_level == "candidate"
                                       else "critic_only"),
        "verification_verdict": verification_verdict,
    }
    hypothesis_id = args.get("hypothesisId") or args.get("hypothesis_id")
    if hypothesis_id:
        payload["hypothesis_id"] = str(hypothesis_id)

    try:
        async with httpx.AsyncClient(trust_env=False, timeout=30.0) as client:
            r = await client.post(
                f"{BACKEND_URL}/api/internal/v1/tasks/{task_id}/tree/finding",
                headers={"X-Internal-Token": INTERNAL_API_TOKEN, "X-User-Id": str(user_id)},
                json=payload,
            )
    except Exception as exc:
        if verification_outcome is not None:
            record_backend_result(verification_outcome, None,
                                  error=f"{type(exc).__name__}: {exc}")
        raise
    ok, code, message, data = _backend_result(r)
    if not ok:
        if verification_outcome is not None:
            record_backend_result(verification_outcome, None, error=f"code={code}: {message}")
        result = {"error": f"finding_create code={code}: {message}"}
        if verification_summary is not None:
            result["verification"] = verification_summary
        result["verification_level"] = verification_level
        return result
    data = data or {}
    if verification_outcome is not None:
        record_backend_result(verification_outcome, data if isinstance(data, dict) else None)
    result = {
        "ok": True,
        "finding": data,
        "finding_id": data.get("id"),
        "status": data.get("status"),
        "evidence_ids": data.get("evidence_ids") or evidence_ids,
    }
    if verification_summary is not None:
        result["verification"] = verification_summary
        if verification_outcome is not None:
            result["verification_verdict"] = verification_outcome.verdict
            result["verification_status"] = verification_outcome.status
            result["finding_key"] = verification_outcome.finding_key
            result["evidence_ref"] = (verification_outcome.record or {}).get("evidence_ref")
    result["verification_level"] = str(
        data.get("verification_level")
        or (verification_outcome.verification_level if verification_outcome is not None
            else verification_level)
    )
    result["verification_verdict"] = str(
        data.get("verification_verdict")
        or (verification_summary or {}).get("verdict") or ""
    )
    result["evidence_ref"] = str(
        data.get("verification_evidence_ref") or data.get("evidence_ref")
        or result.get("evidence_ref") or ""
    )
    return result


async def _dispatch_tree_update(args: dict, user_id: int, task_id: str) -> dict:
    """P1-3：把 target / 假设状态写回 backend 任务树。

    旧实现是把入参原样 `{"ok": True}` 回显（no-op stub），模型以为树更新了、实际没有。
    现在每一步都真的调用 backend：
      - target          -> POST /tree/target
      - 新假设(无 id)    -> POST /tree/hypothesis
      - 已有假设(有 id)  -> PATCH /tree/hypothesis/{id}（open/verifying/exhausted/rejected）
    最后读回真实树做摘要；任何一步失败都会在 errors 里显式返回，不再假装成功。
    """
    import httpx

    if not task_id:
        return {"error": "tree_update 需要任务上下文（task_id 缺失）"}

    base = f"{BACKEND_URL}/api/internal/v1/tasks/{task_id}"
    headers = {"X-Internal-Token": INTERNAL_API_TOKEN}
    errors: list[str] = []
    applied = {"target": False, "created": [], "updated": []}

    target = args.get("target") if isinstance(args.get("target"), dict) else None
    hypotheses = args.get("hypotheses") if isinstance(args.get("hypotheses"), list) else []
    default_evidence = [str(x) for x in (args.get("evidence_ids") or []) if x]

    async with httpx.AsyncClient(trust_env=False, timeout=30.0) as client:
        if target:
            r = await client.post(f"{base}/tree/target", headers=headers, json=target)
            ok, code, message, _ = _backend_result(r)
            if not ok:
                errors.append(f"target code={code}: {message}")
            else:
                applied["target"] = True

        for item in hypotheses[:30]:
            if not isinstance(item, dict):
                continue
            claim = item.get("claim") or item.get("title")
            hypothesis_id = item.get("id") or item.get("hypothesis_id")
            status = str(item.get("status") or "").lower()
            item_evidence = [str(x) for x in (item.get("evidence_ids") or default_evidence) if x]
            if hypothesis_id and status:
                # 后端 P1-3 白名单（TaskTreeService.ALLOWED）尚未放开 exhausted：
                # 这一步现在会被 400 挡下并进 errors[]，不会假装成功（见 V37 迁移文件头）。
                if status not in ("open", "verifying", "exhausted", "rejected"):
                    errors.append(
                        "hypothesis %s: 不允许的 status %s（verified 请用 /tree/verify 或 finding_create）"
                        % (hypothesis_id, status))
                    continue
                r = await client.patch(
                    f"{base}/tree/hypothesis/{hypothesis_id}",
                    headers=headers,
                    json={"status": status, "evidence_ids": item_evidence},
                )
                ok, code, message, _ = _backend_result(r)
                if not ok:
                    errors.append(f"hypothesis {hypothesis_id} code={code}: {message}")
                else:
                    applied["updated"].append(str(hypothesis_id))
            elif claim:
                confidence = item.get("confidence")
                payload = {
                    "dimension": item.get("dimension") or "business",
                    "claim": str(claim),
                    "parent_id": item.get("parent_id") or "",
                    "confidence": confidence if isinstance(confidence, (int, float)) else 0.5,
                    "precondition": item.get("precondition") or "",
                    "effect": item.get("effect") or "",
                }
                r = await client.post(f"{base}/tree/hypothesis", headers=headers, json=payload)
                ok, code, message, data = _backend_result(r)
                if not ok:
                    errors.append(f"hypothesis create code={code}: {message}")
                else:
                    applied["created"].append(str((data or {}).get("id")))
            else:
                errors.append("hypothesis 需要 id+status 或 claim")

        tree: dict = {}
        try:
            r = await client.get(f"{base}/tree", headers=headers)
            ok, _code, _message, data = _backend_result(r)
            if ok:
                # S2-02：存量树里的旧状态 dead 在这里统一折成 exhausted（只读兼容）。
                from app.runtime.client import normalize_tree_statuses

                tree = normalize_tree_statuses(data or {})
        except Exception as exc:  # noqa: BLE001
            errors.append(f"read tree failed: {exc}")

    hyps = tree.get("hypotheses") or []
    result = {
        "ok": not errors,
        "persisted": True,
        "applied": applied,
        "tree": {
            "version": tree.get("version"),
            "hypotheses": len(hyps),
            "open": sum(1 for h in hyps if str(h.get("status")) == "open"),
            "exhausted": sum(1 for h in hyps if str(h.get("status")) == "exhausted"),
            "verified": sum(1 for h in hyps if str(h.get("status")) == "verified"),
        },
    }
    if errors:
        result["errors"] = errors[:10]
    return result


async def _dispatch_browser_capture(args: dict, user_id: int, task_id: str) -> dict:
    from app.collector.browser_engine import get_browser_engine
    from app.collector.session import get_store

    store = get_store()
    sid = args.get("sessionId")
    sess = store.get(sid, user_id) if sid else store.current(user_id)
    cookies = dict(sess.cookies) if sess else {}
    headers = dict(sess.headers) if sess else {}

    engine = get_browser_engine()
    result = await engine.capture(
        url=args.get("url") or "",
        user_id=user_id,
        task_id=task_id,
        session_id=sid or (sess.session_id if sess else None),
        cookies=cookies,
        headers=headers,
        wait_until=args.get("waitUntil") or "domcontentloaded",
        capture_har=args.get("captureHar", True),
        capture_js=args.get("captureJs", True),
        capture_screenshot=args.get("captureScreenshot", True),
        timeout=args.get("timeout"),
        proxy=args.get("proxy"),
        label=args.get("label"),
        evaluate=args.get("evaluate") or "",
    )
    # P2 无题解浏览器通道：与 lookup 共用同一结果层护栏
    from app.guard import check_result, record_stat
    from app.kernel.context import get_ctf

    probe = result if isinstance(result, str) else json.dumps(
        {k: v for k, v in (result or {}).items() if k != "screenshot"},
        ensure_ascii=False, default=str)
    if not check_result(probe[:200000], query=args.get("url") or "", ctf=get_ctf()):
        record_stat("R-G3.browser_result_dropped")
        return {"error": "guard_blocked", "rule": "R-G3.result_dropped",
                "reason": "浏览器结果含 flag/题解形态，已丢弃"}
    return result


async def _dispatch_mutate_compare(args: dict, user_id: int, task_id: str) -> dict:
    """
    变异 + 执行 + 差分（M7）。
    复用 HttpEngine.execute 写证据、set-cookie 回填、captcha 检测、exporter.to_curl。
    """
    from app.collector.spec import RequestSpec
    from app.collector.mutation import generate_one, compare_responses
    from app.collector.exporter import to_curl
    from app.collector.captcha import detect_captcha
    from app.collector.session import get_store, _extract_set_cookies
    from app.collector.http_engine import get_engine

    base_raw = args.get("baseline") or {}
    mutations = args.get("mutations") or []
    if not base_raw.get("url"):
        return {"error": "baseline.url 必填"}
    if not mutations:
        return {"error": "mutations 不能为空"}

    store = get_store()
    sid = args.get("sessionId")
    sess = store.get(sid, user_id) if sid else store.current(user_id)

    baseline_spec = RequestSpec.from_dict(base_raw)
    if sess:
        baseline_spec = RequestSpec.from_dict({
            **base_raw,
            "cookies": {**sess.cookies, **(base_raw.get("cookies") or {})},
            "headers": {**sess.headers, **(base_raw.get("headers") or {})},
            "session_id": sess.session_id,
        })
    if not baseline_spec.label:
        baseline_spec.label = f"baseline:{(args.get('label') or baseline_spec.url)[:60]}"

    engine = get_engine()
    base_resp = await engine.execute(baseline_spec, user_id=user_id, task_id=task_id)

    # baseline 命中验证码 → 走暂停（响应照常带回去，见 NEW-03）
    pause = detect_captcha(base_resp) if not base_resp.error else None
    if pause:
        merged = base_resp.to_dict()
        merged["__pause__"] = pause
        merged["note"] = "baseline 命中验证码，变异对照未执行"
        return merged

    results = []
    pause_hit = None
    for m in mutations:
        dim = m.get("dimension")
        val = m.get("value")
        variant = generate_one(baseline_spec, dim, val)
        if variant is None:
            results.append((dim, str(val), _err_resp(f"unknown dimension/label: {dim}/{val}")))
            continue
        variant.label = f"{dim}:{val}:{(args.get('label') or '')[:40]}"
        r = await engine.execute(variant, user_id=user_id, task_id=task_id)
        results.append((dim, str(val), r))
        if not pause_hit and not r.error:
            pause_hit = detect_captcha(r)

    table = compare_responses(base_resp, results)

    # 对 interesting 行补 curl（自动深入交给 LLM 决策）
    spec_map = {f"{d}::{lbl}": generate_one(baseline_spec, d, lbl) for d, lbl, _ in results}
    for row in table["rows"]:
        if row.get("interesting"):
            sp = spec_map.get(f"{row['dimension']}::{row['label']}")
            if sp is not None:
                row["curl"] = to_curl(sp)

    # 会话内 Set-Cookie 回填（保持与 _dispatch_http_request 一致）
    if sess and base_resp.set_cookies and user_id:
        new_c = _extract_safe(base_resp.set_cookies)
        if new_c:
            try:
                await store.update_cookies(sess.session_id, new_c, user_id=user_id)
            except Exception:
                pass

    if pause_hit:
        # 同上：把暂停标记挂在 table 上，而不是把整张对照表丢掉
        table["__pause__"] = pause_hit
        table["note"] = "变异对照已执行，但其中一次响应命中验证码"
    return table


def _extract_safe(set_cookie_lines):
    try:
        from app.collector.session import _extract_set_cookies
        return _extract_set_cookies(set_cookie_lines)
    except Exception:
        return {}


def _err_resp(msg: str):
    from app.collector.spec import ResponseSpec
    return ResponseSpec(error=msg)



# =====================================================
# M8 五维假设生成（数据充分性门控 + 假设字段注入）
# 5 个 service 完全不动；本层只做门控 + 字段包装
# =====================================================

def _insufficient(reason: str) -> dict:
    return {"insufficient_data": reason, "hypothesis_id": None, "status": "insufficient"}


def _hyp_hash(data) -> str:
    import hashlib, json as _json
    raw = _json.dumps(data, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]


def _attach_hypothesis(raw, prefix: str, tool_hint: list,
                       verification: str = "", dimension: str = "") -> dict:
    if not isinstance(raw, dict):
        return raw
    if raw.get("insufficient_data"):
        return raw
    out = dict(raw)
    out.setdefault("hypothesis_id", f"{prefix}-{_hyp_hash(raw)}")
    out.setdefault("verification_suggestion", verification or "用 http_request 复现并验证")
    out.setdefault("tool_hint", list(tool_hint))
    out.setdefault("status", "pending")
    out.setdefault("evidence_ids", [])
    if dimension:
        out.setdefault("dimension", dimension)
    return out


async def _dispatch_analyze_js(args: dict) -> dict:
    code = (args.get("code_snippet") or "").strip()
    if len(code) < 10:
        return _insufficient("code_snippet 为空或过短（<10 字符）")
    from app.services.analyzer import analyze_js
    raw = await analyze_js(
        code_snippet=args.get("code_snippet", ""),
        file_path=args.get("file_path", ""),
        line_number=args.get("line_number"),
        context=args.get("context"),
    )
    return _attach_hypothesis(
        raw, prefix="js",
        tool_hint=["http_request", "mutate_compare", "session_switch"],
        verification="用 http_request 复现调用链；用 mutate_compare 测参数边界与越权",
        dimension="js",
    )


async def _dispatch_analyze_crypto(args: dict) -> dict:
    code = (args.get("code_snippet") or "").strip()
    if len(code) < 10:
        return _insufficient("code_snippet 为空或过短（<10 字符）")
    from app.services.crypto_audit import analyze_crypto
    raw = await analyze_crypto(code, asset=args.get("file_path") or None)
    if isinstance(raw, dict) and raw.get("algorithm") == "unknown":
        return _insufficient("未检测到加密调用（algorithm=unknown）")
    return _attach_hypothesis(
        raw, prefix="crypto",
        tool_hint=["http_request", "browser_capture"],
        verification="用 browser_capture 抓 JS 上下文；用 http_request 复现加密参数",
        dimension="crypto",
    )


async def _dispatch_analyze_dev_mindset(args: dict) -> dict:
    cf = args.get("code_features") or []
    ap = args.get("api_patterns") or []
    fh = args.get("framework_hints") or []
    if not cf and not ap and not fh:
        return _insufficient("code_features/api_patterns/framework_hints 全为空")
    from app.services.dev_mindset import analyze_dev_mindset
    raw = await analyze_dev_mindset(code_features=cf, api_patterns=ap, framework_hints=fh)
    return _attach_hypothesis(
        raw, prefix="mindset",
        tool_hint=["browser_capture", "http_request", "mutate_compare"],
        verification="用 browser_capture 观察实际行为；用 mutate_compare 验证预判漏洞",
        dimension="dev_mindset",
    )


async def _dispatch_analyze_psychology(args: dict) -> dict:
    snippets = args.get("code_snippets") or []
    if not snippets:
        return _insufficient("code_snippets 为空")
    valid = [x for x in snippets if isinstance(x, str) and len(x.strip()) >= 10]
    if not valid:
        return _insufficient("code_snippets 无有效片段（<10 字符）")
    from app.services.psychology import analyze_developer_psychology
    raw = await asyncio.to_thread(
        analyze_developer_psychology, valid, args.get("repo_metadata"),
    )
    return _attach_hypothesis(
        raw, prefix="psych",
        tool_hint=["mutate_compare", "http_request"],
        verification="用 mutate_compare 验证缺陷优先级；用 http_request 复现高优先项",
        dimension="psychology",
    )


async def _dispatch_analyze_dataflow(args: dict) -> dict:
    graph = {"nodes": args.get("nodes") or [], "requests": args.get("requests") or []}
    keywords = args.get("keywords") or []
    if not graph["nodes"] and not graph["requests"] and not keywords:
        return _insufficient("nodes/requests/keywords 全为空")
    from app.services.dataflow import analyze_dataflow
    raw = await analyze_dataflow(graph=graph, keywords=keywords)
    if not isinstance(raw, dict):
        return raw
    if raw.get("insufficient_data"):
        return raw
    findings = raw.get("risk_findings") or []
    if not findings and (raw.get("analyzed_requests") or 0) == 0:
        return _insufficient("无 risk_findings 且 analyzed_requests=0")
    out = dict(raw)
    for f in findings:
        if not isinstance(f, dict):
            continue
        f.setdefault("hypothesis_id", f"dataflow-{_hyp_hash(f)}")
        f.setdefault("verification_suggestion",
                     "用 http_request 验证参数越权；用 session_switch 对比匿名/登录态")
        f.setdefault("tool_hint", ["http_request", "session_switch", "mutate_compare"])
        f.setdefault("status", "pending")
        f.setdefault("evidence_ids", [])
    out.setdefault("hypothesis_id",
                   f"dataflow-{_hyp_hash({'n': len(findings), 'k': len(keywords)})}")
    out.setdefault("verification_suggestion", "逐条验证 risk_findings")
    out.setdefault("tool_hint", ["http_request", "session_switch"])
    out.setdefault("status", "pending")
    out.setdefault("evidence_ids", [])
    out.setdefault("dimension", "dataflow")
    return out

# =====================================================
# CP-2.2: 外部武器库（engine-tools sidecar, 8081）
# =====================================================

ENGINE_TOOLS_URL = os.getenv("ENGINE_TOOLS_URL", "http://engine-tools:8081").rstrip("/")
TOOL_LOCK_WAIT_S = 900.0


async def _acquire_tool_lock_ctx(resource, wait_s=TOOL_LOCK_WAIT_S):
    try:
        from app.kernel.redis_factory import make_lease_backend
        from app.kernel.tool_lock import ToolLock
        return ToolLock(make_lease_backend(), resource).hold(wait_s)
    except Exception:
        traceback.print_exc()
        return None


MAX_TOOL_FINDINGS = 50
MAX_TOOL_STRING = 4000


def _cap_tool_output(obj, depth=0):
    """限制工具响应体积，避免大 JSON 撑爆上下文/内存。"""
    if isinstance(obj, str):
        return obj if len(obj) <= MAX_TOOL_STRING else obj[:MAX_TOOL_STRING] + "...[truncated]"
    if isinstance(obj, list):
        return [_cap_tool_output(x, depth + 1) for x in obj[:MAX_TOOL_FINDINGS]]
    if isinstance(obj, dict):
        items = list(obj.items())[:100]
        return {k: _cap_tool_output(v, depth + 1) for k, v in items}
    return obj


def _is_transient(exc: BaseException) -> bool:
    return isinstance(exc, (httpx.ConnectError, httpx.ReadTimeout,
                            httpx.RemoteProtocolError, httpx.ConnectTimeout))


async def _call_engine_tool(path, body, timeout_s, *, retries=1, backoff=1.0):
    """调用 engine-tools；瞬时错误重试，5xx 重试一次，4xx 不重试。"""
    url = ENGINE_TOOLS_URL + path
    headers = {"X-Internal-Token": INTERNAL_API_TOKEN} if INTERNAL_API_TOKEN else {}
    last_error = None
    for attempt in range(max(0, retries) + 1):
        try:
            async with httpx.AsyncClient(timeout=timeout_s + 20, trust_env=False) as c:
                r = await c.post(url, json=body, headers=headers)
                r.raise_for_status()
                return _cap_tool_output(r.json())
        except httpx.HTTPStatusError as e:
            status = e.response.status_code
            try:
                detail = e.response.json()
            except Exception:
                detail = e.response.text[:500]
            last_error = {"error": "engine-tools %s: %s" % (status, detail)}
            if status < 500 or attempt >= retries:
                return last_error
        except Exception as e:  # noqa: BLE001
            last_error = {"error": "%s: %s" % (type(e).__name__, e)}
            if not _is_transient(e) or attempt >= retries:
                return last_error
        if attempt < retries:
            await asyncio.sleep(backoff * (2 ** attempt))
    return last_error or {"error": "unknown"}


_SEVERITY_ALIASES = {
    "critical": "critical", "high": "high", "medium": "medium",
    "low": "low", "info": "info", "informational": "info", "unknown": "info",
}

_VULN_HINTS = (
    ("sql", "sqli"), ("xss", "xss"), ("ssti", "ssti"), ("template", "ssti"),
    ("ssrf", "ssrf"), ("idor", "idor"), ("traversal", "path_traversal"),
    ("lfi", "lfi"), ("upload", "file_upload"), ("deserial", "deserialization"),
    ("rce", "command_injection"), ("command", "command_injection"),
    ("jwt", "jwt"), ("oauth", "oauth"), ("graphql", "graphql"),
    ("redis", "redis_unauth"), ("smb", "smb"), ("ldap", "ldap_anon"),
    ("snmp", "snmp_public"), ("weak", "weak_password"), ("default", "weak_password"),
)


def _hint_vuln(text: str) -> str:
    low = (text or "").lower()
    for key, hint in _VULN_HINTS:
        if key in low:
            return hint
    return "unknown"


def normalize_findings(findings, source: str) -> list[dict]:
    """把 nuclei/sqlmap/nikto 的异构输出归一化为统一 finding 摘要（去重）。"""
    out: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for f in findings or []:
        if not isinstance(f, dict):
            continue
        info = f.get("info") if isinstance(f.get("info"), dict) else {}
        url = (f.get("matched-at") or f.get("matched") or f.get("url")
               or f.get("host") or f.get("source") or "")
        title = (info.get("name") or f.get("name") or f.get("msg")
                 or f.get("template-id") or f.get("id") or f.get("raw") or "")
        sev_raw = str(info.get("severity") or f.get("severity") or "unknown").lower()
        severity = _SEVERITY_ALIASES.get(sev_raw, "info")
        key = (str(url), str(title))
        if key in seen:
            continue
        seen.add(key)
        out.append({
            "source": source,
            "url": str(url)[:500],
            "title": str(title)[:200],
            "severity": severity,
            "vuln_type_hint": _hint_vuln(f"{title} {url}"),
            "evidence": str(f.get("raw") or f.get("excerpt") or f.get("matcher-name") or "")[:500],
        })
    return out[:MAX_TOOL_FINDINGS]


async def _dispatch_nuclei_scan(args, user_id, task_id):
    url = (args.get("url") or "").strip()
    if not url:
        return {"error": "url required"}
    body = {"url": url,
            "severity": args.get("severity") or ["critical", "high", "medium"],
            "templates": args.get("templates") or [],
            "timeout": min(int(args.get("timeout") or 300), 600)}
    lock_ctx = await _acquire_tool_lock_ctx("nuclei")
    try:
        if lock_ctx is not None:
            async with lock_ctx:
                data = await _call_engine_tool("/internal/tool/nuclei", body, body["timeout"])
        else:
            data = await _call_engine_tool("/internal/tool/nuclei", body, body["timeout"])
    except Exception as e:
        return {"error": "nuclei_scan failed: %s: %s" % (type(e).__name__, e)}
    if isinstance(data, dict) and data.get("error"):
        return data
    findings = (data or {}).get("findings") or []
    normalized = normalize_findings(findings, "nuclei")
    return _attach_hypothesis(
        {"count": len(findings), "findings": findings[:50],
         "findings_normalized": normalized,
         "high_or_critical": sum(1 for n in normalized if n["severity"] in ("high", "critical")),
         "next_action": "verify_with_branches" if normalized else "none",
         "elapsed_ms": (data or {}).get("elapsed_ms"),
         "exit_code": (data or {}).get("exit_code"),
         "stderr_tail": ((data or {}).get("stderr") or "")[-1000:]},
        prefix="nuclei",
        tool_hint=["http_request", "mutate_compare"],
        verification="http_request 复现 matched-at URL; mutate_compare 测参数变异",
        dimension="nuclei",
    )


async def _dispatch_sqlmap_scan(args, user_id, task_id):
    url = (args.get("url") or "").strip()
    if not url:
        return {"error": "url required"}
    body = {"url": url,
            "method": args.get("method") or "GET",
            "data": args.get("data") or "",
            "cookie": args.get("cookie") or "",
            "headers": args.get("headers") or {},
            "params": args.get("params") or [],
            "timeout": min(int(args.get("timeout") or 300), 600)}
    lock_ctx = await _acquire_tool_lock_ctx("sqlmap")
    try:
        if lock_ctx is not None:
            async with lock_ctx:
                data = await _call_engine_tool("/internal/tool/sqlmap", body, body["timeout"])
        else:
            data = await _call_engine_tool("/internal/tool/sqlmap", body, body["timeout"])
    except Exception as e:
        return {"error": "sqlmap_scan failed: %s: %s" % (type(e).__name__, e)}
    if isinstance(data, dict) and data.get("error"):
        return data
    findings = (data or {}).get("findings") or []
    normalized = normalize_findings(findings, "sqlmap")
    return _attach_hypothesis(
        {"count": len(findings), "injectable": len(findings) > 0,
         "findings": findings[:20],
         "findings_normalized": normalized,
         "next_action": "verify_with_branches" if findings else "none",
         "elapsed_ms": (data or {}).get("elapsed_ms"),
         "exit_code": (data or {}).get("exit_code"),
         "stderr_tail": ((data or {}).get("stderr") or "")[-1000:]},
        prefix="sqlmap",
        tool_hint=["http_request"],
        verification="http_request 手动注入验证; 确认 payload 后更新 finding",
        dimension="sqlmap",
    )


async def _dispatch_nikto_scan(args, user_id, task_id):
    url = (args.get("url") or "").strip()
    if not url:
        return {"error": "url required"}
    body = {"url": url, "timeout": min(int(args.get("timeout") or 120), 600)}
    lock_ctx = await _acquire_tool_lock_ctx("nikto")
    try:
        if lock_ctx is not None:
            async with lock_ctx:
                data = await _call_engine_tool("/internal/tool/nikto", body, body["timeout"])
        else:
            data = await _call_engine_tool("/internal/tool/nikto", body, body["timeout"])
    except Exception as e:
        return {"error": "nikto_scan failed: %s: %s" % (type(e).__name__, e)}
    if isinstance(data, dict) and data.get("error"):
        return data
    findings = (data or {}).get("findings") or []
    normalized = normalize_findings(findings, "nikto")
    return _attach_hypothesis(
        {"count": len(findings), "findings": findings[:30],
         "findings_normalized": normalized,
         "next_action": "verify_with_branches" if normalized else "none",
         "elapsed_ms": (data or {}).get("elapsed_ms"),
         "exit_code": (data or {}).get("exit_code"),
         "stderr_tail": ((data or {}).get("stderr") or "")[-1000:]},
        prefix="nikto",
        tool_hint=["http_request"],
        verification="http_request 复现 nikto 命中的路径/方法，确认可访问性",
        dimension="nikto",
    )


async def _dispatch_protocol_probe(args, user_id, task_id):
    """CP-3：纯 Python 协议探测（memcached/snmp/rdp/mssql/ldap/smb）。"""
    host = (args.get("host") or "").strip()
    if not host:
        return {"error": "host required"}
    timeout = min(int(args.get("timeout") or 8), 30)
    body = {
        "host": host,
        "protocols": args.get("protocols") or None,
        "ports": args.get("ports") or {},
        "timeout": timeout,
    }
    auth = args.get("auth")
    if isinstance(auth, dict) and auth.get("username"):
        body["auth"] = {
            "username": str(auth.get("username") or ""),
            "password": str(auth.get("password") or ""),
            "domain": str(auth.get("domain") or ""),
        }
    data = await _call_engine_tool("/internal/tool/probe", body, timeout)
    if isinstance(data, dict) and data.get("error"):
        return data
    results = (data or {}).get("results") or []
    findings = (data or {}).get("findings") or []
    return _attach_hypothesis(
        {
            "count": len(findings),
            "findings": findings[:20],
            "results": results[:20],
            "capability_note": (data or {}).get("capability_note"),
        },
        prefix="proto",
        tool_hint=["http_request", "nuclei_scan"],
        verification="对命中的协议端口做人工复核；利用类动作不在自动探测范围",
        dimension="protocol",
    )

# =====================================================
# CP-2.3: JS 逆向 + 业务状态机
# =====================================================

async def _dispatch_js_extract_apis(args):
    """deprecated alias（1B / NEW-07）：转发到 js_api_extract(mode=apis)。

    保留这个入口只为兼容旧的 planner/prompt 与历史剧本；新代码请直接用
    js_api_extract(url|js_text, mode=urls|apis|both)。
    """
    from app.agent.authz_tools import js_api_extract
    js_text = args.get("js_text") or ""
    if len(js_text) < 20:
        return {"error": "invalid_args",
                "hint": '必填 js_text（≥20 字符）；示例 {"js_text": "(function(){fetch(\'/api/v1/orders/1\')})()"}',
                "insufficient_data": "empty_js"}
    raw = await js_api_extract({"js_text": js_text, "mode": "apis"})
    if not raw.get("ok"):
        return raw
    # 旧契约要 apis[]/entities[]，这里把新实现的 endpoints 映射回去，行为不变
    raw["apis"] = [{"path": path} for path in raw.get("endpoints") or []]
    raw["deprecated"] = "js_extract_apis"
    raw["use_instead"] = "js_api_extract"
    entities = raw.get("entities") or []
    if not entities:
        from app.services.js_extractor import analyze as js_analyze

        entities = (js_analyze(js_text, args.get("source") or "") or {}).get("entities") or []
    raw["entities"] = entities
    raw.setdefault("api_count", len(raw["apis"]))
    if raw["api_count"] == 0:
        return {"error": "未从 JS 提取到 API 路径", "insufficient_data": "no_api_found",
                "js_length": len(js_text), "deprecated": "js_extract_apis"}
    return _attach_hypothesis(
        raw, prefix="jsapi",
        tool_hint=["infer_state_machine", "http_request", "mutate_compare"],
        verification="用 infer_state_machine 推状态机；用 http_request 复现每个 API；用 mutate_compare 测参数边界",
        dimension="js_api",
    )


async def _dispatch_infer_state_machine(args):
    from app.services.state_machine import infer_state_machine
    entities = args.get("entities") or []
    if not entities:
        return {"error": "entities 为空", "insufficient_data": "empty_entities"}
    raw = await infer_state_machine(entities)
    out = dict(raw) if isinstance(raw, dict) else {"entities": raw}
    risks = []
    for e in out.get("entities", []):
        for r in (e.get("risk_hypotheses") or []):
            risks.append({"entity": e.get("name"), **r})
    out["total_risks"] = len(risks)
    out["all_risks"] = risks
    return _attach_hypothesis(
        out, prefix="sm",
        tool_hint=["http_request", "mutate_compare", "session_switch"],
        verification="对每条 risk_hypothesis 用 http_request 复现；状态绕过用 session_switch 多身份对比",
        dimension="state_machine",
    )
def _decode_raw_http_payload(value: str) -> bytes:
    """Decode the documented backslash escape convention into raw bytes."""
    if not isinstance(value, str):
        raise ValueError("payload must be a string")

    value = value.replace("\\r\\n", "\r\n")
    value = value.replace("\\n", "\n")
    value = value.replace("\\r", "\r")
    value = value.replace("\\t", "\t")

    out = bytearray()
    i = 0
    while i < len(value):
        if value[i] == "\\" and i + 3 < len(value) and value[i + 1] == "x":
            try:
                out.append(int(value[i + 2:i + 4], 16))
                i += 4
                continue
            except ValueError:
                pass
        out.extend(value[i].encode("latin-1", errors="replace"))
        i += 1
    return bytes(out)


async def _dispatch_raw_http(args):
    import asyncio
    import hashlib
    import ssl
    import time

    host = str(args.get("host") or "").strip()
    if not host:
        return {"error": "host required"}

    from app.security.egress import EgressBlocked, check_egress, resolve_target_host
    host = resolve_target_host(host)

    try:
        port = int(args.get("port") or 0)
        timeout = float(args.get("timeout") or 5)
        max_bytes = int(args.get("max_bytes") or 65536)
    except (TypeError, ValueError):
        return {"error": "port, timeout and max_bytes must be numeric"}

    if not 1 <= port <= 65535:
        return {"error": "port must be between 1 and 65535"}
    if not 0.1 <= timeout <= 30:
        return {"error": "timeout must be between 0.1 and 30 seconds"}
    if not 1 <= max_bytes <= 1048576:
        return {"error": "max_bytes must be between 1 and 1048576"}

    payload_str = args.get("payload")
    if not isinstance(payload_str, str) or not payload_str:
        return {"error": "payload required"}

    from app.security.egress import EgressBlocked, check_egress
    try:
        check_egress(host, port)
    except EgressBlocked as exc:
        return {"error": str(exc)}

    try:
        payload = _decode_raw_http_payload(payload_str)
    except (ValueError, UnicodeError) as exc:
        return {"error": "invalid payload: " + str(exc)}

    if len(payload) > 1048576:
        return {"error": "payload exceeds 1048576 bytes"}

    use_tls = bool(args.get("tls"))
    ssl_ctx = ssl.create_default_context() if use_tls else None
    started = time.monotonic()
    writer = None
    chunks = []
    total = 0

    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port, ssl=ssl_ctx),
            timeout=timeout
        )
        writer.write(payload)
        await asyncio.wait_for(writer.drain(), timeout=timeout)

        while total < max_bytes:
            try:
                chunk = await asyncio.wait_for(
                    reader.read(min(65536, max_bytes - total)),
                    timeout=timeout
                )
            except asyncio.TimeoutError:
                break
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)

    except Exception as exc:
        return {
            "error": "raw_http failed: " + type(exc).__name__ + ": " + str(exc)
        }
    finally:
        if writer is not None:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

    raw = b"".join(chunks)[:max_bytes]
    return {
        "host": host,
        "port": port,
        "tls": use_tls,
        "sent_bytes": len(payload),
        "received_bytes": len(raw),
        "elapsed_ms": int((time.monotonic() - started) * 1000),
        "response_hash": "sha256:" + hashlib.sha256(raw).hexdigest() if raw else None,
        "response_text": raw.decode("utf-8", errors="replace")
    }


# ---------------------------------------------------------------- 工具注册（ADR-004）
# kernel 不 import executor；由 executor 在模块加载时把自己注册进去。
# 元数据说明：primitives 是它可能产出的谓词（ADR-002），side_effects 供 ROE 的只读策略使用。
_TOOL_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec("crawl_website", _dispatch_crawl_website,
             primitives=("can_reach",), domains=("web",),
             description="同步爬取站点，产出页面/链接"),
    ToolSpec("fetch_js_content", _dispatch_fetch_js_content,
             primitives=("can_control_input",), domains=("web",),
             description="抓取 JS 内容供分析"),
    ToolSpec("analyze_js", _dispatch_analyze_js,
             primitives=("can_control_input", "can_ssrf"), domains=("web",),
             description="JS 静态分析：接口/污点/加密"),
    ToolSpec("analyze_crypto", _dispatch_analyze_crypto,
             primitives=("has_secret",), domains=("crypto",),
             description="前端加密用法识别"),
    ToolSpec("analyze_dev_mindset", _dispatch_analyze_dev_mindset,
             domains=("web",), description="开发者心智模型推断"),
    ToolSpec("analyze_psychology", _dispatch_analyze_psychology,
             domains=("social",), description="业务/心理视角分析"),
    ToolSpec("analyze_dataflow", _dispatch_analyze_dataflow,
             primitives=("can_control_input",), domains=("web",),
             description="source→sink 数据流"),
    ToolSpec("search_knowledge", _dispatch_search_knowledge,
             risk="low", domains=("knowledge",), description="本地知识混合检索"),
    ToolSpec("http_request", _dispatch_http_request, extra=("user_id", "task_id"),
             primitives=("can_reach", "can_control_input"), risk="medium",
             domains=("web",), description="发 HTTP 请求（带会话）"),
    ToolSpec("session_create", _dispatch_session_create, extra=("user_id", "task_id"),
             primitives=("has_session",), side_effects="write", risk="low",
             domains=("auth",), description="创建/登录会话（加密落 auth_session，仅当前 task 可用）"),
    ToolSpec("credential_use", _dispatch_credential_use, extra=("user_id", "task_id"),
             primitives=("has_session", "is_privileged"), side_effects="write", risk="medium",
             domains=("auth",), description="凭据经纪：按 principal 解析并登录（明文不出工具层）"),
    ToolSpec("session_switch", _dispatch_session_switch, extra=("user_id", "task_id"),
             primitives=("has_session",), domains=("auth",), description="切换会话"),
    ToolSpec("evidence_get", _dispatch_evidence_get, extra=("user_id", "task_id"),
             domains=("evidence",), description="Read raw task evidence/event by evidence_id, event_seq, query or legacy exchangeId"),
    ToolSpec("captcha_submit", _dispatch_captcha_submit, extra=("task_id",),
             side_effects="write", risk="low", domains=("auth",),
             description="人工验证码恢复暂停的 LLM-Core 任务"),
    ToolSpec("finding_create", _dispatch_finding_create, extra=("user_id", "task_id"),
             side_effects="write", risk="low", domains=("evidence",),
             description="把确认的发现持久化为 Finding"),
    ToolSpec("browser_capture", _dispatch_browser_capture, extra=("user_id", "task_id"),
             primitives=("can_control_input",), risk="medium", domains=("web",),
             description="浏览器采集（HAR/JS/XHR/截图）"),
    ToolSpec("mutate_compare", _dispatch_mutate_compare, extra=("user_id", "task_id"),
             primitives=("can_control_input",), risk="medium", domains=("web",),
             description="定向变异 + 差分对比"),
    ToolSpec("nuclei_scan", _dispatch_nuclei_scan, extra=("user_id", "task_id"),
             primitives=("has_vuln",), risk="medium", domains=("web",),
             description="nuclei 模板扫描"),
    ToolSpec("sqlmap_scan", _dispatch_sqlmap_scan, extra=("user_id", "task_id"),
             primitives=("can_control_input", "has_data"), risk="medium",
             domains=("web",), description="sqlmap 注入扫描"),
    ToolSpec("nikto_scan", _dispatch_nikto_scan, extra=("user_id", "task_id"),
             primitives=("has_vuln",), risk="medium", domains=("web",),
             description="nikto 服务器扫描"),
    ToolSpec("protocol_probe", _dispatch_protocol_probe, extra=("user_id", "task_id"),
             primitives=("can_reach",), risk="medium", domains=("network",),
             description="协议探测（RDP/SMB/WinRM/MSSQL 等）"),
    ToolSpec("js_extract_apis", _dispatch_js_extract_apis,
             primitives=("can_control_input",), domains=("web",),
             description="DEPRECATED, use js_api_extract. 从 JS 提取 API 端点（转发实现）"),
    ToolSpec("infer_state_machine", _dispatch_infer_state_machine,
             domains=("business",), description="推断业务状态机"),
    ToolSpec("forge_tool", _dispatch_forge_tool,
             extra=("task_id",),
             risk="high", side_effects="exec", requires_approval=False,
             domains=("forge",),
             description="把脚本注册成临时工具（必须过回归，ADR-007 P4-4）"),
    ToolSpec("execute_code", _dispatch_execute_code,
             extra=("task_id",),
             side_effects="exec", risk="high", requires_approval=False,
             domains=("any",), description="沙箱内执行代码（任务有目标时默认允许出网到该目标；账号/验证码才暂停）"),
    ToolSpec("sandbox_http", _dispatch_sandbox_http,
             extra=("task_id",),
             risk="medium", side_effects="read",
             domains=("web", "sandbox"),
             description="任务沙箱内发 HTTP（P4-6：实现器默认用它）"),
    ToolSpec("raw_http", _dispatch_raw_http,
             primitives=("can_reach", "can_control_input"), risk="medium",
             domains=("web", "network"), description="原始 HTTP/TCP 报文（走私/畸形包）"),
)

def _utility_handler(name: str):
    async def _run(args: dict) -> dict:
        return await utility_dispatch(name, args)

    return _run


_UTILITY_TOOL_SPECS = tuple(
    ToolSpec(
        schema["function"]["name"],
        _utility_handler(schema["function"]["name"]),
        side_effects="read",
        domains=("utility",),
        description=schema["function"]["description"],
    )
    for schema in UTILITY_TOOL_SCHEMAS
    # P1-3: tree_update 必须拿到 task_id 才能真正落库，走下面单独注册的实现。
    if schema["function"]["name"] != "tree_update"
)

_TREE_UPDATE_SPEC = ToolSpec(
    "tree_update",
    _dispatch_tree_update,
    extra=("user_id", "task_id"),
    side_effects="write",
    risk="low",
    domains=("evidence", "tree"),
    description=(
        "Update the target model and hypothesis states on the task tree. "
        "Persisted via backend task-tree API; returns the real tree summary."
    ),
)

_CTF_DESCRIPTIONS = {s["function"]["name"]: s["function"]["description"] for s in CTF_TOOL_SCHEMAS}
_CTF_TOOL_SPECS = tuple(
    ToolSpec(
        name,
        handler,
        extra=("user_id", "task_id"),
        side_effects="write" if name in ("ctf_login", "ctf_submit_flag") else "read",
        risk="medium",
        domains=("ctf",),
        description=_CTF_DESCRIPTIONS.get(name, ""),
    )
    for name, handler in CTF_HANDLERS.items()
)

_WEB_DESCRIPTIONS = {s["function"]["name"]: s["function"]["description"] for s in WEB_TOOL_SCHEMAS}
_WEB_TOOL_SPECS = tuple(
    ToolSpec(name, handler, side_effects="read", risk="medium", domains=("web",),
             description=_WEB_DESCRIPTIONS.get(name, ""))
    for name, handler in WEB_HANDLERS.items()
)

_BINARY_DESCRIPTIONS = {s["function"]["name"]: s["function"]["description"]
                        for s in BINARY_TOOL_SCHEMAS}
_BINARY_TOOL_SPECS = tuple(
    ToolSpec(name, handler, side_effects="read", domains=("binary", "forensics"),
             description=_BINARY_DESCRIPTIONS.get(name, ""))
    for name, handler in BINARY_HANDLERS.items()
)

_FORENSICS_DESCRIPTIONS = {s["function"]["name"]: s["function"]["description"]
                           for s in FORENSICS_TOOL_SCHEMAS}
_FORENSICS_TOOL_SPECS = tuple(
    ToolSpec(name, handler, side_effects="read", domains=("forensics",),
             description=_FORENSICS_DESCRIPTIONS.get(name, ""))
    for name, handler in FORENSICS_HANDLERS.items()
)

_CLOUD_DESCRIPTIONS = {s["function"]["name"]: s["function"]["description"]
                       for s in CLOUD_TOOL_SCHEMAS}
_CLOUD_TOOL_SPECS = tuple(
    ToolSpec(name, handler, side_effects="read", risk="medium",
             domains=("cloud", "container"),
             description=_CLOUD_DESCRIPTIONS.get(name, ""))
    for name, handler in CLOUD_HANDLERS.items()
)

_CRYPTO_DESCRIPTIONS = {s["function"]["name"]: s["function"]["description"]
                        for s in CRYPTO_TOOL_SCHEMAS}
_CRYPTO_TOOL_SPECS = tuple(
    ToolSpec(name, handler, side_effects="read", domains=("crypto", "ctf"),
             description=_CRYPTO_DESCRIPTIONS.get(name, ""))
    for name, handler in CRYPTO_HANDLERS.items()
)

_NETWORK_DESCRIPTIONS = {s["function"]["name"]: s["function"]["description"]
                         for s in NETWORK_TOOL_SCHEMAS}
_NETWORK_TOOL_SPECS = tuple(
    ToolSpec(name, handler, side_effects="read", risk="medium", domains=("network",),
             description=_NETWORK_DESCRIPTIONS.get(name, ""))
    for name, handler in NETWORK_HANDLERS.items()
)

_WEB3_DESCRIPTIONS = {s["function"]["name"]: s["function"]["description"]
                      for s in WEB3_TOOL_SCHEMAS}
_WEB3_TOOL_SPECS = tuple(
    ToolSpec(name, handler, side_effects="read", domains=("web3",),
             description=_WEB3_DESCRIPTIONS.get(name, ""))
    for name, handler in WEB3_HANDLERS.items()
)

_ICS_DESCRIPTIONS = {s["function"]["name"]: s["function"]["description"]
                     for s in ICS_TOOL_SCHEMAS}
_ICS_TOOL_SPECS = tuple(
    ToolSpec(name, handler, side_effects="read", risk="medium", domains=("ics",),
             description=_ICS_DESCRIPTIONS.get(name, ""))
    for name, handler in ICS_HANDLERS.items()
)

_AD_DESCRIPTIONS = {s["function"]["name"]: s["function"]["description"]
                    for s in AD_TOOL_SCHEMAS}
_AD_TOOL_SPECS = tuple(
    ToolSpec(name, handler, side_effects="read", risk="medium", domains=("ad",),
             description=_AD_DESCRIPTIONS.get(name, ""))
    for name, handler in AD_HANDLERS.items()
)

_ENDPOINT_DESCRIPTIONS = {s["function"]["name"]: s["function"]["description"]
                          for s in ENDPOINT_TOOL_SCHEMAS}
_ENDPOINT_TOOL_SPECS = tuple(
    ToolSpec(name, handler, side_effects="read", domains=("endpoint",),
             description=_ENDPOINT_DESCRIPTIONS.get(name, ""))
    for name, handler in ENDPOINT_HANDLERS.items()
)

_PRIVACY_DESCRIPTIONS = {s["function"]["name"]: s["function"]["description"]
                         for s in PRIVACY_TOOL_SCHEMAS}
_PRIVACY_TOOL_SPECS = tuple(
    ToolSpec(name, handler, side_effects="read", domains=("privacy",),
             description=_PRIVACY_DESCRIPTIONS.get(name, ""))
    for name, handler in PRIVACY_HANDLERS.items()
)

# P6：OOB 工具需要 task_id 才能分配 token / 写证据，属于"写证据"类动作
_OOB_DESCRIPTIONS = {s["function"]["name"]: s["function"]["description"]
                     for s in OOB_TOOL_SCHEMAS}
_OOB_TOOL_SPECS = tuple(
    ToolSpec(name, handler, extra=("user_id", "task_id"),
             side_effects="write", risk="low", domains=("evidence", "oob"),
             description=_OOB_DESCRIPTIONS.get(name, ""))
    for name, handler in OOB_HANDLERS.items()
)

# P12-A：认证/授权感知（只读探测，证据来自响应本身；不产生写副作用）
_AUTHZ_DESCRIPTIONS = {s["function"]["name"]: s["function"]["description"]
                       for s in AUTHZ_TOOL_SCHEMAS}
_AUTHZ_TOOL_SPECS = tuple(
    ToolSpec(name, handler, extra=("user_id", "task_id"),
             side_effects="read", risk="medium", domains=("web", "authz"),
             description=_AUTHZ_DESCRIPTIONS.get(name, ""))
    for name, handler in AUTHZ_HANDLERS.items()
)

# P5：报告九段 / PoC（写报告与 PoC 实体，需要 user_id + task_id 才能落到任务上）
_REPORT_DESCRIPTIONS = {s["function"]["name"]: s["function"]["description"]
                        for s in REPORT_TOOL_SCHEMAS}
_REPORT_TOOL_SPECS = tuple(
    ToolSpec(name, handler, extra=("user_id", "task_id"),
             side_effects="write", risk="low", domains=("report", "evidence"),
             description=_REPORT_DESCRIPTIONS.get(name, ""))
    for name, handler in REPORT_HANDLERS.items()
)

# P12-B：构造类工具（upload / LFI / 反序列化）；只读网络探针，side_effects=read
_CONSTRUCT_DESCRIPTIONS = {s["function"]["name"]: s["function"]["description"]
                           for s in CONSTRUCT_TOOL_SCHEMAS}
_CONSTRUCT_TOOL_SPECS = tuple(
    ToolSpec(name, handler, side_effects="read", risk="medium",
             domains=("web", "construct"), description=_CONSTRUCT_DESCRIPTIONS.get(name, ""))
    for name, handler in CONSTRUCT_HANDLERS.items()
)

# P12-C：验证类工具（状态空间 / 竞态 / 金额 / 幂等）；会写业务数据，side_effects=write
_LOGIC_DESCRIPTIONS = {s["function"]["name"]: s["function"]["description"]
                       for s in LOGIC_TOOL_SCHEMAS}
_LOGIC_TOOL_SPECS = tuple(
    ToolSpec(name, handler, side_effects="write", risk="medium",
             domains=("business", "logic"), description=_LOGIC_DESCRIPTIONS.get(name, ""))
    for name, handler in LOGIC_HANDLERS.items()
)

# P12-D：机制库（只读）与平台工具（trivy/kube-bench/MCP，读+外部调用）
_MECHANISM_DESCRIPTIONS = {s["function"]["name"]: s["function"]["description"]
                           for s in MECHANISM_TOOL_SCHEMAS}
_MECHANISM_TOOL_SPECS = tuple(
    ToolSpec(name, handler, side_effects="read", domains=("mechanism", "knowledge"),
             description=_MECHANISM_DESCRIPTIONS.get(name, ""))
    for name, handler in MECHANISM_HANDLERS.items()
)

_PLATFORM_DESCRIPTIONS = {s["function"]["name"]: s["function"]["description"]
                          for s in PLATFORM_TOOL_SCHEMAS}
_PLATFORM_TOOL_SPECS = tuple(
    ToolSpec(name, handler, side_effects="read", risk="medium",
             domains=("cloud", "container", "mcp"),
             description=_PLATFORM_DESCRIPTIONS.get(name, ""))
    for name, handler in PLATFORM_HANDLERS.items()
)

# P7：内网 pivot（写通道/写资产图；必须带 user_id + task_id）
_PIVOT_DESCRIPTIONS = {s["function"]["name"]: s["function"]["description"]
                       for s in PIVOT_TOOL_SCHEMAS}
_PIVOT_TOOL_SPECS = tuple(
    ToolSpec(name, handler, extra=("user_id", "task_id"), side_effects="write",
             risk="medium", domains=("network", "evidence"),
             description=_PIVOT_DESCRIPTIONS.get(name, ""))
    for name, handler in PIVOT_HANDLERS.items()
)

_LOGIN_HANDOFF_DESCRIPTIONS = {
    "login_handoff": "遇到登录墙时交给人工：渲染真实登录页、列出字段并暂停任务等人填写",
}
_LOGIN_HANDOFF_TOOL_SPECS = tuple(
    ToolSpec(name, handler, extra=("user_id", "task_id"), side_effects="write",
             risk="low", domains=("auth",),
             description=_LOGIN_HANDOFF_DESCRIPTIONS.get(name, ""))
    for name, handler in LOGIN_HANDOFF_HANDLERS.items()
)

_TOOL_SPECS = (_TOOL_SPECS + _UTILITY_TOOL_SPECS + (_TREE_UPDATE_SPEC,) + _CTF_TOOL_SPECS
               + _WEB_TOOL_SPECS + _BINARY_TOOL_SPECS + _FORENSICS_TOOL_SPECS
               + _CLOUD_TOOL_SPECS + _CRYPTO_TOOL_SPECS + _NETWORK_TOOL_SPECS
               + _WEB3_TOOL_SPECS + _ICS_TOOL_SPECS + _AD_TOOL_SPECS
               + _ENDPOINT_TOOL_SPECS + _PRIVACY_TOOL_SPECS + _OOB_TOOL_SPECS
               + _AUTHZ_TOOL_SPECS + _REPORT_TOOL_SPECS + _CONSTRUCT_TOOL_SPECS
               + _LOGIC_TOOL_SPECS + _MECHANISM_TOOL_SPECS + _PLATFORM_TOOL_SPECS
               + _PIVOT_TOOL_SPECS + _LOGIN_HANDOFF_TOOL_SPECS
               + AGENT_BUILTIN_TOOL_SPECS)


def _register_tools() -> None:
    """幂等注册（kernel 懒加载时也会调用它，见 registry.ensure_builtins）。"""
    for _spec in _TOOL_SPECS:
        register(_spec)


_register_tools()

# 注意：``captcha_submit`` 在 TOOL_NAMES 里但**故意不注册** —— 它至今没有实现，
# 注册表里缺它时内核会返回 ``tool not implemented``，与重构前一致。
# 这条"缺口"由 tests/test_kernel.py::test_unimplemented_tools_are_frozen 冻结：
# 新增任何未实现的工具都会让该测试失败，避免再出现"注册了但调不通"。
