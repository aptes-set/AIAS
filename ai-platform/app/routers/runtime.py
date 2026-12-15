"""ReasoningRuntime API.

One explicit step is exposed first; a long-running loop belongs to the
worker/orchestrator layer, not to an unbounded HTTP request.
"""
from __future__ import annotations

import asyncio
import json
import queue
import time
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.broadcast import (
    DEFAULT_SSE_HEARTBEAT_SEC,
    DEFAULT_SSE_POLL_SEC,
    get_broadcaster,
)

from app.captcha import helper_client as captcha_helper
from app.llm import LLMClient
from app.runtime.client import TaskRuntimeClient
from app.runtime.engine_control import get_engine_control
from app.runtime.llm_config import (
    LLMConfigError,
    fetch_models,
    get_llm_config_manager,
)
from app.runtime.local_login import fetch_captcha, login as local_login
from app.runtime.prompt_registry import (
    PromptError,
    PromptNotFound,
    PromptValidationError,
    get_prompt_registry,
)
from app.runtime.reasoner import Reasoner
from app.runtime.runtime_settings import (
    RuntimeSettingsError,
    get_runtime_settings,
    redact_secrets,
)
from app.runtime import (graph_registry, rerun, task_assets, task_constraints,
                         task_control, task_goals, task_llm, task_views)
from app.runtime.service import ReasoningRuntime
from app.runtime.state_ops import backup_state, health_check
from app.providers.pool_control import (
    PoolControlError,
    pool_status,
    reset_pool_health,
)
from app.providers.retry_policy import get_retry_policy, reset_retry_stats
from app.runtime.task_orchestrator import (
    InvalidQueueMode,
    TaskLifecycleConflict,
    TaskNotFound,
    get_task_orchestrator,
    is_terminal_status,
)
from app.runtime.tool_router import ToolRouter

router = APIRouter(prefix="/api/v1/runtime", tags=["runtime"])


class RuntimeStepRequest(BaseModel):
    tool_name: str | None = None
    tool_args: dict[str, Any] = Field(default_factory=dict)
    user_intent: str = ""
    budget: dict[str, Any] = Field(default_factory=dict)
    read_only: bool = False
    max_risk: str = "high"


class RuntimeStateBackupRequest(BaseModel):
    output_dir: str = Field(..., min_length=1, max_length=1024)


@router.get("/state/health", summary="单机 runtime state 健康检查（SQLite integrity + JSON）")
async def runtime_state_health() -> dict[str, Any]:
    return health_check()


@router.post("/state/backup", summary="单机 runtime state 一致性备份（离线运维）")
async def runtime_state_backup(body: RuntimeStateBackupRequest) -> dict[str, Any]:
    try:
        return backup_state(body.output_dir)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=f"{type(exc).__name__}: {exc}") from exc


class LocalLoginRequest(BaseModel):
    username: str
    password: str
    captcha_id: str
    captcha_code: str


class WaitRequest(BaseModel):
    state: str
    payload: dict[str, Any] = Field(default_factory=dict)


class GoalCreateIn(BaseModel):
    text: str = Field(..., min_length=1, max_length=4096)
    status: str = Field("open", max_length=32)
    origin: str = Field("manual", max_length=32)


class GoalPatchIn(BaseModel):
    text: str | None = Field(None, min_length=1, max_length=4096)
    status: str | None = Field(None, max_length=32)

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
    # 2A/T3：提交后自动 refreshing 的等待时间（站点切换第二步常是前端异步渲染）
    settle_ms: int = Field(default=1500, ge=0, le=15000)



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


def _submission_succeeded(text: str) -> bool:
    """站点自己说"登录成功"了没有（失败提示优先，避免"登录成功"与"错误"混在一屏时误判）。"""
    low = " ".join(str(text or "").split()).lower()
    if not low:
        return False
    if any(hint in low for hint in _FAIL_HINTS):
        return False
    return any(hint in low for hint in _OK_HINTS)


class LoginHandoffRefreshRequest(BaseModel):
    session_id: str = Field(min_length=8, max_length=64)
    url: str = Field(default="", max_length=2048)
    settle_ms: int = Field(default=1500, ge=0, le=15000)
    # 2A/T3：默认真的重新加载（前端"重置本步"沿用旧语义）；
    # 提交后的自动探测传 false —— goto 会把多步表单打回第一步。
    reload: bool = True


def _event_payload(event: dict[str, Any]) -> dict[str, Any]:
    """后端可能把 payload 存成 JSON 字符串（真栈实测），两种形态都要认。"""
    raw = event.get("payload")
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except ValueError:
            return {}
    return {}


def _field_keys(payload: dict[str, Any] | None) -> list[str]:
    """一份 auth_step/refresh 结果里"当前这一步要填的字段"（排序去重）。"""
    payload = payload or {}
    keys: list[str] = []
    for item in payload.get("fields") or []:
        if isinstance(item, dict):
            key = str(item.get("key") or "").strip().lower()
            if key and key not in keys:
                keys.append(key)
    if not keys:
        for key in (payload.get("roles") or {}):
            text = str(key or "").strip().lower()
            if text and text not in keys:
                keys.append(text)
    return sorted(keys)


async def _last_step_state(client: TaskRuntimeClient, task_id: str,
                           session_id: str) -> dict[str, Any]:
    """从 task_event 里读这个会话的上一步（step / 字段集合 / URL）。

    为什么不用内存：容器重启后事件还在，而内存状态没了；而且"第几步"本来就是要
    留痕给人看的东西（step_advanced 事件要写 from_step/to_step）。
    """
    state: dict[str, Any] = {"step": 0, "field_keys": [], "url": ""}
    try:
        events = (await client.get_events(task_id, 0)).get("events") or []
    except Exception:  # noqa: BLE001 读不到事件就按"第一步"处理，不阻塞登录
        return state
    for event in events:
        if str(event.get("type") or "") not in ("auth_step", "step_advanced"):
            continue
        payload = _event_payload(event)
        if str(payload.get("session_id") or "") != session_id:
            continue
        step = payload.get("step") or payload.get("to_step")
        try:
            state["step"] = int(step or state["step"] or 0)
        except (TypeError, ValueError):
            pass
        if str(event.get("type")) == "auth_step":
            keys = _field_keys(payload)
            if keys:
                state["field_keys"] = keys
            state["url"] = str(payload.get("final_url") or payload.get("url") or state["url"])
        elif str(event.get("type")) == "step_advanced":
            keys = _field_keys({"fields": payload.get("new_fields") or []})
            if keys:
                state["field_keys"] = keys
            state["url"] = str(payload.get("url_to") or state["url"])
    return state


