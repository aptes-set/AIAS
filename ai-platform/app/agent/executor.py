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
        # ---------- 沙箱代码执行（P0：强制计算走代码） ----------
        if name == "execute_code":
            from app.agent.sandbox import get_sandbox
            sb = get_sandbox()
            return await sb.run(
                language=args.get("language", "python"),
                code=args.get("code", ""),
                timeout=int(args.get("timeout", 60)),
                stdin=args.get("stdin", ""),
            )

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

        # ---------- LOCAL tools（M8: 统一包装为假设 + 数据充分性门控） ----------
        if name == "analyze_js":
            return await _dispatch_analyze_js(args)

        if name == "analyze_crypto":
            return await _dispatch_analyze_crypto(args)

        if name == "analyze_dev_mindset":
            return await _dispatch_analyze_dev_mindset(args)

        if name == "analyze_psychology":
            return await _dispatch_analyze_psychology(args)

        if name == "analyze_dataflow":
            return await _dispatch_analyze_dataflow(args)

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

        if name == "browser_capture":
            return await _dispatch_browser_capture(args, user_id, task_id)

        if name == "mutate_compare":
            return await _dispatch_mutate_compare(args, user_id, task_id)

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

    r = resp.to_dict()
    if args.get("label"):
        r["label"] = args["label"]
    return r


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



async def _dispatch_browser_capture(args: dict, user_id: int, task_id: str) -> dict:
    from app.collector.browser_engine import get_browser_engine
    from app.collector.session import get_store

    store = get_store()
    sid = args.get("sessionId")
    sess = store.get(sid) if sid else store.current()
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
    )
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
    sess = store.get(sid) if sid else store.current()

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

    # baseline 命中验证码 → 走暂停
    pause = detect_captcha(base_resp) if not base_resp.error else None
    if pause:
        return {"__pause__": pause}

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
        return {"__pause__": pause_hit}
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
