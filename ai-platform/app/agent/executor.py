"""
Agent Tool 执行器：根据 tool 名分发到本地 service 或 backend HTTP。

- LOCAL tool：直接 import ai-platform 内的 service（零 HTTP 开销）
- HTTP tool：调用 backend 的 REST 接口（跨进程）

所有 tool 执行**不抛异常**，失败返回 {"error": "..."}，让 LLM 看到并决策。
"""
from __future__ import annotations

import asyncio
import os
import traceback

import httpx

from app.agent.tools import TOOL_NAMES


BACKEND_URL = os.getenv("BACKEND_URL", "http://backend:8080")
INTERNAL_API_TOKEN = os.getenv("INTERNAL_API_TOKEN", "")
HTTP_TIMEOUT = 120.0

# 内部服务认证头（调用 backend 内部接口用）
_INTERNAL_HEADERS = {"X-Internal-Token": INTERNAL_API_TOKEN} if INTERNAL_API_TOKEN else {}


async def execute_tool(name: str, args: dict, user_id: int = 0, task_id: str = "") -> dict:
    """执行 tool，返回结构化 dict（失败返回 {"error": ...}，不抛）。"""
    if name not in TOOL_NAMES:
        return {"error": f"unknown tool: {name}"}

    try:
        # ---------- HTTP tools ----------
        if name == "crawl_website":
            return await _http_post("/api/crawler/sync-crawl", {
                "url": args.get("url", ""),
                "maxDepth": args.get("max_depth", 3),
                "maxUrls": args.get("max_urls", 200),
            })

        if name == "fetch_js_content":
            return await _http_get("/api/crawler/fetch-js", {
                "url": args.get("url", ""),
            })

        # ---------- LOCAL tools ----------
        if name == "analyze_js":
            from app.services.analyzer import analyze_js
            return await analyze_js(
                code_snippet=args.get("code_snippet", ""),
                file_path=args.get("file_path", ""),
                line_number=args.get("line_number"),
                context=args.get("context"),
            )

        if name == "analyze_crypto":
            from app.services.crypto_audit import analyze_crypto
            return await analyze_crypto(
                args.get("code_snippet", ""),
                asset=args.get("file_path") or None,
            )

        if name == "analyze_dev_mindset":
            from app.services.dev_mindset import analyze_dev_mindset
            return await analyze_dev_mindset(
                code_features=args.get("code_features") or [],
                api_patterns=args.get("api_patterns") or [],
                framework_hints=args.get("framework_hints") or [],
            )

        if name == "analyze_psychology":
            from app.services.psychology import analyze_developer_psychology
            # 同步函数，用 to_thread 包装
            return await asyncio.to_thread(
                analyze_developer_psychology,
                args.get("code_snippets") or [],
                args.get("repo_metadata"),
            )

        if name == "analyze_dataflow":
            from app.services.dataflow import analyze_dataflow
            return await analyze_dataflow(
                graph={
                    "nodes": args.get("nodes") or [],
                    "requests": args.get("requests") or [],
                },
                keywords=args.get("keywords") or [],
            )

        if name == "search_knowledge":
            from app.kb.retriever import hybrid_search
            hits = await hybrid_search(
                query=args.get("query", ""),
                top_k=min(int(args.get("top_k") or 5), 20),
            )
            return {
                "results": [
                    {
                        "text": getattr(h, "text", "")[:2000],
                        "score": float(getattr(h, "score", 0.0) or 0.0),
                        "metadata": getattr(h, "metadata", {}) or {},
                    }
                    for h in (hits or [])
                ]
            }

        # ---------- M4 新工具 ----------
        if name == "http_request":
            return await _dispatch_http_request(args, user_id, task_id)

        if name == "session_create":
            return await _dispatch_session_create(args, user_id)

        if name == "session_switch":
            return await _dispatch_session_switch(args)

        if name == "evidence_get":
            return await _dispatch_evidence_get(args, user_id)

        if name == "captcha_submit":
            return await _dispatch_captcha_submit(args, user_id, task_id)

    except Exception as e:
        traceback.print_exc()
        return {"error": f"{type(e).__name__}: {e}"}

    return {"error": f"tool not implemented: {name}"}


async def _http_post(path: str, body: dict) -> dict:
    url = BACKEND_URL.rstrip("/") + path
    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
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
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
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

    store = get_store()
    cur = store.current()
    sid = args.get("sessionId") or (cur.session_id if cur else None)
    sess = store.get(sid) if sid else None

    headers = dict(args.get("headers") or {})
    cookies = dict(args.get("cookies") or {})
    if sess:
        cookies = {**sess.cookies, **cookies}
        headers = {**sess.headers, **headers}

    spec = RequestSpec(
        method=(args.get("method") or "GET").upper(),
        url=args.get("url") or "",
        headers=headers,
        cookies=cookies,
        body=args.get("body"),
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
    try:
        from app.collector.captcha import detect_captcha
        pause = detect_captcha(resp)
        if pause:
            return {"__pause__": pause}
    except Exception:
        pass

    return resp.to_dict()


async def _dispatch_session_create(args: dict, user_id: int) -> dict:
    from app.collector.session import get_store, SessionSpec

    spec = SessionSpec(
        session_id=args.get("sessionId") or "",
        label=args.get("label") or "",
        role_tag=args.get("roleTag") or "anonymous",
        username=args.get("username"),
        password=args.get("password"),
        login_url=args.get("loginUrl"),
        login_payload=args.get("loginPayload"),
        auto_login=bool(args.get("autoLogin")),
    )
    return await get_store().create(spec, user_id=user_id)


async def _dispatch_session_switch(args: dict) -> dict:
    from app.collector.session import get_store
    return await get_store().switch(args.get("sessionId") or "")


async def _dispatch_evidence_get(args: dict, user_id: int) -> dict:
    from app.clients import backend as backend_client
    eid = args.get("exchangeId")
    if not eid:
        return {"error": "M4 暂只支持 exchangeId 查询（label/taskId 待后端补内部接口）"}
    return await backend_client.get_http_exchange(eid, user_id=user_id)

