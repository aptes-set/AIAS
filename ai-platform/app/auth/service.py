"""Adapter 模式登录服务（P2-07）。

职责边界：

- **不做自动提交**：每一次 submit 都由前端/用户显式触发（不自动点"发送验证码"）；
- **不做验证码识别**：图形验证码只负责取图 + 刷新，识别交给人；
- **不做刷脸**：命中 biometric_markers 直接 ``blocked_biometric``；
- **密码不出内存**：不落盘、不入 session、不写日志、不回显（见 ``redact.py``）。

异步非阻塞：所有上游调用走 ``make_client()``（测试可替换为 httpx.MockTransport）。
"""
from __future__ import annotations

import json
import logging
import os
from typing import Any, Callable

import httpx

from . import sessions
from .discover import DEFAULT_BIOMETRIC_MARKERS
from .redact import (
    password_keys,
    redact_body,
    redact_error,
    redact_for_log,
    redact_text,
    secret_values,
)
from .registry import get_adapter, list_adapters
from .schema import (
    default_step,
    field_types,
    resolve_path,
    step_by_id,
    step_fields,
    step_needs_captcha,
)

logger = logging.getLogger("app.auth.service")

STATUS_WAITING_LOGIN = "waiting_login"
STATUS_WAITING_CAPTCHA = "waiting_captcha"
STATUS_WAITING_BROWSER = "waiting_browser"
STATUS_BLOCKED_BIOMETRIC = "blocked_biometric"
STATUS_DONE = "auth_completed"

BODY_TEXT_LIMIT = 500


class AuthUpstreamError(RuntimeError):
    """上游（靶场/目标站点）调用异常；消息已脱敏。"""


# --------------------------------------------------------------------------- #
# 基础设施
# --------------------------------------------------------------------------- #
def backend_url() -> str:
    return (os.getenv("BACKEND_URL") or "http://backend:8080").rstrip("/")


def make_client(timeout: float = 15.0) -> httpx.AsyncClient:
    """HTTP 客户端工厂：测试通过 monkeypatch 替换为 MockTransport。"""
    return httpx.AsyncClient(timeout=timeout, follow_redirects=True)


def adapters() -> list[dict[str, Any]]:
    return list_adapters()


def _markers(adapter: dict[str, Any]) -> list[str]:
    browser = adapter.get("browser") or {}
    markers = browser.get("biometric_markers")
    if isinstance(markers, list) and markers:
        return [str(m) for m in markers if str(m).strip()]
    return list(DEFAULT_BIOMETRIC_MARKERS)


def _biometric_hits(adapter: dict[str, Any], *texts: str) -> list[str]:
    """页面/响应文本命中刷脸 markers → 返回命中词。"""
    blob = " ".join(t for t in texts if t).lower()
    if not blob:
        return []
    return sorted({m for m in _markers(adapter) if m.lower() in blob})


def _contains_captcha_word(message: str) -> bool:
    text = message or ""
    return any(word in text for word in ("验证码", "captcha", "Captcha", "CAPTCHA"))


def _status_for(step: dict[str, Any] | None) -> str:
    return STATUS_WAITING_CAPTCHA if step_needs_captcha(step) else STATUS_WAITING_LOGIN