def _step_advance_check(previous: dict[str, Any], current: dict[str, Any],
                        *, field_change_is_advance: bool = True) -> dict[str, Any]:
    """判定"是否进入了新步骤"（任务书 §4 ③：URL 变化 或 字段集合变化）。

    `field_change_is_advance` 决定"字段集合变了"算不算前进，原因（实测）：
      · **提交之后**（answer → 自动探测）：字段一变就是真的换步骤了，必须算；
      · **"重置本步"**（前端 reload=true 重新加载同一 URL）：多步站点会被打回第一步，
        字段从 5 个变回 2 个 —— 这时字段集合同样变了，但它不是"进入下一步"，
        记成 step_advanced 会让日志和面板骗人。所以 reload 的刷新只认 URL 变化。
    """
    prev_keys = [str(item) for item in (previous.get("field_keys") or [])]
    curr_keys = [str(item) for item in (current.get("field_keys") or [])]
    prev_url = str(previous.get("url") or "")
    curr_url = str(current.get("url") or "")
    url_changed = bool(prev_url and curr_url and prev_url != curr_url)
    fields_changed = set(prev_keys) != set(curr_keys)
    new_fields = [item for item in curr_keys if item not in prev_keys]
    forward = field_change_is_advance and fields_changed
    return {
        "advanced": bool(url_changed or forward),
        "url_changed": url_changed,
        "fields_changed": fields_changed,
        "new_fields": new_fields,
        "previous_field_keys": prev_keys,
        "current_field_keys": curr_keys,
    }


class LoginHandoffScreenRequest(BaseModel):
    url: str = Field(min_length=8, max_length=2048)
    # 2A/T4：多会话 —— label 决定 sessionId（screen-login-<label>）与独立 storage_state
    label: str = Field(default="", max_length=32)
    create: bool = False


@router.post("/tasks/{task_id}/login-handoff/screen")
async def login_handoff_screen(task_id: str,
                              request: LoginHandoffScreenRequest) -> dict[str, Any]:
    """在有头浏览器里打开真实页面（noVNC 看得到的那个窗口）。"""
    try:
        data = await captcha_helper.screen_show(request.url, request.label, request.create)
    except captcha_helper.SessionExpired as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except captcha_helper.HelperUnavailable as exc:
        text = str(exc)
        if "HTTP 409" in text:
            # label 重复 / 超过上限：这是用户可纠正的冲突，不是"服务不可用"
            raise HTTPException(status_code=409, detail=text) from exc
        raise HTTPException(status_code=503, detail=f"helper unreachable: {text}") from exc
    try:
        await TaskRuntimeClient().append_event(task_id, "screen_opened", {
            "url": request.url, "label": data.get("label") or request.label or "primary",
            "session_id": data.get("session_id"),
            "ok": bool(data.get("ok")),
            "title": data.get("title"), "reason": str(data.get("reason") or "")[:200],
            "labels": data.get("labels"),
        })
    except Exception:  # noqa: BLE001
        pass
    return {"code": 200, "message": "ok", "data": data}


class ScreenLabelRequest(BaseModel):
    label: str = Field(default="", max_length=32)


@router.post("/tasks/{task_id}/login-handoff/screen/close")
async def login_handoff_screen_close(task_id: str,
                                     request: ScreenLabelRequest | None = None) -> dict[str, Any]:
    """删除一个画面会话（2A/T4）：释放 context + 删除该 label 的 storage_state。"""
    body = request or ScreenLabelRequest()
    label = (body.label or "primary").strip().lower()
    try:
        data = await captcha_helper.screen_close(label)
    except captcha_helper.SessionExpired as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except captcha_helper.HelperUnavailable as exc:
        raise HTTPException(status_code=503, detail=f"helper unreachable: {exc}") from exc
    try:
        await TaskRuntimeClient().append_event(task_id, "screen_closed", {
            "label": label, "closed": data.get("closed"),
            "storage_removed": data.get("storage_removed"),
            "storage_state": data.get("storage_state"),
            "labels": data.get("labels"),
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
    # 2A/T4：多会话 label（默认 primary）→ sessionId = screen-login-<label>
    label: str = Field(default="", max_length=32)


def _screen_session_key(label: str) -> str:
    """画面会话的键：默认 label 也带后缀（sessionId 一律 screen-login-<label>）。"""
    text = (label or "primary").strip().lower() or "primary"
    return f"screen-login-{text}"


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
    screen_label = (body.label or "primary").strip().lower() or "primary"
    session_key = _screen_session_key(screen_label)
    try:
        if body.session_id:
            # 人在探测会话里完成（页面表单/answer 路径）：从该会话取 cookie。
            # 跨任务仍由 helper 的 _session 拦（403），等价于画面路径。
            source = "session"
            data = await captcha_helper.status(body.session_id, task_id)
        else:
            data = await captcha_helper.screen_cookies(screen_label, True, body.url)
    except captcha_helper.SessionExpired as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except captcha_helper.HelperUnavailable as exc:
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
        {"sessionId": session_key, "label": session_key, "roleTag": "user",
         "cookies": cookies, "ttlSeconds": 28800},
        user_id=user_id, task_id=task_id)
    auth_session_id = str(created.get("auth_session_id") or "")

    # N-23：后端不再信任调用方声明的 user_id。归属不一致时后端返回 400，
    # 这里必须把 400 原样透出（不静默重试、不假装已落库），否则用户看到"登录完成"
    # 但登录态其实一行都没写。
    session_error = str(created.get("auth_session_error") or "")
    if session_error.startswith("HTTP 400"):
        await client.append_event(task_id, "login_finish_failed", {
            "reason": "auth_session_owner_mismatch",
            "backend_error": session_error[:300],
            "user_id": user_id,
        })
        raise HTTPException(
            status_code=400,
            detail=("登录态落库被拒绝：X-User-Id 与任务归属不一致（auth_session 未写入）。"
                    f"后端原文：{session_error}"),
        )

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
        "label": screen_label, "session_key": session_key,
    })
    return {"code": 200, "message": "ok", "data": {
        **data, "cookie_count": len(cookies), "stored": bool(auth_session_id),
        "auth_session_id": auth_session_id, "resumed": resumed, "cookie_source": source,
        "label": screen_label, "session_key": session_key,
        "note": ("登录态已落库，任务已回到 running 继续扫描" if resumed
                 else "登录态已落库，但任务状态没有切回 running（看 login_finish_resume_failed 事件）"),
    }}


