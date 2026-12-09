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
你只做一件事：指出页面上"当前这一步要填的字段"分别对应哪个元素。

输出严格 JSON（不要 markdown 代码块，不要解释）：
{
  "fields": [
    {"key": "username", "label": "人类可读标签", "selector": "CSS 选择器", "type": "text|email|tel|password|captcha|select", "required": true, "options": ["选项文案"]}
  ],
  "submit_selector": "CSS 选择器或空串",
  "captcha_kind": "none|image|third_party|slider",
  "needs_two_factor": false,
  "step": 1,
  "confidence": 0.0,
  "notes": "一句话说明判断依据"
}

规则：
- selector 必须能从渲染后的 DOM 里唯一命中；优先用 #id，其次 [name="..."], [placeholder="..."]。
- 密码框的 key 固定为 "password"；账号类固定为 "username"（邮箱/手机/学号都算）。
- 验证码输入框 key 固定为 "captcha"，type 用 "captcha"。
- **除上面三类之外，页面上的其它字段也要报**（例如 email_code / sms_code / question /
  invite / nickname / otp）。key 用元素的 name 或 id，小写，只保留 [a-z0-9_]；
  <select> 的 type 用 "select"，并把每个选项文案放进 options。
- 只报 visible_inputs 里的字段（隐藏区的下一步字段不要报），这些就是"当前这一步"的字段。
- 找不到的字段不要编造，直接省略；整体找不到就返回空 fields 且 confidence<=0.2。
- captcha_kind=third_party 表示 reCAPTCHA/geetest/turnstile 等只能人做的验证。
- 不要输出任何账号密码内容（你拿到的只是 DOM 结构，没有凭据）。
"""

_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.I)
_SAFE_SELECTOR = re.compile(r"^[#.\[\]=\"'\w\s\-:>+~*()_@,]{1,200}$")
# 2A/T3：字段 key 不再限定 username/password/captcha —— 第二步的 email_code /
# question / invite 也必须能落地，否则多步登录永远"看不到第二步字段"。
_FIELD_KEY = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
_KNOWN_KEYS = ("username", "password", "captcha")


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
        if not _FIELD_KEY.match(key) or not selector:
            continue
        kind = str(item.get("type") or "").strip().lower()[:16]
        if key == "password":
            kind = "password"
        elif key == "captcha":
            kind = "captcha"
        elif not kind or kind in ("text", "email", "tel", "number", "select", "search"):
            kind = kind or "text"
        else:
            kind = "text"
        entry: dict[str, Any] = {
            "key": key,
            "label": str(item.get("label") or "")[:40],
            "selector": selector,
            "type": kind,
            "required": bool(item.get("required", True)),
        }
        options = [str(opt)[:60] for opt in (item.get("options") or [])[:12] if str(opt).strip()]
        if options:
            entry["options"] = options
        fields.append(entry)
    kind = str(raw.get("captcha_kind") or "none").lower()
    if kind not in ("none", "image", "third_party", "slider"):
        kind = "none"
    try:
        confidence = float(raw.get("confidence") or 0)
    except (TypeError, ValueError):
        confidence = 0.0
    try:
        step = max(1, int(raw.get("step") or 1))
    except (TypeError, ValueError):
        step = 1
    return {
        "fields": fields,
        "submit_selector": _safe(raw.get("submit_selector")),
        "captcha_kind": kind,
        "needs_two_factor": bool(raw.get("needs_two_factor")),
        "step": step,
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
            {k: i.get(k) for k in ("name", "id", "type", "placeholder", "label",
                                   "autocomplete", "options") if i.get(k)}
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
