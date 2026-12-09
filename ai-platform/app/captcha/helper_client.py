"""验证码/登录人工接管的 helper 客户端。

helper 是 ``tools/auth-browser-helper.py``（容器 aias-browser-browser-handoff-1，
端口映射到宿主 18800）。它负责真正的浏览器渲染与截图，这里只做 HTTP 转发。

设计约束（用户要求）：
  · 只服务"登录/验证码"这一件事，不进扫描工具注册表、不改 tool_router；
  · 所有请求都带 task_id，helper 侧跨任务返回 403；
  · helper 不可用时报结构化错误，不许静默降级成"没有验证码"。
"""
from __future__ import annotations

import os
from typing import Any

import httpx

# 容器内访问宿主映射端口；可用 CAPTCHA_HELPER_URL 覆盖（例如单元测试指向假服务）
HELPER_URL = (os.getenv("CAPTCHA_HELPER_URL") or "http://host.docker.internal:18800").rstrip("/")
TIMEOUT = float(os.getenv("CAPTCHA_HELPER_TIMEOUT", "120"))


class HelperUnavailable(RuntimeError):
    """helper 不可达或返回 5xx。调用方必须把它当失败，不能当"无验证码"。"""


class SessionExpired(RuntimeError):
    """helper 说这个 session 不存在（404）。

    实测踩到：handoff 容器重启 / 会话 TTL 到期后，前端还拿着旧 session_id 提交，
    helper 返回 404，被包成 5xx，用户看到的是"AI 服务暂不可用"——
    完全不可解释。这条必须单独区分，前端要提示"重新探测"。
    """


async def _post(path: str, payload: dict[str, Any], timeout: float | None = None) -> dict[str, Any]:
    try:
        async with httpx.AsyncClient(timeout=timeout or TIMEOUT, trust_env=False) as client:
            resp = await client.post(f"{HELPER_URL}{path}", json=payload)
    except httpx.HTTPError as exc:
        raise HelperUnavailable(f"{type(exc).__name__}: {exc}") from exc
    body: dict[str, Any] = {}
    try:
        body = resp.json()
    except ValueError:
        body = {"ok": False, "error": (resp.text or "")[:200]}
    if resp.status_code == 404 or body.get("error") == "unknown session":
        raise SessionExpired(
            f"helper {path}: session 不存在或已过期（容器重启/TTL 到期），请重新探测登录页")
    if resp.status_code >= 400:
        raise HelperUnavailable(
            f"helper {path} HTTP {resp.status_code}: {str(body.get('error') or '')[:200]}")
    return body


async def probe(url: str, task_id: str, settle_ms: int = 2500) -> dict[str, Any]:
    """给 URL → 渲染 → 登录面清单（tier/roles/submit/csrf/captcha）。只读。"""
    return await _post("/probe", {"url": url, "task_id": task_id, "settle_ms": settle_ms})


async def grab(session_id: str, task_id: str, selector: str = "",
               reload: bool = False, url: str = "", settle_ms: int = 1200) -> dict[str, Any]:
    """取验证码图。reload=True 时先在同一会话里重新加载（验证码常常要刷新才出现）。"""
    payload: dict[str, Any] = {"session_id": session_id, "task_id": task_id,
                               "selector": selector, "reload": reload, "settle_ms": settle_ms}
    if url:
        payload["url"] = url
    return await _post("/captcha/grab", payload)


async def refresh(session_id: str, task_id: str, url: str = "", settle_ms: int = 1500,
                  reload: bool = True) -> dict[str, Any]:
    """同一会话重新解析当前页（reload=True 才真的重新加载）。

    2A/T3：提交后的探测必须 reload=False —— 多步登录的第二步是前端异步切换出来的，
    page.goto() 会把页面打回第一步。
    """
    return await _post("/captcha/refresh", {"session_id": session_id, "task_id": task_id,
                                            "url": url, "settle_ms": settle_ms,
                                            "reload": bool(reload)})


async def status(session_id: str, task_id: str) -> dict[str, Any]:
    """读某个（任务绑定的）浏览器会话状态，含当前 cookie 列表。

    用途：人在 /captcha/answer 这条路径里完成登录后，finish 需要从这个会话取 cookie
    （它和"真实画面"是两套 context，不能互相读）。跨任务仍由 helper 的 _session 拦（403）。
    """
    return await _post("/status", {"session_id": session_id, "task_id": task_id})


async def screen_show(url: str, label: str = "", create: bool = False) -> dict[str, Any]:
    """在有头浏览器里打开页面；label 决定用哪一套 context（2A/T4 多会话）。

    create=True 表示"新建会话"语义：label 已存在时 helper 返回 409（覆盖会让越权判定失真）。
    """
    payload: dict[str, Any] = {"url": url, "label": label or ""}
    if create:
        payload["create"] = True
    return await _post("/screen/show", payload, timeout=180)


async def screen_cookies(label: str = "", full: bool = True, url: str = "") -> dict[str, Any]:
    """取某个 label 的画面 cookie（按 label 隔离，互不覆盖）。"""
    return await _post("/screen/cookies", {"label": label or "", "full": bool(full),
                                           "url": url or ""}, timeout=90)


async def screen_close(label: str) -> dict[str, Any]:
    """删除一个 label：释放 context + 删除该 label 的 storage_state 文件。"""
    return await _post("/screen/close", {"label": label or ""}, timeout=90)


async def answer(session_id: str, task_id: str, *,
                 value: str = "", selector: str = "",
                 fields: dict[str, Any] | None = None,
                 submit: bool = False,
                 submit_selector: str = "") -> dict[str, Any]:
    """把人填的值写回页面（可一次填多个角色）+ 可选提交。"""
    payload: dict[str, Any] = {"session_id": session_id, "task_id": task_id,
                               "value": value, "selector": selector,
                               "submit": submit, "submit_selector": submit_selector}
    if fields:
        payload["fields"] = fields
    return await _post("/captcha/answer", payload)


async def health() -> dict[str, Any]:
    try:
        async with httpx.AsyncClient(timeout=8, trust_env=False) as client:
            resp = await client.get(f"{HELPER_URL}/health")
        return {"ok": resp.status_code == 200, "status": resp.status_code,
                "body": resp.text[:200]}
    except httpx.HTTPError as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