@router.post("/tasks/{task_id}/login-handoff/screen/cookies")
async def login_handoff_screen_cookies(task_id: str,
                                       request: dict[str, Any] | None = None) -> dict[str, Any]:
    """把真实画面里已登录的 cookie 落成 auth_session，让扫描真的带上登录态。

    用户问"抓到这些数据有啥用、AI 有没有同步登录态"——之前确实只把名字打出来看了。
    这里补上真正的闭环：cookie → backend auth_session（AES 密文）→ 后续工具可用。
    2A/T4：带 label 时只取该 label 的 context，sessionId = screen-login-<label>。
    """
    import uuid as _uuid

    body = request or {}
    label = str(body.get("label") or "primary").strip().lower() or "primary"
    screen_key = _screen_session_key(label)
    try:
        data = await captcha_helper.screen_cookies(label, True, str(body.get("url") or ""))
    except captcha_helper.SessionExpired as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except captcha_helper.HelperUnavailable as exc:
        raise HTTPException(status_code=503, detail=f"helper unreachable: {exc}") from exc

    cookies = {c.get("name"): c.get("value") for c in (data.get("cookies") or [])
               if c.get("name") and c.get("value")}
    if not cookies:
        return {"code": 200, "message": "ok",
                "data": {**data, "stored": False, "label": label,
                         "reason": "画面里没有可用的 cookie（先在画面里完成登录）"}}

    # 复用 P7 的落库通道：backend auth_session（AES-256-GCM 密文，带 task_id/expires_at）
    payload = {
        "id": str(_uuid.uuid5(_uuid.NAMESPACE_URL,
                             f"aias://task/{task_id}/session/{screen_key}")),
        "label": screen_key,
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
                "label": label, "session_key": screen_key,
                "reusable_by_tools": True,
            })
        except Exception:  # noqa: BLE001
            pass

    return {"code": 200, "message": "ok", "data": {
        **data, "stored": stored, "auth_session_id": auth_session_id,
        "cookie_count": len(cookies), "store_error": store_error,
        "label": label, "session_key": screen_key,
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
                                              request.url, request.settle_ms,
                                              reload=request.reload)
    except captcha_helper.SessionExpired as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except captcha_helper.HelperUnavailable as exc:
        raise HTTPException(status_code=503, detail=f"captcha helper unavailable: {exc}") from exc
    if not probed.get("ok", True):
        raise HTTPException(status_code=422, detail=str(probed.get("reason") or "refresh failed"))

    from app.captcha import builder as captcha_builder

    enriched = await captcha_builder.enrich(probed)
    kind = enriched["captcha_kind"]
    client = TaskRuntimeClient()
    previous = await _last_step_state(client, task_id, request.session_id)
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
    advance = _step_advance_check(previous, {
        "field_keys": _field_keys(payload),
        "url": str(payload.get("final_url") or payload.get("url") or ""),
    }, field_change_is_advance=not request.reload)
    step = int(previous.get("step") or 0) or 1
    if advance["advanced"]:
        step += 1
    payload["step"] = step
    payload["step_advanced"] = bool(advance["advanced"])
    payload["from_step"] = int(previous.get("step") or 0) or None
    try:
        await client.transition(task_id, "waiting_captcha" if kind != "none" else "waiting_login",
                                actor="runtime", reason="login handoff refreshed")
    except Exception:  # noqa: BLE001
        pass
    await client.append_event(task_id, "auth_step", payload)
    if advance["advanced"]:
        # 2A/T3：进入新步骤要留痕（前端据此重建表单，报告据此说明"自动发现第二步"）
        await client.append_event(task_id, "step_advanced", {
            "session_id": request.session_id,
            "from_step": payload["from_step"],
            "to_step": step,
            "new_fields": advance["new_fields"],
            "previous_field_keys": advance["previous_field_keys"],
            "current_field_keys": advance["current_field_keys"],
            "url_from": str(previous.get("url") or ""),
            "url_to": str(payload.get("final_url") or payload.get("url") or ""),
            "url_changed": advance["url_changed"],
            "fields_changed": advance["fields_changed"],
        })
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
    # 2A/T3：head + tail —— 成功文案常在页面底部（auth-lab 的 #out），只取 head 会漏。
    text = " ".join(part for part in (
        str(result.get("body_text_head") or ""),
        str(result.get("body_text_tail") or ""),
    ) if part)
    site_message = _site_message(text)
    payload["site_message"] = site_message

    client = TaskRuntimeClient()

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
            # 2A/T3：提交后**在同一会话里自动刷新一次** —— 第二步字段（邮箱码/图形码/安全问题）
            # 只有刷新后才看得见。这一步是"人点提交 → 面板自己长出下一步"，不是人工点刷新。
            refreshed = await _refresh_after_submit(
                client, task_id, request.session_id, url_after or request.url,
                settle_ms=request.settle_ms or 1500)
            if refreshed:
                payload.update(refreshed)
            # 站点已经说"登录成功"（只是 URL 还挂在 /login）：这时不该让人再点一次提交，
            # 而是把登录态落库并让任务回 running（finish 由前端/调用方紧接着调用）。
            if _submission_succeeded(text):
                payload["outcome"] = "login_succeeded"
                payload["hint"] = "站点已确认登录成功；落库登录态后任务回 running"
            await client.append_event(task_id, "login_attempt", {
                "ok": False,
                "site_message": site_message,
                "url": url_after,
                "step": payload.get("step"),
                "step_advanced": payload.get("step_advanced"),
                "outcome": payload["outcome"],
                "hint": "仍在登录页：账号/密码/验证码可能有误，或该站点需要二次验证",
            })
        else:
            payload["outcome"] = "left_login"
            try:
                await client.transition(task_id, "running", actor="runtime",
                                        reason="login handoff submitted")
            except Exception:  # noqa: BLE001
                pass
    await client.append_event(task_id, "auth_step", payload)
    return {"code": 200, "message": "ok", "data": payload}


async def _refresh_after_submit(client: TaskRuntimeClient, task_id: str, session_id: str,
                                url: str, *, settle_ms: int = 1500) -> dict[str, Any]:
    """提交后的同会话自动刷新 + 步骤判定（任务书 §4 ①②③）。

    刷新失败不改变提交结果：返回空 dict，调用方保留原 payload（"保持原状"）。
    """
    try:
        probed = await captcha_helper.refresh(session_id, task_id, url, settle_ms, reload=False)
    except Exception:  # noqa: BLE001 刷新是增强，不是提交的一部分
        return {}
    if not probed.get("ok", True):
        return {}
    from app.captcha import builder as captcha_builder

    enriched = await captcha_builder.enrich(probed)
    kind = enriched["captcha_kind"]
    previous = await _last_step_state(client, task_id, session_id)
    current = {
        "field_keys": _field_keys({"fields": enriched["fields"], "roles": enriched["roles"]}),
        "url": str(probed.get("final_url") or url or ""),
    }
    advance = _step_advance_check(previous, current)
    step = int(previous.get("step") or 0) or 1
    if advance["advanced"]:
        step += 1
    out: dict[str, Any] = {
        "refreshed": True,
        "fields": enriched["fields"],
        "roles": enriched["roles"],
        "analysis": enriched["analysis"],
        "submit": enriched["submit"],
        "captcha": {**enriched["captcha"], "kind": kind},
        "final_url": probed.get("final_url"),
        "title": probed.get("title"),
        "step": step,
        "step_advanced": bool(advance["advanced"]),
        "from_step": int(previous.get("step") or 0) or None,
        "current_field_keys": current["field_keys"],
        "new_fields": advance["new_fields"],
        "body_text_head": probed.get("body_text_head") or "",
    }
    if advance["advanced"]:
        # ② 事件 step_advanced {from_step, to_step, new_fields}
        await client.append_event(task_id, "step_advanced", {
            "session_id": session_id,
            "from_step": out["from_step"],
            "to_step": step,
            "new_fields": advance["new_fields"],
            "previous_field_keys": advance["previous_field_keys"],
            "current_field_keys": advance["current_field_keys"],
            "url_from": str(previous.get("url") or ""),
            "url_to": current["url"],
            "url_changed": advance["url_changed"],
            "fields_changed": advance["fields_changed"],
            "source": "answer_submit",
        })
        try:
            await client.transition(
                task_id, "waiting_captcha" if kind != "none" else "waiting_login",
                actor="runtime", reason="login step advanced")
        except Exception:  # noqa: BLE001
            pass
    return out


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


# =====================================================================
# A2 接线：任务模板 / 分类 / 元数据（追加式，既有端点行为不变）
#
# 任务创建的新 HTTP 入口是 POST /api/v1/runtime/tasks：template_id /
# category_id / metadata 三个字段全可选，一个都不传时等价于「直接建任务」，
# 走的是同一条 TaskRegistry 落库路径（app.taskmeta.task_service 的默认工厂）。
# 同一行 router 顺带把 taskmeta 的 CRUD 挂出去，main.py 不需要改。
# =====================================================================
from app.routers.taskmeta_api import http_status_for, router as _taskmeta_router
from app.taskmeta import task_service as _task_service
from app.taskmeta.task_categories import CategoryError
from app.taskmeta.task_metadata import MetadataError
from app.taskmeta.task_service import ServiceError
from app.taskmeta.task_templates import TemplateError

router.include_router(_taskmeta_router)

#: taskmeta 的异常族：全部带稳定 code，HTTP 状态码由 taskmeta_api 统一映射。
_TASK_META_ERRORS = (TemplateError, CategoryError, MetadataError, ServiceError)


class TaskCreateRequest(BaseModel):
    """任务创建入参。``template_id`` 为空时不渲染模板，走原样创建路径。"""

    url: str = Field(min_length=1, max_length=2048)
    hint: str = ""
    mode: str = "auto"
    user_id: int = 0
    name: str = ""
    template_id: str | None = None
    category_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    params: dict[str, Any] = Field(default_factory=dict)


@router.post("/tasks", status_code=201)
def create_task(body: TaskCreateRequest) -> dict[str, Any]:
    """建任务：模板渲染 → 分类挂载 → 元数据合并 → 交给 TaskRegistry 落任务。"""
    service = _task_service.get_service()
    try:
        if body.template_id:
            result = service.create_task_from_template(
                body.template_id, body.params, category_id=body.category_id,
                metadata=body.metadata, name=body.name, user_id=body.user_id,
                url=body.url, hint=body.hint, mode=body.mode)
        else:
            result = service.create_task(
                name=body.name, category_id=body.category_id,
                metadata=body.metadata, user_id=body.user_id, url=body.url,
                hint=body.hint, mode=body.mode)
    except _TASK_META_ERRORS as exc:
        raise HTTPException(status_code=http_status_for(exc),
                            detail=exc.to_dict()) from exc
    return result.to_dict()


# ---------------------------------------------------------------- A1-02 任务控制面
async def _ensure_control_record(task_id: str):
    """控制路由先读编排器；未同步过则从 backend 取一次任务视图再写记录。"""
    orchestrator = get_task_orchestrator()
    record = orchestrator.get(task_id)
    if record is not None:
        return record
    try:
        view = await TaskRuntimeClient().get_task(task_id)
    except Exception as exc:  # noqa: BLE001 - backend 找不到/不可用都按 404 任务控制面
        raise HTTPException(status_code=404, detail=f"task {task_id} not found") from exc
    try:
        return orchestrator.sync_view(view)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"bad task view: {exc}") from exc


