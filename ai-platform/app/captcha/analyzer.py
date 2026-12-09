"""登录面分析器：把渲染后的 DOM 摘要交给 LLM，让它指出"哪个是账号/密码/验证码/提交"。

为什么需要它（用户原话："你根本没让 AI 实时分析"）：
  之前只有规则推断（type=password → 密码；name 含 user/email/mobile → 账号；
  按钮文案含"登录" → 提交）。字段名或文案不落在这套正则里的站点就找不到，
  等于"定制化"。这里补上 LLM 现场分析，规则退化为兜底。

三层结构：
  1) LLM 分析（本模块）—— 输出结构化选择器 + 人类可读标签
  2) 规则兜底（helper 的 roles/submit）—— LLM 不可用/返回非法时用
  3) 人工画面（noVNC）—— 滑块/扫码/人脸/短信
"""
from __future__ import annotations

import json
import re
from typing import Any

SYSTEM_PROMPT = """你是登录页结构分析器。用户会给你一个真实登录页渲染后的 DOM 摘要。
你只做一件事：指出页面上"账号/密码/验证码/提交按钮"分别对应哪个元素。

输出严格 JSON（不要 markdown 代码块，不要解释）：
{
  "fields": [
    {"key": "username", "label": "人类可读标签", "selector": "CSS 选择器", "type": "text|email|tel|password|captcha", "required": true}
  ],
  "submit_selector": "CSS 选择器或空串",
  "captcha_kind": "none|image|third_party|slider",
  "needs_two_factor": false,
  "confidence": 0.0,
  "notes": "一句话说明判断依据"
}

规则：
- selector 必须能从渲染后的 DOM 里唯一命中；优先用 #id，其次 [name="..."], [placeholder="..."]。
- 密码框的 key 固定为 "password"；账号类固定为 "username"（邮箱/手机/学号都算）。
- 验证码输入框 key 固定为 "captcha"，type 用 "captcha"。
- 找不到的字段不要编造，直接省略；整体找不到就返回空 fields 且 confidence<=0.2。
- captcha_kind=third_party 表示 reCAPTCHA/geetest/turnstile 等只能人做的验证。
- 不要输出任何账号密码内容（你拿到的只是 DOM 结构，没有凭据）。
"""

_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.I)
_SAFE_SELECTOR = re.compile(r"^[#.\[\]=\"'\w\s\-:>+~*()_@,]{1,200}$")


def _strip_fence(text: str) -> str:
    body = (text or "").strip()
    body = _FENCE.sub("", body)
    start = body.find("{")
    end = body.rfind("}")
    if start >= 0 and end > start:
        return body[start:end + 1]
    return body


def _safe(selector: Any) -> str:
    text = str(selector or "").strip()
    if not text or len(text) > 200:
        return ""
    if not _SAFE_SELECTOR.match(text):
        return ""
    return text


def _normalize(raw: dict[str, Any]) -> dict[str, Any]:
    fields: list[dict[str, Any]] = []
    for item in (raw.get("fields") or [])[:8]:
        if not isinstance(item, dict):
            continue
        key = str(item.get("key") or "").strip().lower()
        selector = _safe(item.get("selector"))
        if key not in ("username", "password", "captcha") or not selector:
            continue
        fields.append({
            "key": key,
            "label": str(item.get("label") or "")[:40],
            "selector": selector,
            "type": str(item.get("type") or ("password" if key == "password" else
                                            "captcha" if key == "captcha" else "text"))[:16],
            "required": bool(item.get("required", True)),
        })
    kind = str(raw.get("captcha_kind") or "none").lower()
    if kind not in ("none", "image", "third_party", "slider"):
        kind = "none"
    try:
        confidence = float(raw.get("confidence") or 0)
    except (TypeError, ValueError):
        confidence = 0.0
    return {
        "fields": fields,
        "submit_selector": _safe(raw.get("submit_selector")),
        "captcha_kind": kind,
        "needs_two_factor": bool(raw.get("needs_two_factor")),
        "confidence": max(0.0, min(1.0, confidence)),
        "notes": str(raw.get("notes") or "")[:200],
    }


def _digest(probe: dict[str, Any]) -> str:
    """把 probe 结果压成给模型看的摘要（只含结构，不含凭据）。"""
    inputs = [i for i in (probe.get("inputs") or []) if i.get("visible", True)][:15]
    buttons = (probe.get("buttons") or [])[:12]
    payload = {
        "url": probe.get("final_url") or probe.get("url"),
        "title": probe.get("title"),
        "visible_inputs": [
            {k: i.get(k) for k in ("name", "id", "type", "placeholder", "label", "autocomplete")}
            for i in inputs
        ],
        "buttons": [{k: b.get(k) for k in ("text", "id", "cls", "type")} for b in buttons],
        "hidden_fields": [h.get("name") for h in (probe.get("hidden") or [])][:15],
        "rule_guess": probe.get("roles") or {},
        "rule_submit": (probe.get("submit") or {}).get("selector") or "",
        "page_text_head": str(probe.get("body_text_head") or "")[:400],
    }
    return json.dumps(payload, ensure_ascii=False)


async def analyze_login_page(probe: dict[str, Any]) -> dict[str, Any] | None:
    """调 LLM 分析登录面。不可用/失败/低置信度时返回 None（调用方退回规则）。"""
    try:
        from app.llm import llm  # 延迟导入：避免循环与启动期依赖
    except Exception:  # noqa: BLE001
        return None
    if not getattr(llm, "available", False):
        return None
    try:
        raw = await llm.chat_text(SYSTEM_PROMPT, _digest(probe))
    except Exception:  # noqa: BLE001 LLM 抖动不能拖死登录接管
        return None
    try:
        parsed = json.loads(_strip_fence(raw if isinstance(raw, str) else str(raw)))
    except (TypeError, ValueError):
        return None
    if not isinstance(parsed, dict):
        return None
    result = _normalize(parsed)
    if not result["fields"] and result["confidence"] <= 0.2:
        return None
    return result
