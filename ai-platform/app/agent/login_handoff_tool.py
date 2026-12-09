"""login_handoff 工具：遇到登录墙时把控制权交给人。

为什么单独一个模块（用户要求"验证码只用来处理验证码，不影响扫描"）：
  · 它不参与任何探测判定，只做"渲染 → 列字段 → 暂停等人"；
  · 不写进 tool_router 的路由规则，不改变既有工具的行为；
  · 注册表从 122 变 123，多的这一条是显式调用（模型/人决定用它），不是自动拦截。

判定语义：
  · captcha.kind == "none"     → 转 waiting_login（人只需填账号密码）
  · captcha.kind == "image"    → 转 waiting_captcha（人填账号密码 + 图形码）
  · captcha.kind == "third_party" → 同样转 waiting_captcha，但前端应提示"转画面"
"""
from __future__ import annotations

from typing import Any

import httpx

from app.captcha import helper_client

# 注意：TaskRuntimeClient 必须在函数内延迟导入。
# app.agent.tools → login_handoff_tool → app.runtime.client → app.kernel.invoke
# → app.agent.tools 会形成循环导入（实测 ImportError: partially initialized module）。

LOGIN_HANDOFF_TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "login_handoff",
            "description": (
                "Hand the login wall to a human. Renders the real page in a headless "
                "browser, lists the fields it found (username/password/captcha/CSRF), and "
                "parks the task in waiting_login or waiting_captcha so a person can type "
                "credentials and captcha in the UI. Read-only: never submits credentials "
                "by itself. Use it when a target requires authentication before scanning."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Absolute login page URL"},
                    "settle_ms": {"type": "number",
                                  "description": "Render settle time in ms (default 2500)"},
                    "label": {"type": "string", "description": "Optional human label"},
                },
                "required": ["url"],
            },
        },
    }
]


async def login_handoff(args: dict, user_id: int = 0, task_id: str = "") -> dict[str, Any]:
    url = str((args or {}).get("url") or "").strip()
    if not url:
        return {"ok": False, "error": "url_required",
                "reason": "需要登录页的绝对 URL，例如 https://id.example.edu.cn/login"}
    if not task_id:
        return {"ok": False, "error": "task_id_required",
                "reason": "login_handoff 必须在任务上下文里调用（人工填写的值要落到这个任务）"}

    settle_ms = int((args or {}).get("settle_ms") or 2500)
    try:
        probed = await helper_client.probe(url, task_id, settle_ms)
    except helper_client.HelperUnavailable as exc:
        # helper 不可达 ≠ 没有验证码：必须报错，不许静默继续
        return {"ok": False, "error": "helper_unavailable", "reason": str(exc)[:300]}

    # 与 runtime 端点共用同一份"LLM 分析 + 规则兜底"合并逻辑
    from app.captcha import builder as captcha_builder

    enriched = await captcha_builder.enrich(probed)
    captcha = enriched["captcha"]
    kind = enriched["captcha_kind"]
    roles = enriched["roles"]
    submit = enriched["submit"]
    state = "waiting_captcha" if kind != "none" else "waiting_login"
    payload = {
        "source": "url_probe",
        "label": str((args or {}).get("label") or ""),
        "url": url,
        "tier": probed.get("tier"),
        "reasons": probed.get("reasons"),
        "roles": roles,
        "fields": enriched["fields"],
        "analysis": enriched["analysis"],
        "submit": submit,
        "csrf": probed.get("csrf"),
        "captcha": captcha,
        "session_id": probed.get("session_id"),
        "title": probed.get("title"),
        "final_url": probed.get("final_url"),
    }
    from app.runtime.client import TaskRuntimeClient  # 延迟导入，避免循环

    client = TaskRuntimeClient()
    try:
        await client.transition(task_id, state, actor="runtime",
                                reason=f"login handoff: {probed.get('tier')}")
    except Exception:  # noqa: BLE001 已在 waiting 时 transition 会拒绝，不影响事件
        pass
    try:
        await client.append_event(task_id, "auth_step", payload)
    except (httpx.HTTPError, RuntimeError) as exc:
        return {"ok": False, "error": "event_write_failed",
                "reason": f"登录面已探测到但事件写入失败: {type(exc).__name__}", "handoff": payload}

    return {
        "ok": True,
        "task_state": state,
        "tier": probed.get("tier"),
        "roles": probed.get("roles"),
        "captcha_kind": kind,
        "session_id": probed.get("session_id"),
        "handoff": payload,
        "reason": (
            f"已暂停等待人工登录（{state}）：界面上会显示 {len(probed.get('roles') or {})} 个字段"
            + ("，含图形验证码" if kind == "image" else "")
            + ("，需要人做（第三方验证码/扫码）" if kind == "third_party" else "")
        ),
    }


LOGIN_HANDOFF_HANDLERS = {"login_handoff": login_handoff}