@router.get("/tasks/control")
async def list_task_control() -> dict[str, Any]:
    """列出 worker 侧任务控制记录（暂停/排队/终态/deadline）。"""
    orchestrator = get_task_orchestrator()
    return {
        "tasks": [record.to_dict() for record in orchestrator.list_tasks()],
        "active": getattr(orchestrator.active_task(), "task_id", None),
        "concurrency": dict(zip(("enabled", "limit"), orchestrator.concurrency_limit())),
    }


@router.get("/tasks/control/{task_id}")
async def get_task_control(task_id: str) -> dict[str, Any]:
    record = await _ensure_control_record(task_id)
    return {"task": record.to_dict(), "engine": get_engine_control().snapshot(task_id)}


@router.post("/tasks/control/{task_id}/pause")
async def pause_task_control(task_id: str) -> dict[str, Any]:
    """暂停任务：编排器清排队位，引擎控制面安装暂停/取消屏障。"""
    record = await _ensure_control_record(task_id)
    if not record.paused:
        try:
            record = get_task_orchestrator().apply_pause(task_id)
        except TaskNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except TaskLifecycleConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    get_engine_control().pause(task_id)
    return {"ok": True, "task": record.to_dict()}


@router.post("/tasks/control/{task_id}/resume")
async def resume_task_control(task_id: str) -> dict[str, Any]:
    """恢复任务：解除暂停；删除屏障仍在时由引擎控制面拒绝放行（409）。"""
    record = await _ensure_control_record(task_id)
    if is_terminal_status(record.status):
        raise HTTPException(status_code=409, detail=f"task {task_id} is terminal")
    try:
        record = get_task_orchestrator().set_paused(task_id, False)
    except TaskNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    get_engine_control().resume(task_id)
    return {"ok": True, "task": record.to_dict()}


