"""
验证码识别：从 HttpResponse 判断是否命中验证码页面。

策略（保守，优先少误报）：
- 只对 200 响应检测
- 必须同时满足：body 含 captcha 类关键词 AND 含 <input 或 <img> captcha 元素
- 命中返回 pause payload，未命中返回 None
"""
from __future__ import annotations

import re

from app.collector.spec import ResponseSpec

_KEYWORDS = ("captcha", "verif", "验证码", "security code", "recaptcha", "hcaptcha")

_INPUT_RE = re.compile(r'<input[^>]*name=["\']([^"\']*(?:captcha|verify|验证码)[^"\']*)["\']', re.I)
_IMG_RE = re.compile(r'<img[^>]+src=["\']([^"\']*(?:captcha|verify)[^"\']*)["\']', re.I)


def detect_captcha(resp: ResponseSpec) -> dict | None:
    """命中验证码返回 pause payload（dict），否则 None。"""
    if resp is None or resp.status != 200:
        return None
    body = (resp.body or "")
    if not body:
        return None
    lower = body[:50000].lower()
    if not any(k in lower for k in _KEYWORDS):
        return None

    has_input = "<input" in lower
    has_img = "<img" in lower
    if not (has_input or has_img):
        return None

    captcha_url = None
    m = _IMG_RE.search(body)
    if m:
        captcha_url = m.group(1)

    input_name = None
    m2 = _INPUT_RE.search(body)
    if m2:
        input_name = m2.group(1)

    # 双保险：至少命中 input name 或 captcha 图片，避免纯文案误报
    if not captcha_url and not input_name:
        return None

    return {
        "reason": "captcha",
        "payload": {
            "url": resp.url if hasattr(resp, "url") else None,
            "captchaUrl": captcha_url,
            "inputName": input_name,
            "type": "image" if captcha_url else "input",
            "status": resp.status,
        },
        "hint": "页面出现验证码，请人工识别后提交",
    }