def _empty(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


# --------------------------------------------------------------------------- #
# challenge
# --------------------------------------------------------------------------- #
async def challenge(adapter_id: str, task_id: str = "") -> dict[str, Any]:
    """下发首步骤表单 + 独立 session_token。"""
    adapter = get_adapter(adapter_id)
    step = default_step(adapter)
    step_id = str(step.get("id") or "")

    captcha = None
    if step_needs_captcha(step):
        captcha = await _fetch_captcha(adapter)

    session = sessions.store().create(adapter["id"], str(task_id or ""), step_id)
    session.status = _status_for(step)
    sessions.store().set_captcha(session, captcha)

    browser = adapter.get("browser") or {}
    needs_browser = bool(browser.get("required")) or not (adapter.get("submit") or {}).get("endpoint")

    logger.info(
        "auth challenge adapter=%s task=%s step=%s session=%s captcha=%s",
        adapter_id, task_id, step_id, session.token[:8] + "…", bool(captcha),
    )
    return {
        "session_token": session.token,
        "adapter_id": adapter["id"],
        "label": adapter.get("label"),
        "login_url": adapter.get("login_url"),
        "version": adapter.get("version", 1),
        "step": step_id,
        "step_title": step.get("title"),
        "steps": [
            {"id": s.get("id"), "title": s.get("title"), "field_count": len(step_fields(s))}
            for s in (adapter.get("steps") or []) if isinstance(s, dict)
        ],
        "fields": step_fields(step),
        "captcha": captcha,
        "send_code": _send_code_info(adapter),
        "browser": {
            "fallback": bool(browser.get("fallback", False)),
            "mode": browser.get("mode") or "host",
            "required": needs_browser,
        },
        "status": _status_for(step),
        "needs_browser": needs_browser,
        "expires_in": max(int(session.expires_at - sessions.now()), 0),
    }


def _send_code_info(adapter: dict[str, Any]) -> dict[str, Any] | None:
    spec = adapter.get("send_code")
    if not spec:
        return None
    return {
        "label": spec.get("label"),
        "cooldown_seconds": int(spec.get("cooldown_seconds") or 0),
        # 仅"可手动点击"的元信息；服务端从不自动触发
        "manual_only": True,
    }


# --------------------------------------------------------------------------- #
# submit（多步骤状态机）
# --------------------------------------------------------------------------- #
async def submit(
    adapter_id: str,
    values: dict[str, Any] | None = None,
    *,
    task_id: str = "",
    session_token: str = "",
    step: str | None = None,
    on_event: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    adapter = get_adapter(adapter_id)
    session = sessions.store().require(session_token, adapter["id"], str(task_id or ""))
    spec = adapter.get("submit") or {}

    step_id = str(step or session.step)
    step_obj = step_by_id(adapter, step_id)
    if step_obj is None:
        raise ValueError(f"未知步骤: {step_id}")
    # 显式 step 允许覆盖（用于"重置到某一步重试"），并同步到会话
    if step_id != session.step:
        sessions.store().set_step(session, step_id, _status_for(step_obj))

    secret_keys = password_keys(adapter)
    declared = set(field_types(adapter))
    incoming = {k: v for k, v in (values or {}).items() if k in declared}
    merged = {**session.values, **incoming}
    secrets = secret_values(merged, secret_keys)

    missing = [
        str(f.get("key"))
        for f in step_fields(step_obj)
        if f.get("required") and _empty(merged.get(str(f.get("key"))))
    ]
    if missing:
        message = "缺少必填字段：" + "、".join(_label_of(step_obj, key) for key in missing)
        logger.info("auth submit rejected adapter=%s task=%s step=%s missing=%s",
                    adapter_id, task_id, step_id, missing)
        return _failure(
            step=step_id,
            step_obj=step_obj,
            status=_status_for(step_obj),
            message=message,
            body=None,
            secrets=secrets,
            session=session,
        )

    payload = _map_values(adapter, spec.get("mapping") or {}, merged, step_obj, session.captcha)
    step_param = spec.get("step_param")
    if step_param:
        payload[str(step_param)] = step_id

    logger.info(
        "auth submit request adapter=%s task=%s step=%s payload=%s",
        adapter_id, task_id, step_id, redact_for_log(payload, secrets),
    )
    response = await _request(
        str(spec.get("method") or "POST"), str(spec.get("endpoint") or ""), payload, secrets,
    )
    body_obj, raw_text = _decode(response)

    hits = _biometric_hits(
        adapter,
        raw_text,
        json.dumps(body_obj, ensure_ascii=False) if isinstance(body_obj, dict) else "",
    )
    if hits:
        message = "检测到刷脸/活体验证（命中：" + "、".join(hits) + "），无法自动完成，请转浏览器模式"
        logger.warning("auth blocked_biometric adapter=%s task=%s step=%s hits=%s",
                       adapter_id, task_id, step_id, hits)
        result = {
            "ok": False,
            "step": step_id,
            "next_step": None,
            "fields": step_fields(step_obj),
            "blocked_biometric": True,
            "needs_browser": True,
            "status": STATUS_BLOCKED_BIOMETRIC,
            "body": _body_out(body_obj, raw_text, secrets),
            "message": message,
            "retryable": False,
            "session_token": session.token,
            "captcha": session.captcha,
        }
        _emit(on_event, adapter_id, task_id, step_id, STATUS_BLOCKED_BIOMETRIC, extra={"biometric_hits": hits})
        return result

    if body_obj is None:
        # 非 JSON（可能是 JS 壳/风控页）：不猜结构，直接建议浏览器交接
        message = "上游返回非 JSON 响应，无法解析字段，建议切换到浏览器模式"
        logger.warning("auth needs_browser adapter=%s task=%s step=%s status=%s",
                       adapter_id, task_id, step_id, response.status_code)
        result = {
            "ok": False,
            "step": step_id,
            "next_step": None,
            "fields": step_fields(step_obj),
            "blocked_biometric": False,
            "needs_browser": True,
            "status": STATUS_WAITING_BROWSER,
            "body": _body_out(body_obj, raw_text, secrets),
            "message": message,
            "retryable": True,
            "session_token": session.token,
            "captcha": session.captcha,
        }
        _emit(on_event, adapter_id, task_id, step_id, STATUS_WAITING_BROWSER)
        return result

    ok = response.status_code < 400 and _matches(spec.get("success") or {}, body_obj)
    body_out = _body_out(body_obj, raw_text, secrets)

    if ok:
        sessions.store().remember_values(session, merged, secret_keys=secret_keys)
        next_step_id = _transition(adapter, step_id, body_obj)
        if next_step_id:
            next_step = step_by_id(adapter, next_step_id)
            status = _status_for(next_step)
            sessions.store().set_step(session, next_step_id, status)
            captcha = session.captcha
            if step_needs_captcha(next_step):
                captcha = await _fetch_captcha_safe(adapter)
                sessions.store().set_captcha(session, captcha)
            logger.info("auth submit next adapter=%s task=%s %s->%s",
                        adapter_id, task_id, step_id, next_step_id)
            _emit(on_event, adapter_id, task_id, next_step_id, status)
            return {
                "ok": True,
                "step": step_id,
                "next_step": next_step_id,
                "fields": step_fields(next_step),
                "blocked_biometric": False,
                "needs_browser": False,
                "status": status,
                "body": body_out,
                "message": redact_text(str(_message_of(body_obj) or "下一步已就绪"), secrets),
                "retryable": False,
                "session_token": session.token,
                "captcha": captcha,
            }

        sessions.store().finish(session)
        logger.info("auth completed adapter=%s task=%s step=%s", adapter_id, task_id, step_id)
        _emit(on_event, adapter_id, task_id, step_id, STATUS_DONE, extra={"done": True})
        return {
            "ok": True,
            "step": step_id,
            "next_step": None,
            "fields": [],
            "blocked_biometric": False,
            "needs_browser": False,
            "status": STATUS_DONE,
            "body": body_out,
            "message": redact_text(str(_message_of(body_obj) or "登录完成"), secrets),
            "retryable": False,
            "session_token": session.token,
            "captcha": None,
        }

    message = str(_message_of(body_obj) or f"submit 失败（HTTP {response.status_code}）")
    status = STATUS_WAITING_CAPTCHA if (
        step_needs_captcha(step_obj) or _contains_captcha_word(message)
    ) else STATUS_WAITING_LOGIN
    logger.info("auth submit failed adapter=%s task=%s step=%s status=%s message=%s",
                adapter_id, task_id, step_id, status, redact_text(message, secrets))
    # 失败保持当前步骤，可重试（不推进状态机）
    result = _failure(
        step=step_id,
        step_obj=step_obj,
        status=status,
        message=message,
        body=body_out,
        secrets=secrets,
        session=session,
    )
    _emit(on_event, adapter_id, task_id, step_id, status)
    return result


def _failure(
    *,
    step: str,
    step_obj: dict[str, Any],
    status: str,
    message: str,
    body: Any,
    secrets: list[str],
    session: sessions.Session,
) -> dict[str, Any]:
    return {
        "ok": False,
        "step": step,
        "next_step": None,
        "fields": step_fields(step_obj),
        "blocked_biometric": False,
        "needs_browser": False,
        "status": status,
        "body": body,
        "message": redact_text(message, secrets),
        "retryable": True,
        "session_token": session.token,
        "captcha": session.captcha,
    }


def _label_of(step: dict[str, Any], key: str) -> str:
    for field in step_fields(step):
        if str(field.get("key")) == key:
            return str(field.get("label") or key)
    return key


def _transition(adapter: dict[str, Any], current_step: str, body: Any) -> str | None:
    spec = adapter.get("submit") or {}
    for transition in spec.get("transitions") or []:
        if not isinstance(transition, dict):
            continue
        if transition.get("from") != current_step:
            continue
        if _matches(transition.get("when") or {}, body):
            return str(transition.get("to"))
    return None


def _matches(spec: dict[str, Any], body: Any) -> bool:
    if not spec:
        return True
    path = str(spec.get("path") or "")
    if not path:
        return True
    return resolve_path(body, path) == spec.get("equals")


def _message_of(body: Any) -> Any:
    if not isinstance(body, dict):
        return None
    for key in ("message", "msg", "error", "detail"):
        value = body.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return None


def _decode(response: httpx.Response) -> tuple[dict[str, Any] | None, str]:
    """返回 (JSON 对象或 None, 原始文本)。"""
    text = ""
    try:
        text = response.text or ""
    except Exception:  # noqa: BLE001 编码异常不影响判定
        text = ""
    content_type = (response.headers.get("content-type") or "").lower()
    if "json" not in content_type:
        return None, text
    try:
        body = response.json()
    except Exception:  # noqa: BLE001 声称 JSON 但解析失败 → 当非 JSON 处理
        return None, text
    return (body if isinstance(body, dict) else None), text


def _body_out(body: Any, raw_text: str, secrets: list[str]) -> Any:
    if body is not None:
        return redact_body(body, secrets)
    return {"text": redact_text((raw_text or "")[:BODY_TEXT_LIMIT], secrets)}


# --------------------------------------------------------------------------- #
# send-code（仅显式调用）
# --------------------------------------------------------------------------- #
async def send_code(
    adapter_id: str,
    values: dict[str, Any] | None = None,
    *,
    task_id: str = "",
    session_token: str = "",
) -> dict[str, Any]:
    adapter = get_adapter(adapter_id)
    spec = adapter.get("send_code")
    if not spec:
        raise ValueError("该 adapter 未声明 send_code（不支持发送验证码）")
    session = sessions.store().require(session_token, adapter["id"], str(task_id or ""))
    cooldown = int(spec.get("cooldown_seconds") or 0)

    # 冷却期检查必须在调用上游之前：防重复点击/脚本刷
    sessions.store().check_cooldown(session, cooldown)

    secret_keys = password_keys(adapter)
    declared = set(field_types(adapter))
    incoming = {k: v for k, v in (values or {}).items() if k in declared}
    merged = {**session.values, **incoming}
    secrets = secret_values(merged, secret_keys)

    payload = _map_values(adapter, spec.get("mapping") or {}, merged, None, session.captcha)
    logger.info("auth send_code adapter=%s task=%s payload=%s",
                adapter_id, task_id, redact_for_log(payload, secrets))
    response = await _request(
        str(spec.get("method") or "POST"), str(spec.get("endpoint") or ""), payload, secrets,
    )
    body_obj, raw_text = _decode(response)
    ok = response.status_code < 400 and not (isinstance(body_obj, dict) and body_obj.get("ok") is False)

    if ok:
        sessions.store().mark_send(session)
        sessions.store().remember_values(session, incoming, secret_keys=secret_keys)
    message = str(_message_of(body_obj) or ("验证码已发送" if ok else f"发送失败（HTTP {response.status_code}）"))
    logger.info("auth send_code result adapter=%s task=%s ok=%s cooldown=%s", adapter_id, task_id, ok, cooldown)
    return {
        "ok": ok,
        "cooldown_seconds": cooldown,
        "status": response.status_code,
        "body": _body_out(body_obj, raw_text, secrets),
        "message": redact_text(message, secrets),
        "label": spec.get("label"),
        "session_token": session.token,
    }


# --------------------------------------------------------------------------- #
# captcha
# --------------------------------------------------------------------------- #
async def refresh_captcha(
    adapter_id: str,
    *,
    task_id: str = "",
    session_token: str = "",
) -> dict[str, Any]:
    adapter = get_adapter(adapter_id)
    spec = adapter.get("captcha")
    if not spec:
        raise ValueError("该 adapter 未声明 captcha")
    if not bool(spec.get("refreshable", True)):
        raise ValueError("该 adapter 的图形验证码不可刷新")
    session = sessions.store().require(session_token, adapter["id"], str(task_id or ""))
    captcha = await _fetch_captcha(adapter)
    sessions.store().set_captcha(session, captcha)
    logger.info("auth captcha refreshed adapter=%s task=%s", adapter_id, task_id)
    return {"captcha": captcha, "session_token": session.token}


async def _fetch_captcha(adapter: dict[str, Any]) -> dict[str, Any] | None:
    spec = adapter.get("captcha") or {}
    endpoint = str(spec.get("endpoint") or "")
    if not endpoint:
        return None
    response = await _request("GET", endpoint, None)
    body, _text = _decode(response)
    if body is None:
        raise AuthUpstreamError("验证码接口返回非 JSON")
    captcha_id = body.get(str(spec.get("id_field") or "captchaId"))
    image = body.get(str(spec.get("image_field") or "image"))
    if not captcha_id:
        raise AuthUpstreamError("验证码接口缺少 id 字段")
    return {
        "id": captcha_id,
        "image": image,
        "refreshable": bool(spec.get("refreshable", True)),
    }


async def _fetch_captcha_safe(adapter: dict[str, Any]) -> dict[str, Any] | None:
    """进入下一步时取新验证码；失败不阻断状态机（前端可手动刷新）。"""
    try:
        return await _fetch_captcha(adapter)
    except Exception as exc:  # noqa: BLE001
        logger.warning("auth captcha fetch failed: %s", redact_error(exc))
        return None


# --------------------------------------------------------------------------- #
# 上游调用 / 映射 / 事件
# --------------------------------------------------------------------------- #
async def _request(
    method: str,
    endpoint: str,
    payload: dict[str, Any] | None,
    secrets: list[str] | tuple[str, ...] = (),
) -> httpx.Response:
    if not endpoint:
        raise AuthUpstreamError("adapter 未配置 endpoint")
    url = endpoint if endpoint.startswith("http") else backend_url() + endpoint
    try:
        async with make_client() as client:
            response = await client.request(method.upper(), url, json=payload)
    except httpx.HTTPError as exc:
        raise AuthUpstreamError(redact_error(exc, secrets)) from exc
    except Exception as exc:  # noqa: BLE001 连接/编码等一律转 502
        raise AuthUpstreamError(redact_error(exc, secrets)) from exc
    return response


def _map_values(
    adapter: dict[str, Any],
    mapping: dict[str, Any],
    values: dict[str, Any],
    step: dict[str, Any] | None,
    captcha: dict[str, Any] | None,
) -> dict[str, Any]:
    """把 values 映射成上游请求体。

    - ``values.<key>``：字段必须已声明；当前步骤没有该字段时仍允许（多步骤要用前一步的 email），
      但值必须存在，否则不发该键；
    - ``captcha.id``/``captcha.image``：仅当当前步骤含 captcha 字段时发送（避免凭据步骤带空验证码）；
    - 非字符串值 = 固定常量。
    """
    declared = set(field_types(adapter))
    result: dict[str, Any] = {}
    for target, source in (mapping or {}).items():
        if not isinstance(source, str):
            result[target] = source
            continue
        ref = source.strip()
        if ref.startswith("captcha."):
            if step is not None and not step_needs_captcha(step):
                continue
            result[target] = (captcha or {}).get(ref.split(".", 1)[1])
            continue
        key = ref.split(".", 1)[1] if ref.startswith("values.") else ref
        if key not in declared or key not in values:
            continue
        result[target] = values[key]
    return result


def _emit(
    on_event: Callable[[dict[str, Any]], None] | None,
    adapter_id: str,
    task_id: str,
    step: str,
    status: str,
    *,
    extra: dict[str, Any] | None = None,
) -> None:
    """事件出口：payload 只含状态，绝不含用户输入（密码无从泄漏）。"""
    event = {
        "type": "auth_completed" if status == STATUS_DONE else "local_login",
        "adapter_id": adapter_id,
        "task_id": task_id,
        "step": step,
        "status": status,
        **(extra or {}),
    }
    if on_event is not None:
        try:
            on_event(event)
        except Exception:  # noqa: BLE001 事件回调失败不影响登录
            logger.warning("auth event sink failed")