@router.post("/tasks/control/{task_id}/enqueue")
async def enqueue_task_control(task_id: str, mode: str = "resume") -> dict[str, Any]:
    """把任务挂进 FIFO 等待队列（``bootstrap`` / ``resume``）。"""
    record = await _ensure_control_record(task_id)
    if is_terminal_status(record.status):
        raise HTTPException(status_code=409, detail=f"task {task_id} is terminal")
    try:
        record = get_task_orchestrator().enqueue_task(task_id, mode)
    except InvalidQueueMode as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except TaskNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"ok": True, "task": record.to_dict()}


@router.post("/tasks/control/{task_id}/dequeue")
async def dequeue_task_control(task_id: str) -> dict[str, Any]:
    record = await _ensure_control_record(task_id)
    try:
        record = get_task_orchestrator().dequeue_task(task_id)
    except TaskNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"ok": True, "task": record.to_dict()}


# ---------------------------------------------------------------- A2-02 批量控制 / LLM 故障转移
class BatchControlRequest(BaseModel):
    ids: list[str] = Field(default_factory=list, max_length=task_control.MAX_BATCH_IDS)


class LLMFailoverRequest(BaseModel):
    profile_id: int
    reason: str = Field(min_length=1, max_length=1000)
    mode: str = "automatic"


@router.post("/tasks/batch-control/pause")
async def batch_pause_tasks(request: BatchControlRequest) -> dict[str, Any]:
    try:
        task_control.normalize_batch_task_ids(request.ids)
        return task_control.batch_pause(get_task_orchestrator(), request.ids)
    except task_control.BatchControlError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/tasks/batch-control/resume")
async def batch_resume_tasks(request: BatchControlRequest) -> dict[str, Any]:
    try:
        task_control.normalize_batch_task_ids(request.ids)
        return task_control.batch_resume(get_task_orchestrator(), request.ids)
    except task_control.BatchControlError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/tasks/{task_id}/llm-failover")
async def task_llm_failover(task_id: str, request: LLMFailoverRequest) -> dict[str, Any]:
    try:
        audit = task_llm.advance_task_llm_failover(
            get_task_orchestrator(), task_id, request.profile_id, request.reason,
            mode=request.mode)
    except TaskNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except task_llm.NonQuotaFailoverError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (ValueError, task_llm.TaskLLMError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"audit": audit.to_dict()}


# ---------------------------------------------------------------- A9-04 任务操作约束
class ConstraintCreateRequest(BaseModel):
    text: str = Field(min_length=1, max_length=task_constraints.MAX_CONSTRAINT_TEXT)
    kind: str = "deny"


class ConstraintUpdateRequest(BaseModel):
    text: str = Field(min_length=1, max_length=task_constraints.MAX_CONSTRAINT_TEXT)
    kind: str = "deny"


def _constraint_http_error(exc: task_constraints.ConstraintError) -> HTTPException:
    status = 404 if isinstance(exc, task_constraints.ConstraintNotFound) else 400
    return HTTPException(status_code=status,
                         detail={"code": exc.code, "message": str(exc)})


@router.get("/tasks/{task_id}/constraints")
async def list_task_constraints(task_id: str) -> dict[str, Any]:
    await _ensure_control_record(task_id)
    manager = get_runtime_settings()
    return {
        "constraints": task_constraints.get_task_constraint_store().list_constraints(task_id),
        "injection": {
            "planner": manager.get_bool("constraints_inject_planner", True),
            "worker": manager.get_bool("constraints_inject_worker", True),
        },
    }


@router.post("/tasks/{task_id}/constraints", status_code=201)
async def add_task_constraint(task_id: str, request: ConstraintCreateRequest) -> dict[str, Any]:
    await _ensure_control_record(task_id)
    try:
        constraint = task_constraints.get_task_constraint_store().add_constraint(
            task_id, request.kind, request.text, origin="human")
    except task_constraints.ConstraintError as exc:
        raise _constraint_http_error(exc) from exc
    return {"constraint": constraint}


@router.put("/tasks/{task_id}/constraints/{constraint_id}")
async def edit_task_constraint(task_id: str, constraint_id: int,
                               request: ConstraintUpdateRequest) -> dict[str, Any]:
    await _ensure_control_record(task_id)
    try:
        constraint = task_constraints.get_task_constraint_store().update_constraint(
            task_id, constraint_id, request.kind, request.text)
    except task_constraints.ConstraintError as exc:
        raise _constraint_http_error(exc) from exc
    return {"constraint": constraint}


@router.delete("/tasks/{task_id}/constraints/{constraint_id}")
async def delete_task_constraint(task_id: str, constraint_id: int) -> dict[str, Any]:
    await _ensure_control_record(task_id)
    try:
        task_constraints.get_task_constraint_store().delete_constraint(task_id, constraint_id)
    except task_constraints.ConstraintError as exc:
        raise _constraint_http_error(exc) from exc
    return {"ok": True}


# ---------------------------------------------------------------- A1-07 任务覆盖度 / scope
class TaskScopeCreateRequest(BaseModel):
    kind: str = Field(min_length=1, max_length=32)
    value: str = Field(min_length=1, max_length=task_views.MAX_SCOPE_VALUE)
    reason: str = Field(default="", max_length=task_views.MAX_SCOPE_REASON)


