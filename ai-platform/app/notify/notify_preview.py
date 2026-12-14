"""B4-01：通知模板预览（不投递、不落库）。

通知模板渲染已由 ``notify_templates.render`` 负责；这里提供一个**只读预览**入口：
给定渠道类型（webhook/email/wecom/dingtalk/feishu）与可选自定义 body/subject 模板，
用默认上下文（白名单变量全部填 ``-``，可由调用方覆盖）渲染一次并返回结果/错误。
未知变量、未闭合占位符、白名单外变量按 ``TemplateError`` 转成结构化 ``ok=false``，
绝不会把坏模板送上真实投递队列。

边界：预览只验证模板语法与变量，不做渠道 URL/密钥校验，也不发送消息。
"""
from __future__ import annotations

from typing import Any, Mapping

from app.notify.notify_templates import (
    ALLOWED_VARS,
    TemplateError,
    default_body_template,
    default_subject_template,
    render,
)
from app.notify.notify_models import ChannelKind


def _preview_context(context: Mapping[str, Any] | None = None) -> dict[str, str]:
    base = {name: "-" for name in ALLOWED_VARS}
    for key, value in dict(context or {}).items():
        if key in base and value is not None:
            base[key] = str(value)
    return base


def preview_template(kind: str, template: str = "",
                     subject_template: str = "",
                     context: Mapping[str, Any] | None = None) -> dict[str, Any]:
    channel = ChannelKind.coerce(kind)
    body_template = str(template or "") or default_body_template(channel)
    default_subject = default_subject_template(channel)
    subject_t = str(subject_template or "") or (default_subject or "")
    ctx = _preview_context(context)
    try:
        body = render(body_template, ctx)
        subject = render(subject_t, ctx) if subject_t else ""
    except TemplateError as exc:
        return {
            "ok": False, "channel_kind": channel.value, "body": "", "subject": "",
            "body_template": body_template, "subject_template": subject_t,
            "missing": list(exc.missing), "error": str(exc),
        }
    return {
        "ok": True, "channel_kind": channel.value, "body": body, "subject": subject,
        "body_template": body_template, "subject_template": subject_t,
        "missing": [], "error": "",
    }


__all__ = ["preview_template"]
