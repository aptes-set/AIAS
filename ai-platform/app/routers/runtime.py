"""ReasoningRuntime API.

One explicit step is exposed first; a long-running loop belongs to the
worker/orchestrator layer, not to an unbounded HTTP request.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

import httpx

from app.captcha import helper_client as captcha_helper
from app.llm import LLMClient
from app.runtime.client import TaskRuntimeClient
from app.runtime.local_login import fetch_captcha, login as local_login
from app.runtime.reasoner import Reasoner
from app.runtime.service import ReasoningRuntime
from app.runtime.tool_router import ToolRouter

router = APIRouter(prefix="/api/v1/runtime", tags=["runtime"])


class RuntimeStepRequest(BaseModel):
    tool_name: str | None = None
    tool_args: dict[str, Any] = Field(default_factory=dict)
    user_intent: str = ""
    budget: dict[str, Any] = Field(default_factory=dict)
    read_only: bool = False
    max_risk: str = "high"


class LocalLoginRequest(BaseModel):
    username: str
    password: str
    captcha_id: str
    captcha_code: str


class WaitRequest(BaseModel):
    state: str
    payload: dict[str, Any] = Field(default_factory=dict)

class LoginHandoffRequest(BaseModel):
    """给 URL 让 helper 渲染并列出登录面；随后把任务置为"等人"。"""
    url: str = Field(min_length=8, max_length=2048)
    settle_ms: int = Field(default=2500, ge=0, le=15000)
    label: str = Field(default="", max_length=64)


class LoginHandoffAnswerRequest(BaseModel):
    """人填完后回填：value 是验证码，fields 是账号/密码等角色值。"""
    session_id: str = Field(min_length=8, max_length=64)
    value: str = Field(default="", max_length=256)
    selector: str = Field(default="", max_length=256)
    fields: dict[str, Any] | None = None
    submit: bool = False
    submit_selector: str = Field(default="", max_length=256)



def _runtime() -> ReasoningRuntime:
    return ReasoningRuntime(
        reasoner=Reasoner(LLMClient()),
        router=ToolRouter(),
        client=TaskRuntimeClient(),
    )


@router.get("/health")
async def health() -> dict[str, Any]:
    return {
        "ok": True,
        "service": "reasoning-runtime",
        "backend": TaskRuntimeClient().base_url,
    }


@router.post("/tasks/{task_id}/step")
async def step(task_id: str, request: RuntimeStepRequest) -> dict[str, Any]:
    try:
        result = await _runtime().step(
            task_id,
            tool_name=request.tool_name,
            tool_args=request.tool_args,
            user_intent=request.user_intent,
            budget=request.budget,
            read_only=request.read_only,
            max_risk=request.max_risk,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"runtime step failed: {exc}") from exc
    return {"code": 200, "message": "ok", "data": result}


@router.post("/tasks/{task_id}/wait")
async def wait(task_id: str, request: WaitRequest) -> dict[str, Any]:
    allowed = {"waiting_user", "waiting_captcha", "waiting_credential", "waiting_approval"}
    if request.state not in allowed:
        raise HTTPException(status_code=400, detail=f"state must be one of {sorted(allowed)}")
    client = TaskRuntimeClient()
    try:
        await client.transition(task_id, request.state, actor="runtime",
                                reason="runtime requested human input")
    except Exception as exc:
        raise HTTPException(status_code=409, detail=f"cannot enter waiting state: {exc}") from exc
    await client.append_event(task_id, request.state, request.payload)
    return {"code": 200, "message": "ok", "data": {"task_id": task_id, "state": request.state}}


@router.post("/tasks/{task_id}/captcha")
async def captcha(task_id: str) -> dict[str, Any]:
    client = TaskRuntimeClient()
    # A direct local-login task is created in planning; no scan step is run.
    task = await client.get_task(task_id)
    if task.get("state") == "planning":
        await client.transition(task_id, "running", actor="runtime",
                                reason="direct local login handoff")
    captcha_data = await fetch_captcha()
    try:
        await client.transition(task_id, "waiting_captcha", actor="runtime",
                                reason="local login captcha required")
    except Exception as exc:
        raise HTTPException(status_code=409, detail=f"cannot wait for captcha: {exc}") from exc
    await client.append_event(task_id, "waiting_captcha", captcha_data)
    return {"code": 200, "message": "ok", "data": captcha_data}


@router.post("/tasks/{task_id}/login-handoff")
async def login_handoff(task_id: str, request: LoginHandoffRequest) -> dict[str, Any]:
    """给一个 URL：helper 渲染 → 登录面清单 → 任务转"等人" → 写 auth_step 事件。

    这是"正常扫描遇到登录墙"的入口：调用方（工具/采集器/前端）只需要给 URL，
    不需要预先知道字段名。没有验证码时 captcha.kind=none，仍然转 waiting_login，
    人只需要填账号密码。
    """
    try:
        probed = await captcha_helper.probe(request.url, task_id, request.settle_ms)
    except captcha_helper.SessionExpired as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except captcha_helper.HelperUnavailable as exc:
        raise HTTPException(status_code=503, detail=f"captcha helper unavailable: {exc}") from exc

    # 第 1 层 LLM 分析 + 第 2 层规则兜底（两条路径共用同一份合并逻辑）
    from app.captcha import builder as captcha_builder

    enriched = await captcha_builder.enrich(probed)
    captcha = enriched["captcha"]
    kind = enriched["captcha_kind"]
    has_captcha = kind != "none"
    state = "waiting_captcha" if has_captcha else "waiting_login"
    payload = {
        "source": "url_probe",
        "label": request.label,
        "url": request.url,
        "tier": probed.get("tier"),
        "reasons": probed.get("reasons"),
        "roles": enriched["roles"],
        "fields": enriched["fields"],
        "analysis": enriched["analysis"],
        "submit": enriched["submit"],
        "csrf": probed.get("csrf"),
        "captcha": {**captcha, "kind": kind},
        "session_id": probed.get("session_id"),
        "title": probed.get("title"),
        "final_url": probed.get("final_url"),
    }
    client = TaskRuntimeClient()
    try:
        await client.transition(task_id, state, actor="runtime",
                                reason=f"login handoff: {probed.get('tier')}")
    except Exception:  # noqa: BLE001 已经在 waiting 状态时 transition 会拒绝，不影响事件
        pass
    await client.append_event(task_id, "auth_step", payload)
    return {"code": 200, "message": "ok", "data": payload}


_LOGIN_PAGE_HINTS = ("login", "signin", "sign-in", "sso", "auth", "cas", "验证码", "密码")
_FAIL_HINTS = ("wrong", "incorrect", "invalid", "failed", "error", "denied",
               "错误", "失败", "不正确", "有误", "验证码错", "锁定", "locked")
_OK_HINTS = ("success", "welcome", "dashboard", "已登录", "登录成功", "退出登录", "logout")


def _site_message(text: str) -> dict[str, str]:
    """从页面文本里抽出"站点对这次提交说了什么"。"""
    body = " ".join(str(text or "").split())
    low = body.lower()
    kind = "unknown"
    if any(h in low for h in _FAIL_HINTS):
        kind = "failed"
    elif any(h in low for h in _OK_HINTS):
        kind = "success"
    message = ""
    for line in str(text or "").splitlines():
        clean = line.strip()
        if not clean or len(clean) > 160:
            continue
        if any(h in clean.lower() for h in _FAIL_HINTS + _OK_HINTS):
            message = clean
            break
    return {"kind": kind, "text": message or body[:160]}


def _looks_like_login_page(url_after: str, text: str, captcha_kind: str | None) -> bool:
    """是否仍然停在登录页。

    这里的取向是**保守**：宁可多留一次 waiting，也不要把面板卸掉。
    实测教训：连续失败后站点会切到"验证码/账号锁定/二次验证"页，URL 仍是 /login 但文本里
    没有"密码"两个字；旧判定会认为"已离开登录页"→ 任务回 running → 前端面板被卸载。
    """
    low_url = str(url_after or "").lower()
    if any(hint in low_url for hint in _LOGIN_PAGE_HINTS):
        return True
    low_text = str(text or "").lower()
    # 页面文本里出现这些，说明还在登录流程（失败提示、验证码、锁定、二次验证都算）
    if any(hint in low_text for hint in
           ("密码", "password", "验证码", "captcha", "账号", "锁定", "locked",
            "尝试", "attempt", "二次验证", "verify", "统一认证", "登录")):
        return True
    if str(captcha_kind or "none") != "none":
        return True
    return False


class LoginHandoffRefreshRequest(BaseModel):
    session_id: str = Field(min_length=8, max_length=64)
    url: str = Field(default="", max_length=2048)
    settle_ms: int = Field(default=1500, ge=0, le=15000)


class LoginHandoffScreenRequest(BaseModel):
    url: str = Field(min_length=8, max_length=2048)


@router.post("/tasks/{task_id}/login-handoff/screen")
async def login_handoff_screen(task_id: str,
                              request: LoginHandoffScreenRequest) -> dict[str, Any]:
    """在有头浏览器里打开真实页面（noVNC 看得到的那个窗口）。"""
    try:
        async with httpx.AsyncClient(timeout=120, trust_env=False) as client:
            resp = await client.post(
                f"{captcha_helper.HELPER_URL}/screen/show", json={"url": request.url})
            data = resp.json()
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=503, detail=f"helper unreachable: {exc}") from exc
    try:
        await TaskRuntimeClient().append_event(task_id, "screen_opened", {
            "url": request.url, "ok": bool(data.get("ok")),
            "title": data.get("title"), "reason": str(data.get("reason") or "")[:200],
        })
    except Exception:  # noqa: BLE001
        pass
    return {"code": 200, "message": "ok", "data": data}


class LoginHandoffFinishRequest(BaseModel):
    url: str = Field(default="", max_length=2048)
    resume: bool = True
    user_id: int = 0
    # 可选：人在"探测会话"（/captcha/answer 路径）里完成登录时，从该会话取 cookie。
    # 不传就走真实画面（/screen/cookies），前端行为不变。
    session_id: str = Field(default="", max_length=64)


@router.post("/tasks/{task_id}/login-handoff/finish")
async def login_handoff_finish(task_id: str,
                               request: LoginHandoffFinishRequest | None = None) -> dict[str, Any]:
    """人在画面里登录完成后调用：抓 cookie → 落 auth_session → 任务回 running。

    之前只有 /screen/cookies（抓 + 落库），没有"回 running"这一步，
    于是用户发"人工已经完成登录"任务仍然卡在 waiting_login（实测）。
    """
    import uuid as _uuid

    body = request or LoginHandoffFinishRequest()
    source = "screen"
    try:
        if body.session_id:
            # 人在探测会话里完成（页面表单/answer 路径）：从该会话取 cookie。
            # 跨任务仍由 helper 的 _session 拦（403），等价于画面路径。
            source = "session"
            data = await captcha_helper.status(body.session_id, task_id)
        else:
            async with httpx.AsyncClient(timeout=60, trust_env=False) as client:
                resp = await client.post(
                    f"{captcha_helper.HELPER_URL}/screen/cookies",
                    json={"full": True, "url": body.url})
                data = resp.json()
    except captcha_helper.SessionExpired as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except captcha_helper.HelperUnavailable as exc:
        raise HTTPException(status_code=503, detail=f"helper unreachable: {exc}") from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=503, detail=f"helper unreachable: {exc}") from exc

    cookies = {c.get("name"): c.get("value") for c in (data.get("cookies") or [])
               if c.get("name") and c.get("value")}
    if body.url and cookies:
        # 与 /screen/cookies 同口径：只落目标域的 cookie，避免把无关站点混进会话
        try:
            from urllib.parse import urlparse

            host = (urlparse(body.url).hostname or "").lower()
            if host:
                keep = {}
                for item in (data.get("cookies") or []):
                    domain = str(item.get("domain") or "").lstrip(".").lower()
                    if not domain or host == domain or host.endswith("." + domain) or domain.endswith(host):
                        if item.get("name") and item.get("value"):
                            keep[item["name"]] = item["value"]
                cookies = keep or cookies
        except Exception:  # noqa: BLE001 过滤失败就不过滤
            pass
    client = TaskRuntimeClient()
    if not cookies:
        await client.append_event(task_id, "login_finish_failed", {
            "reason": "画面里没有可用 cookie（确认已在画面里完成登录）",
            "url": data.get("url"),
        })
        return {"code": 200, "message": "ok", "data": {
            **data, "resumed": False, "reason": "画面里没有可用 cookie"}}

    from app.agent.executor import _dispatch_session_create  # 延迟导入避免循环

    user_id = int(getattr(body, "user_id", 0) or 0)
    if not user_id:
        try:
            task = await client.get_task(task_id)
            user_id = int(task.get("user_id") or task.get("userId") or 0)
        except Exception:  # noqa: BLE001
            user_id = 0
    created = await _dispatch_session_create(
        {"sessionId": "screen-login", "label": "screen-login", "roleTag": "user",
         "cookies": cookies, "ttlSeconds": 28800},
        user_id=user_id, task_id=task_id)
    auth_session_id = str(created.get("auth_session_id") or "")

    resumed = False
    if body.resume:
        try:
            await client.transition(task_id, "running", actor="runtime",
                                    reason="human completed login in real screen")
            resumed = True
        except Exception as exc:  # noqa: BLE001
            await client.append_event(task_id, "login_finish_resume_failed", {
                "reason": f"{type(exc).__name__}: {exc}"[:300]})

    await client.append_event(task_id, "login_finished", {
        "cookie_count": len(cookies), "auth_session_id": auth_session_id,
        "resumed": resumed, "url": data.get("url"), "page_title": data.get("title"),
        "cookie_names": sorted(cookies.keys())[:20], "cookie_source": source,
    })
    return {"code": 200, "message": "ok", "data": {
        **data, "cookie_count": len(cookies), "stored": bool(auth_session_id),
        "auth_session_id": auth_session_id, "resumed": resumed, "cookie_source": source,
        "note": ("登录态已落库，任务已回到 running 继续扫描" if resumed
                 else "登录态已落库，但任务状态没有切回 running（看 login_finish_resume_failed 事件）"),
    }}


@router.post("/tasks/{task_id}/login-handoff/screen/cookies")
async def login_handoff_screen_cookies(task_id: str,
                                       request: dict[str, Any] | None = None) -> dict[str, Any]:
    """把真实画面里已登录的 cookie 落成 auth_session，让扫描真的带上登录态。

    用户问"抓到这些数据有啥用、AI 有没有同步登录态"——之前确实只把名字打出来看了。
    这里补上真正的闭环：cookie → backend auth_session（AES 密文）→ 后续工具可用。
    """
    import uuid as _uuid

    try:
        async with httpx.AsyncClient(timeout=60, trust_env=False) as client:
            resp = await client.post(
                f"{captcha_helper.HELPER_URL}/screen/cookies", json={"full": True})
            data = resp.json()
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=503, detail=f"helper unreachable: {exc}") from exc

    cookies = {c.get("name"): c.get("value") for c in (data.get("cookies") or [])
               if c.get("name") and c.get("value")}
    if not cookies:
        return {"code": 200, "message": "ok",
                "data": {**data, "stored": False,
                         "reason": "画面里没有可用的 cookie（先在画面里完成登录）"}}

    # 复用 P7 的落库通道：backend auth_session（AES-256-GCM 密文，带 task_id/expires_at）
    from app.agent.executor import BACKEND_URL, _INTERNAL_HEADERS  # 延迟导入避免循环

    session_key = "screen-login"
    payload = {
        "id": str(_uuid.uuid5(_uuid.NAMESPACE_URL,
                             f"aias://task/{task_id}/session/{session_key}")),
        "label": session_key,
        "roleTag": "user",
        "cookies": cookies,
        "headers": {},
        "ttlSeconds": 28800,
    }
    # 复用 session_create 的同一条路径：内存缓存（http_request 立刻可用）+ auth_session 加密落库。
    # 只写 DB 不写内存的话，扫描工具还是用不上登录态（我第一次就漏了这一步）。
    try:
        from app.agent.executor import _dispatch_session_create  # 延迟导入避免循环

        created = await _dispatch_session_create(
            {"sessionId": "screen-login", "label": "screen-login",
             "roleTag": "user", "cookies": cookies, "ttlSeconds": 28800},
            user_id=int((request or {}).get("user_id") or 0),
            task_id=task_id,
        )
        auth_session_id = str(created.get("auth_session_id") or "")
        stored = bool(auth_session_id)
        store_error = str(created.get("auth_session_error") or "")
    except Exception as exc:  # noqa: BLE001 落库失败要让用户看见，不静默
        auth_session_id = ""
        stored = False
        store_error = f"{type(exc).__name__}: {exc}"

    if stored:
        try:
            await TaskRuntimeClient().append_event(task_id, "auth_session_stored", {
                "auth_session_id": auth_session_id, "cookie_count": len(cookies),
                "cookie_names": sorted(cookies.keys())[:20],
                "source": "novnc_screen", "url": data.get("url"),
                "reusable_by_tools": True,
            })
        except Exception:  # noqa: BLE001
            pass

    return {"code": 200, "message": "ok", "data": {
        **data, "stored": stored, "auth_session_id": auth_session_id,
        "cookie_count": len(cookies), "store_error": store_error,
        "note": ("已落库 auth_session，后续工具可直接复用该登录态"
                 if stored else "落库失败，登录态只在画面里有"),
    }}


class LoginHandoffCaptchaRequest(BaseModel):
    session_id: str = Field(min_length=8, max_length=64)
    selector: str = Field(default="", max_length=256)
    reload: bool = False
    url: str = Field(default="", max_length=2048)


@router.post("/tasks/{task_id}/login-handoff/captcha")
async def login_handoff_captcha(task_id: str,
                                request: LoginHandoffCaptchaRequest) -> dict[str, Any]:
    """自由 URL 模式取验证码图（对应 helper /captcha/grab）。

    之前前端"刷新验证码"走的是 adapter 模式的接口，没有 adapter_id 就报错
    （用户看到的满屏"adapter_id 必填"），验证码图永远加载不出来。
    """
    try:
        result = await captcha_helper.grab(
            request.session_id, task_id, selector=request.selector,
            reload=request.reload, url=request.url)
    except captcha_helper.SessionExpired as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except captcha_helper.HelperUnavailable as exc:
        raise HTTPException(status_code=503, detail=f"captcha helper unavailable: {exc}") from exc
    if not result.get("ok", True):
        # captcha_not_found / captcha_not_visible 都是"正常但没图"，用 200 返回让前端展示原因
        return {"code": 200, "message": "ok", "data": result}
    return {"code": 200, "message": "ok", "data": result}


@router.post("/tasks/{task_id}/login-handoff/refresh")
async def login_handoff_refresh(task_id: str,
                                request: LoginHandoffRefreshRequest) -> dict[str, Any]:
    """同一会话重新加载：失败后站点才下发验证码/多步字段，靠它才能看到新表单。"""
    try:
        probed = await captcha_helper.refresh(request.session_id, task_id,
                                              request.url, request.settle_ms)
    except captcha_helper.SessionExpired as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except captcha_helper.HelperUnavailable as exc:
        raise HTTPException(status_code=503, detail=f"captcha helper unavailable: {exc}") from exc
    if not probed.get("ok", True):
        raise HTTPException(status_code=422, detail=str(probed.get("reason") or "refresh failed"))

    from app.captcha import builder as captcha_builder

    enriched = await captcha_builder.enrich(probed)
    kind = enriched["captcha_kind"]
    payload = {
        "source": "url_probe", "refreshed": True,
        "url": probed.get("requested_url") or request.url,
        "final_url": probed.get("final_url"), "title": probed.get("title"),
        "tier": probed.get("tier"), "reasons": probed.get("reasons"),
        "roles": enriched["roles"], "fields": enriched["fields"],
        "analysis": enriched["analysis"], "submit": enriched["submit"],
        "csrf": probed.get("csrf"),
        "captcha": {**enriched["captcha"], "kind": kind},
        "session_id": request.session_id,
        "body_text_head": probed.get("body_text_head"),
    }
    client = TaskRuntimeClient()
    try:
        await client.transition(task_id, "waiting_captcha" if kind != "none" else "waiting_login",
                                actor="runtime", reason="login handoff refreshed")
    except Exception:  # noqa: BLE001
        pass
    await client.append_event(task_id, "auth_step", payload)
    return {"code": 200, "message": "ok", "data": payload}


@router.post("/tasks/{task_id}/login-handoff/answer")
async def login_handoff_answer(task_id: str,
                               request: LoginHandoffAnswerRequest) -> dict[str, Any]:
    """人填完后的回填：把值写进后台浏览器页面，可选提交。"""
    try:
        result = await captcha_helper.answer(
            request.session_id, task_id,
            value=request.value, selector=request.selector,
            fields=request.fields, submit=request.submit,
            submit_selector=request.submit_selector,
        )
    except captcha_helper.SessionExpired as exc:
        # 409 而不是 5xx：前端要能提示"会话过期，请重新探测"，Java 侧也会透传 detail
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except captcha_helper.HelperUnavailable as exc:
        text = str(exc)
        # helper 的 400/422 是"参数/页面结构问题"，不是服务不可用：
        # 原样返回 4xx，别让前端看到"AI 服务暂不可用"这种误导文案
        if "HTTP 400" in text or "HTTP 422" in text:
            raise HTTPException(status_code=422, detail=text) from exc
        raise HTTPException(status_code=503, detail=f"captcha helper unavailable: {text}") from exc
    payload = dict(result)
    payload["source"] = "url_probe"

    # 把"站点到底说了什么"提炼出来给人看（用户反复要求："有什么回显要说出来"）
    text = str(result.get("body_text_head") or "")
    site_message = _site_message(text)
    payload["site_message"] = site_message

    client = TaskRuntimeClient()
    await client.append_event(task_id, "auth_step", payload)

    if request.submit and result.get("ok"):
        # 判定"是否真的离开了登录页"。
        # 旧实现用 result["login_url"] 比较，但 helper 根本不返回这个字段 →
        # 永远判成"已离开" → 任务被放回 running → 前端 showAuth=false → 面板整个消失。
        url_after = str(result.get("url") or "")
        still_login = _looks_like_login_page(url_after, text, payload.get("captcha_kind"))
        payload["still_on_login_page"] = still_login
        if still_login:
            # 保持 waiting：把站点回显写进事件，前端可以立刻重试
            payload["outcome"] = "still_login"
            await client.append_event(task_id, "login_attempt", {
                "ok": False,
                "site_message": site_message,
                "url": url_after,
                "hint": "仍在登录页：账号/密码/验证码可能有误，或该站点需要二次验证",
            })
        else:
            payload["outcome"] = "left_login"
            try:
                await client.transition(task_id, "running", actor="runtime",
                                        reason="login handoff submitted")
            except Exception:  # noqa: BLE001
                pass
    return {"code": 200, "message": "ok", "data": payload}


@router.post("/tasks/{task_id}/login")
async def login(task_id: str, request: LocalLoginRequest) -> dict[str, Any]:
    client = TaskRuntimeClient()
    try:
        result = await local_login(
            request.username, request.password,
            request.captcha_id, request.captcha_code,
        )
    except Exception as exc:
        await client.append_event(task_id, "login_failed", {"error": str(exc)})
        raise HTTPException(status_code=401, detail=str(exc)) from exc

    evidence = await client.add_evidence(
        task_id, "session", "local:/api/auth/login",
        f"local login success: {result.get('username')}",
        {k: v for k, v in result.items() if k not in ("access_token", "refresh_token")},
    )
    await client.append_event(task_id, "local_login", {
        "username": result.get("username"),
        "evidence_id": evidence.get("id"),
    })
    await client.transition(task_id, "running", actor="runtime",
                            reason="local login resumed", metadata={"evidence_id": evidence.get("id")})
    return {"code": 200, "message": "ok", "data": {
        "username": result.get("username"),
        "evidence_id": evidence.get("id"),
        "must_change_password": result.get("must_change_password"),
    }}