@router.get("/tasks/{task_id}/coverage")
async def get_task_coverage(task_id: str) -> dict[str, Any]:
    await _ensure_control_record(task_id)
    return task_views.task_coverage(task_id)


@router.get("/tasks/{task_id}/coverage-graph")
async def get_task_coverage_graph(task_id: str) -> dict[str, Any]:
    await _ensure_control_record(task_id)
    return task_views.coverage_graph(task_id)


class AssetAttachIn(BaseModel):
    asset_ids: list[int] = Field(default_factory=list)


@router.post("/tasks/{task_id}/assets")
async def attach_task_assets(task_id: str, body: AssetAttachIn) -> dict[str, Any]:
    try:
        ids = task_assets.get_task_asset_store().attach(task_id, body.asset_ids)
    except task_assets.TaskAssetError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"task_id": task_id, "asset_ids": ids, "count": len(ids)}


@router.delete("/tasks/{task_id}/assets/{asset_id}")
async def detach_task_asset(task_id: str, asset_id: int) -> dict[str, Any]:
    try:
        removed = task_assets.get_task_asset_store().detach(task_id, asset_id)
    except task_assets.TaskAssetError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not removed:
        raise HTTPException(status_code=404,
                            detail=f"asset {asset_id} not bound to task {task_id}")
    return {"task_id": task_id, "deleted": asset_id, "ok": True}


@router.get("/tasks/{task_id}/goals")
async def list_task_goals(task_id: str) -> dict[str, Any]:
    try:
        rows = task_goals.get_task_goal_store().list_goals(task_id)
    except task_goals.GoalError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"task_id": task_id, "goals": [g.to_dict() for g in rows],
            "count": len(rows)}


@router.post("/tasks/{task_id}/goals", status_code=201)
async def create_task_goal(task_id: str, body: GoalCreateIn) -> dict[str, Any]:
    try:
        goal = task_goals.get_task_goal_store().add_goal(
            task_id, body.text, status=body.status, origin=body.origin)
    except task_goals.GoalError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return goal.to_dict()


@router.patch("/tasks/{task_id}/goals/{goal_id}")
async def patch_task_goal(task_id: str, goal_id: int, body: GoalPatchIn) -> dict[str, Any]:
    try:
        goal = task_goals.get_task_goal_store().update_goal(
            task_id, goal_id, text=body.text, status=body.status)
    except task_goals.GoalNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except task_goals.GoalError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return goal.to_dict()


@router.delete("/tasks/{task_id}/goals/{goal_id}")
async def delete_task_goal(task_id: str, goal_id: int) -> dict[str, Any]:
    try:
        removed = task_goals.get_task_goal_store().delete_goal(task_id, goal_id)
    except task_goals.GoalError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not removed:
        raise HTTPException(status_code=404, detail=f"goal {goal_id} not found")
    return {"deleted": goal_id, "ok": True}


@router.get("/tasks/{task_id}/assets")
async def get_task_assets(task_id: str) -> dict[str, Any]:
    await _ensure_control_record(task_id)
    return task_views.list_task_assets(task_id)


@router.get("/tasks/{task_id}/scope")
async def list_task_scope(task_id: str) -> dict[str, Any]:
    await _ensure_control_record(task_id)
    return {"scope": task_views.get_task_scope_store().list_scope(task_id)}


@router.post("/tasks/{task_id}/scope", status_code=201)
async def add_task_scope(task_id: str, request: TaskScopeCreateRequest) -> dict[str, Any]:
    await _ensure_control_record(task_id)
    try:
        row = task_views.get_task_scope_store().add_scope(
            task_id, request.kind, request.value, request.reason)
    except task_views.ScopeError as exc:
        raise HTTPException(status_code=400, detail={"code": exc.code, "message": str(exc)}) from exc
    return {"scope": row}


@router.delete("/tasks/{task_id}/scope/{scope_id}")
async def delete_task_scope(task_id: str, scope_id: int) -> dict[str, Any]:
    await _ensure_control_record(task_id)
    try:
        task_views.get_task_scope_store().delete_scope(task_id, scope_id)
    except task_views.ScopeNotFound as exc:
        raise HTTPException(status_code=404,
                            detail={"code": exc.code, "message": str(exc)}) from exc
    except task_views.ScopeError as exc:
        raise HTTPException(status_code=400, detail={"code": exc.code, "message": str(exc)}) from exc
    return {"ok": True}


# ---------------------------------------------------------------- A1-08 意图重跑 / 资产关联
class RerunRequest(BaseModel):
    reason: str = Field(default="manual_rerun", max_length=500)


def _rerun_http_error(exc: rerun.RerunError) -> HTTPException:
    if isinstance(exc, rerun.RerunNotFound):
        status = 404
    elif isinstance(exc, rerun.RerunConflict):
        status = 409
    else:
        status = 400
    return HTTPException(status_code=status,
                         detail={"code": exc.code, "message": str(exc)})


@router.post("/tasks/{task_id}/intents/{intent_id}/rerun")
async def rerun_task_intent(task_id: str, intent_id: int,
                            request: RerunRequest | None = None) -> dict[str, Any]:
    await _ensure_control_record(task_id)
    try:
        return rerun.rerun_intent(get_task_orchestrator(), task_id, intent_id,
                                  reason=(request.reason if request else "manual_rerun"))
    except rerun.RerunError as exc:
        raise _rerun_http_error(exc) from exc


@router.post("/tasks/{task_id}/intents/rerun-blocked")
async def rerun_task_blocked(task_id: str,
                             request: RerunRequest | None = None) -> dict[str, Any]:
    await _ensure_control_record(task_id)
    try:
        return rerun.rerun_blocked(
            get_task_orchestrator(), task_id,
            reason=(request.reason if request else "manual_rerun_blocked"))
    except rerun.RerunError as exc:
        raise _rerun_http_error(exc) from exc


@router.get("/tasks/{task_id}/asset-refs")
async def task_asset_refs(task_id: str, asset_id: int = Query(..., gt=0)) -> dict[str, Any]:
    await _ensure_control_record(task_id)
    try:
        return rerun.asset_refs(task_id, asset_id)
    except rerun.RerunError as exc:
        raise _rerun_http_error(exc) from exc


# ---------------------------------------------------------------- A1-09 任务 LLM 链 / frontier
class TaskLLMProfilesRequest(BaseModel):
    llm_profile_ids: list[int] = Field(default_factory=list)
    active_llm_profile_id: int | None = None


@router.put("/tasks/{task_id}/llm-profiles")
async def put_task_llm_profiles(task_id: str,
                                request: TaskLLMProfilesRequest) -> dict[str, Any]:
    await _ensure_control_record(task_id)
    try:
        return task_llm.update_task_llm_profiles(
            get_task_orchestrator(), task_id, request.llm_profile_ids,
            request.active_llm_profile_id)
    except TaskNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (task_llm.TaskLLMError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/tasks/{task_id}/frontier")
async def get_task_frontier(task_id: str, limit: int = Query(20, ge=1, le=500)) -> dict[str, Any]:
    await _ensure_control_record(task_id)
    graph = graph_registry.get_graph(task_id)
    if graph is None:
        raise HTTPException(status_code=404,
                            detail=f"exploration graph for task {task_id} is not registered")
    nodes = graph.frontier(limit=limit)
    return {"task_id": str(task_id), "limit": limit, "frontier": [
        {
            "id": int(n.id), "summary": n.summary(), "priority": n.priority,
            "origin": n.origin, "state": n.state.value, "anchors": list(n.anchors),
        }
        for n in nodes
    ]}


# ---------------------------------------------------------------- A1-10 运行时 LLM 配置 / 模型列表
class RuntimeLLMConfigRequest(BaseModel):
    provider: str = Field(min_length=1, max_length=80)
    model: str = Field(min_length=1, max_length=120)
    base_url: str = Field(default="", max_length=2048)
    api_key: str = Field(default="", max_length=4096)
    proxy: str = Field(default="", max_length=2048)
    rate_per_second: float = 0.0
    rate_per_minute: float = 0.0
    context_window_k: int = 0
    thinking_type: str = Field(default="", max_length=64)
    reasoning_effort: str = Field(default="", max_length=64)


@router.get("/llm")
async def get_runtime_llm_config() -> dict[str, Any]:
    return get_llm_config_manager().view()


@router.put("/llm")
async def set_runtime_llm_config(request: RuntimeLLMConfigRequest) -> dict[str, Any]:
    manager = get_llm_config_manager()
    try:
        view = manager.set_config(
            provider=request.provider, model=request.model, base_url=request.base_url,
            api_key=request.api_key, proxy=request.proxy,
            rate_per_second=request.rate_per_second,
            rate_per_minute=request.rate_per_minute,
            context_window_k=request.context_window_k,
            thinking_type=request.thinking_type,
            reasoning_effort=request.reasoning_effort)
    except LLMConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    # 当前进程里能看到的 LLMClient 在下一轮 task 开始前自行刷新（worker hook）；
    # 这里不遍历全局 client 列表，避免偷偷改到一次正在进行的请求。
    return view


@router.get("/llm-retry-policy")
async def get_llm_retry_policy() -> dict[str, Any]:
    return get_retry_policy().describe()


@router.post("/llm-retry-policy/reset")
async def reset_llm_retry_stats() -> dict[str, Any]:
    reset_retry_stats()
    return {"ok": True, "stats": get_retry_policy().describe()["stats"]}


@router.get("/models")
async def list_runtime_models() -> dict[str, Any]:
    """按运行时 LLM 配置拉模型列表；未配置时返回 ok=false（HTTP 仍 200，与 ARTEX 一致）。"""
    return await fetch_models()


# ---------------------------------------------------------------- A1-03 prompt 版本管理
class PromptSaveRequest(BaseModel):
    template: str = ""
    note: str = ""


class PromptPreviewRequest(BaseModel):
    template: str | None = None
    sample: dict[str, str] = Field(default_factory=dict)


class WrapupSaveRequest(BaseModel):
    prompt: str = ""
    max_turns: int | None = None


def _prompt_http_error(exc: PromptError) -> HTTPException:
    status = 404 if isinstance(exc, PromptNotFound) else 400
    return HTTPException(status_code=status, detail=str(exc))


def _require_prompt_agent(agent_key: str):
    registry = get_prompt_registry()
    if not registry.has_agent(agent_key):
        raise HTTPException(status_code=404, detail=f"unknown prompt agent: {agent_key}")
    return registry


@router.get("/prompts")
async def list_prompts() -> dict[str, Any]:
    registry = get_prompt_registry()
    return {"agents": registry.list_agents(), "global_variables": [
        v.to_dict() for v in registry.prompt_vars(next(iter(registry.agent_keys()), ""))
    ] if registry.agent_keys() else []}


@router.get("/prompts/{agent_key}")
async def get_prompt(agent_key: str) -> dict[str, Any]:
    registry = _require_prompt_agent(agent_key)
    return registry.get_agent_snapshot(agent_key)


@router.put("/prompts/{agent_key}")
async def save_prompt(agent_key: str, request: PromptSaveRequest) -> dict[str, Any]:
    registry = _require_prompt_agent(agent_key)
    try:
        version = registry.save_prompt(agent_key, request.template, note=request.note)
    except PromptError as exc:
        raise _prompt_http_error(exc) from exc
    return {"version": version, **registry.get_agent_snapshot(agent_key)}


@router.post("/prompts/{agent_key}/reset")
async def reset_prompt(agent_key: str) -> dict[str, Any]:
    registry = _require_prompt_agent(agent_key)
    try:
        version = registry.reset_prompt(agent_key)
    except PromptError as exc:
        raise _prompt_http_error(exc) from exc
    return {"version": version, **registry.get_agent_snapshot(agent_key)}


@router.post("/prompts/{agent_key}/preview")
async def preview_prompt(agent_key: str, request: PromptPreviewRequest) -> dict[str, Any]:
    registry = _require_prompt_agent(agent_key)
    return registry.preview(agent_key, request.template, request.sample)


@router.put("/prompts/{agent_key}/wrapup")
async def save_prompt_wrapup(agent_key: str, request: WrapupSaveRequest) -> dict[str, Any]:
    registry = _require_prompt_agent(agent_key)
    try:
        view = registry.save_wrapup(agent_key, request.prompt, request.max_turns)
    except (PromptError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "wrapup": view}


@router.post("/prompts/{agent_key}/wrapup/reset")
async def reset_prompt_wrapup(agent_key: str) -> dict[str, Any]:
    registry = _require_prompt_agent(agent_key)
    return {"ok": True, "wrapup": registry.reset_wrapup(agent_key)}


@router.put("/prompts/{agent_key}/task-timeout-wrapup")
async def save_task_timeout_wrapup(agent_key: str, request: WrapupSaveRequest) -> dict[str, Any]:
    registry = _require_prompt_agent(agent_key)
    try:
        view = registry.save_task_timeout_wrapup(agent_key, request.prompt, request.max_turns)
    except (PromptError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "task_timeout_wrapup": view}


@router.post("/prompts/{agent_key}/task-timeout-wrapup/reset")
async def reset_task_timeout_wrapup(agent_key: str) -> dict[str, Any]:
    registry = _require_prompt_agent(agent_key)
    return {"ok": True,
            "task_timeout_wrapup": registry.reset_task_timeout_wrapup(agent_key)}


# ---------------------------------------------------------------- A1-04 运行设置 / LLM 策略
class SettingsUpdateRequest(BaseModel):
    patch: dict[str, Any] = Field(default_factory=dict)


class RetryPolicyRequest(BaseModel):
    max_retries: int | None = None
    backoff_base: float | None = None
    backoff_cap: float | None = None
    retry_statuses: list[int] | None = None


@router.get("/settings")
async def get_runtime_settings_api() -> dict[str, Any]:
    manager = get_runtime_settings()
    snapshot = manager.snapshot(redact=True)
    return {
        "settings": snapshot,
        "redacted": redact_secrets(snapshot),
        "concurrency": manager.concurrency(),
        "retry_policy": manager.retry_policy(),
        "proxy_configured": bool(manager.get("global_proxy", "")),
    }


@router.put("/settings")
async def update_runtime_settings_api(request: SettingsUpdateRequest) -> dict[str, Any]:
    manager = get_runtime_settings()
    try:
        manager.update(request.patch)
    except RuntimeSettingsError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return await get_runtime_settings_api()


@router.post("/settings/reset")
async def reset_runtime_settings_api() -> dict[str, Any]:
    get_runtime_settings().reset()
    return await get_runtime_settings_api()


@router.get("/settings/llm-retry-policy")
async def get_llm_retry_policy() -> dict[str, Any]:
    return {"retry_policy": get_runtime_settings().retry_policy()}


@router.put("/settings/llm-retry-policy")
async def update_llm_retry_policy(request: RetryPolicyRequest) -> dict[str, Any]:
    patch = request.model_dump(exclude_unset=True)
    manager = get_runtime_settings()
    try:
        manager.update({"llm_retry_policy": patch})
    except RuntimeSettingsError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"retry_policy": manager.retry_policy()}


# ---------------------------------------------------------------- A9-02 任务事件 SSE
@router.get("/tasks/{task_id}/events/stream")
async def stream_task_events(
    task_id: str,
    request: Request,
    max_events: int = Query(0, ge=0, le=10000),
    timeout: float = Query(30.0, gt=0, le=3600),
) -> StreamingResponse:
    """任务级 live activity stream（SSE）；订阅任务编排器发布的触发事件。

    非阻塞发布 + 短轮询取队列：worker/路由在同步路径 publish，SSE 在事件循环里
    只做 ``get_nowait`` + ``sleep(0.2)``。``max_events`` 用于客户端/测试有界收流；
    超时或无事件时按 ``timeout`` 收尾，不会把连接永久挂住。
    """
    broadcaster = get_broadcaster()
    subscription = broadcaster.subscribe(task_id)

    async def _events():
        sent = 0
        deadline = time.monotonic() + float(timeout)
        last_heartbeat = time.monotonic()
        try:
            yield ": connected\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    event = subscription.get_nowait()
                except queue.Empty:
                    event = None
                if event is not None:
                    yield f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"
                    sent += 1
                    if max_events and sent >= max_events:
                        break
                    continue
                now = time.monotonic()
                if now >= deadline:
                    break
                if now - last_heartbeat >= DEFAULT_SSE_HEARTBEAT_SEC:
                    yield ": heartbeat\n\n"
                    last_heartbeat = now
                await asyncio.sleep(DEFAULT_SSE_POLL_SEC)
        finally:
            subscription.close()

    return StreamingResponse(
        _events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ---------------------------------------------------------------- A1-06 LLM 池状态 / 重置 + stats
class LLMPoolResetRequest(BaseModel):
    target: str = Field(default="", max_length=200)
    pool_id: int | None = None


@router.get("/llm-pool/status")
async def get_llm_pool_status() -> dict[str, Any]:
    manager = get_runtime_settings()
    status = pool_status()
    return {
        "enabled": manager.get_bool("llm_pool_enabled", True),
        "bind_fallback": manager.get_bool("llm_pool_bind_fallback", False),
        "pools": status["pools"],
        "summary": status["summary"],
    }


@router.post("/llm-pool/reset")
async def reset_llm_pool(request: LLMPoolResetRequest) -> dict[str, Any]:
    try:
        return reset_pool_health(request.target, request.pool_id)
    except PoolControlError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/stats")
async def get_runtime_stats() -> dict[str, Any]:
    manager = get_runtime_settings()
    return {
        "tasks": get_task_orchestrator().stats(),
        "pools": pool_status()["summary"],
        "concurrency": manager.concurrency(),
        "llm_pool": {
            "enabled": manager.get_bool("llm_pool_enabled", True),
            "bind_fallback": manager.get_bool("llm_pool_bind_fallback", False),
        },
    }


@router.get("/settings/llm-pool")
async def get_llm_pool_control() -> dict[str, Any]:
    manager = get_runtime_settings()
    return {
        "enabled": manager.get_bool("llm_pool_enabled", True),
        "bind_fallback": manager.get_bool("llm_pool_bind_fallback", False),
    }


@router.put("/settings/llm-pool")
async def update_llm_pool_control(request: dict[str, Any]) -> dict[str, Any]:
    patch = {key: request[key] for key in ("llm_pool_enabled", "llm_pool_bind_fallback")
             if key in request}
    manager = get_runtime_settings()
    try:
        manager.update(patch)
    except RuntimeSettingsError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return await get_llm_pool_control()
