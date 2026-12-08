"""DOM 字段识别（P2-07）：HTML 片段 → 中文标签字段。

输入一段登录页 HTML，输出可为 adapter 使用的字段列表：

- 依据 ``label`` / ``aria-label`` / ``placeholder`` / ``name`` / ``id`` / ``autocomplete``
  / ``<input type>`` 六类信号；
- 内置中英文映射表把信号落到语义字段（邮箱/密码/手机号/图形验证码/短信码/邀请码…）；
- **信号冲突或无法识别时一律不猜**：字段进 ``unknown_fields``（``type=None``），
  顶层 ``needs_browser=True``，交给 Playwright 浏览器交接。

同时做两项页面级判定：

- ``biometric_detected``：页面文本命中刷脸/活体等 markers（命中即 blocked_biometric）；
- ``needs_browser``：JS 壳/Cloudflare 挑战/无输入框等强反爬或不可解析特征。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any

# 默认刷脸/活体 markers（与 adapter 的 browser.biometric_markers 同义）
DEFAULT_BIOMETRIC_MARKERS = [
    "刷脸", "人脸", "人脸识别", "活体", "面容", "扫脸",
    "face", "liveness", "faceid", "face id",
]

# 强反爬/不可解析特征：命中即建议浏览器模式
BROWSER_HINTS = [
    ("cloudflare", re.compile(r"(?i)cloudflare|cf-challenge|cf_chl_opt")),
    ("captcha_frame", re.compile(r"(?i)recaptcha|hcaptcha|geetest|turnstile")),
    ("js_shell", re.compile(r"(?i)enable\s+javascript|请(开启|启用)\s*JavaScript")),
    ("human_check", re.compile(r"(?i)verify\s+you\s+are\s+(a\s+)?human|请完成(安全)?验证")),
]

# 语义映射表：(正则, 组 key, 中文 label, 字段类型)
# 顺序敏感：越具体的放前面（图形验证码先于"验证码"，邮箱验证码先于"验证码"）
_PATTERNS: list[tuple[re.Pattern[str], str, str, str]] = [
    # 先匹配"更具体"的验证码语义，再落到通用"验证码"=图形验证码
    (re.compile(r"(?i)(邮箱验证码|邮件验证码|email[_ -]?(code|otp)|mail[_ -]?code)"),
     "email_code", "邮箱验证码", "sms_code"),
    (re.compile(r"(?i)(短信验证码|手机验证码|动态码|sms[_ -]?code|smscode|otp|one[-_ ]?time)"),
     "sms_code", "短信验证码", "sms_code"),
    (re.compile(r"(?i)(图形验证码|图片验证码|验证码|image[_ -]?captcha|captcha|vcode|verify_?code|captcha_?code)"),
     "captcha", "图形验证码", "captcha"),
    (re.compile(r"(?i)(邀请码|邀请|invite|invitation)"),
     "invite", "邀请码", "text"),
    (re.compile(r"(?i)(安全问题|密保问题|security[_ -]?question|secret[_ -]?question|question)"),
     "question", "安全问题", "text"),
    (re.compile(r"(?i)(昵称|nickname|nick[_ -]?name)"),
     "nickname", "昵称", "text"),
    (re.compile(r"(?i)(邮箱|电子邮件|e-?mail|mailbox|mail)"),
     "email", "邮箱", "email"),
    (re.compile(r"(?i)(密码|口令|password|passwd|pwd|passcode)"),
     "password", "密码", "password"),
    (re.compile(r"(?i)(手机号|手机|电话|phone|mobile|tel)"),
     "phone", "手机号", "tel"),
    (re.compile(r"(?i)(用户名|账号|帐号|user[_ -]?name|login[_ -]?name|account|login)"),
     "username", "用户名", "text"),
    (re.compile(r"(?i)(记住我|remember)"),
     "remember", "记住我", "checkbox"),
    (re.compile(r"(?i)(同意|协议|agree|terms|consent)"),
     "agree", "同意条款", "checkbox"),
]

# autocomplete 标准 token → (group, 中文 label, 类型)
_AUTOCOMPLETE: dict[str, tuple[str, str, str]] = {
    "email": ("email", "邮箱", "email"),
    "username": ("username", "用户名", "text"),
    "current-password": ("password", "密码", "password"),
    "new-password": ("password", "密码", "password"),
    "tel": ("phone", "手机号", "tel"),
    "tel-national": ("phone", "手机号", "tel"),
    "one-time-code": ("sms_code", "短信验证码", "sms_code"),
    "nickname": ("nickname", "昵称", "text"),
}

# HTML type → 语义类型（text 需要靠其它信号推断）
_HTML_TYPES = {
    "email": "email",
    "password": "password",
    "tel": "tel",
    "checkbox": "checkbox",
    "radio": "checkbox",
    "textarea": "textarea",
    "select": "select",
}

_SKIP_TYPES = {"hidden", "submit", "button", "reset", "image", "file", "search"}
_SKIP_NAMES = {"_csrf", "csrf", "csrf_token", "_token", "authenticity_token"}


@dataclass
class _Raw:
    tag: str
    attrs: dict[str, str] = field(default_factory=dict)
    label_text: str = ""
    options: list[str] = field(default_factory=list)


class _Collector(HTMLParser):
    """收集 input/select/textarea 及其关联 label 文本。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.items: list[_Raw] = []
        self._labels_for: dict[str, str] = {}
        self._label_buf: list[str] = []
        self._label_for: str | None = None
        self._implicit_label: str = ""
        self._in_label = 0
        self._label_has_control = False
        self._option_buf: list[str] | None = None
        self._select: _Raw | None = None
        self._textarea: _Raw | None = None
        self._textarea_buf: list[str] = []
        self._text: list[str] = []
        self._skip_depth = 0

    # -- 工具 ------------------------------------------------------------ #
    @staticmethod
    def _attrs(attrs: list[tuple[str, str | None]]) -> dict[str, str]:
        return {k.lower(): (v or "") for k, v in attrs}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        parsed = self._attrs(attrs)
        if tag in ("script", "style"):
            self._skip_depth += 1
            return
        if tag == "label":
            self._in_label += 1
            self._label_buf = []
            self._label_has_control = False
            self._label_for = parsed.get("for") or None
            return
        if tag == "input" or tag == "textarea" or tag == "select":
            self._add(tag, parsed)
            return
        if tag == "option":
            self._option_buf = []

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "input":
            self._add("input", self._attrs(attrs))

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in ("script", "style"):
            self._skip_depth = max(self._skip_depth - 1, 0)
            return
        if tag == "label":
            text = _clean("".join(self._label_buf))
            if self._label_for:
                self._labels_for[self._label_for] = text
            elif not self._label_has_control:
                # 只有"空 label 紧邻输入框"才把文本留给下一个控件，避免串标
                self._implicit_label = text
            self._in_label = max(self._in_label - 1, 0)
            self._label_buf = []
            self._label_has_control = False
            self._label_for = None
            return
        if tag == "option" and self._select is not None:
            option = _clean("".join(self._option_buf or []))
            if option:
                self._select.options.append(option)
            self._option_buf = None
            return
        if tag == "select":
            self._select = None
            return
        if tag == "textarea" and self._textarea is not None:
            self._textarea.label_text = self._textarea.label_text or _clean("".join(self._textarea_buf))
            self._textarea_buf = []
            self._textarea = None
            return

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        if self._in_label:
            self._label_buf.append(data)
        if self._option_buf is not None:
            self._option_buf.append(data)
        if self._textarea is not None:
            self._textarea_buf.append(data)
        self._text.append(data)

    # -- 记录 ------------------------------------------------------------ #
    def _add(self, tag: str, attrs: dict[str, str]) -> None:
        html_type = (attrs.get("type") or "").lower()
        if tag == "input" and html_type in _SKIP_TYPES:
            return
        name = (attrs.get("name") or attrs.get("id") or "").lower()
        if name in _SKIP_NAMES or name.startswith("_"):
            return

        label_text = ""
        label_id = attrs.get("id") or ""
        if label_id and label_id in self._labels_for:
            label_text = self._labels_for[label_id]
        if self._in_label:
            # label 包裹控件（<label>密码 <input></label>）：label 文本在控件之前
            inline = _clean("".join(self._label_buf))
            if inline:
                label_text = label_text or inline
            self._label_has_control = True
        if not label_text and self._implicit_label:
            label_text = self._implicit_label
        self._implicit_label = ""

        raw = _Raw(tag=tag, attrs=attrs, label_text=label_text)
        if tag == "select":
            self._select = raw
        elif tag == "textarea":
            self._textarea = raw
        self.items.append(raw)


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def strip_html(html: str) -> str:
    """去标签取正文（用于刷脸/反爬判定）。"""
    if not html:
        return ""
    without_scripts = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", html)
    return _clean(re.sub(r"(?s)<[^>]+>", " ", without_scripts))


def _signals(raw: _Raw) -> list[tuple[str, str, str, str, str]]:
    """返回 (来源, 原文, group, 中文 label, 类型) 形式的候选信号。"""
    attrs = raw.attrs
    found: list[tuple[str, str, str, str, str]] = []
    autocomplete = (attrs.get("autocomplete") or "").strip().lower()
    if autocomplete and autocomplete in _AUTOCOMPLETE:
        group, label, ftype = _AUTOCOMPLETE[autocomplete]
        found.append(("autocomplete", autocomplete, group, label, ftype))

    sources = [
        ("name", attrs.get("name") or ""),
        ("id", attrs.get("id") or ""),
        ("aria-label", attrs.get("aria-label") or ""),
        ("placeholder", attrs.get("placeholder") or ""),
        ("label", raw.label_text or ""),
    ]
    for source, text in sources:
        if not text:
            continue
        for pattern, group, label, ftype in _PATTERNS:
            if pattern.search(text):
                found.append((source, text, group, label, ftype))
                break
    return found


def _infer(raw: _Raw) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """单字段推断：返回 (字段, 无法识别的说明)，二者互斥。"""
    attrs = raw.attrs
    html_type = (attrs.get("type") or "").strip().lower()
    if raw.tag == "select":
        html_type = "select"
    elif raw.tag == "textarea":
        html_type = "textarea"

    name = attrs.get("name") or attrs.get("id") or ""
    label_orig = raw.label_text or attrs.get("aria-label") or attrs.get("placeholder") or name
    fallback = {
        "name": name,
        "label_orig": _clean(label_orig) or name,
        "type": None,
    }

    signals = _signals(raw)
    groups = {s[2] for s in signals}

    if not signals:
        # 只有 HTML 类型可依赖时，允许 password/email/tel/checkbox/textarea/select
        semantic = _HTML_TYPES.get(html_type)
        if semantic in ("password", "email", "tel", "textarea", "select"):
            return _field(attrs, semantic, name, label_orig, raw, group=None), None
        if semantic == "checkbox":
            return _field(attrs, "checkbox", name or "checkbox", label_orig, raw, group=None), None
        return None, {**fallback, "reason": "无匹配信号（label/name/placeholder/autocomplete 均无法判定）"}

    if len(groups) > 1:
        return None, {
            **fallback,
            "reason": "信号冲突: " + ", ".join(sorted(groups)),
            "signals": sorted({s[2] for s in signals}),
        }

    source, text, group, label, ftype = signals[0]
    # HTML 显式类型优先于文本推断（type=password 一定按密码处理）
    if html_type in ("password", "email", "tel") and ftype in ("text", "password", "email", "tel", "sms_code"):
        ftype = _HTML_TYPES[html_type] if htype_allowed(group, _HTML_TYPES[html_type]) else ftype
    if raw.tag == "select":
        ftype = "select"
    elif raw.tag == "textarea" and ftype == "text":
        ftype = "textarea"
    elif html_type == "checkbox":
        ftype = "checkbox"

    if ftype == "select" and not raw.options:
        return None, {**fallback, "reason": "select 无选项，无法确认字段语义"}
    return _field(attrs, ftype, name, label_orig, raw, group=group, label_zh=label), None


def htype_allowed(group: str, html_semantic: str) -> bool:
    """HTML 显式类型是否与语义组兼容（避免 type=email 把验证码写成邮箱）。"""
    compatible = {
        "password": "password",
        "email": "email",
        "phone": "tel",
        "captcha": "captcha",
        "sms_code": "sms_code",
        "email_code": "sms_code",
        "username": "text",
        "nickname": "text",
        "invite": "text",
        "question": "text",
        "remember": "checkbox",
        "agree": "checkbox",
    }
    expected = compatible.get(group)
    if expected is None:
        return True
    # HTML 显式类型与语义组一致时采用；text 永不覆盖语义推断
    return expected == html_semantic or html_semantic == "text"


def _field(
    attrs: dict[str, str],
    ftype: str,
    name: str,
    label_orig: str,
    raw: _Raw,
    *,
    group: str | None,
    label_zh: str = "",
) -> dict[str, Any]:
    key = _key_for(group, ftype, name)
    required = "required" in attrs or attrs.get("aria-required") == "true"
    out: dict[str, Any] = {
        "key": key,
        "label": label_zh or _default_label(ftype, group),
        "label_orig": _clean(label_orig) or name,
        "type": ftype,
        "required": required,
    }
    if ftype == "select":
        out["options"] = list(raw.options)
    autocomplete = (attrs.get("autocomplete") or "").strip()
    if autocomplete and autocomplete.lower() not in ("off", "on"):
        out["autocomplete"] = autocomplete
    if not out["label"]:
        out["label"] = out["label_orig"]
    return out


def _key_for(group: str | None, ftype: str, name: str) -> str:
    fixed = {
        "captcha": "captchaCode",
        "sms_code": "sms_code",
        "email_code": "email_code",
        "email": "email",
        "password": "password",
        "phone": "phone",
        "invite": "invite",
        "question": "question",
        "nickname": "nickname",
        "username": "username",
        "remember": "remember",
        "agree": "agree",
    }
    if group and group in fixed:
        return fixed[group]
    cleaned = re.sub(r"[^A-Za-z0-9_]", "_", name or "").strip("_").lower()
    if not cleaned:
        cleaned = ftype or "field"
    if cleaned[0].isdigit():
        cleaned = f"field_{cleaned}"
    return cleaned


def _default_label(ftype: str, group: str | None) -> str:
    if group:
        return {
            "captcha": "图形验证码",
            "sms_code": "短信验证码",
            "email_code": "邮箱验证码",
            "email": "邮箱",
            "password": "密码",
            "phone": "手机号",
            "invite": "邀请码",
            "question": "安全问题",
            "nickname": "昵称",
            "username": "用户名",
            "remember": "记住我",
            "agree": "同意条款",
        }.get(group, "")
    return {
        "password": "密码",
        "email": "邮箱",
        "tel": "手机号",
        "checkbox": "勾选项",
        "textarea": "多行文本",
        "select": "下拉项",
    }.get(ftype, "输入项")


def discover(
    html: str,
    *,
    page_text: str = "",
    biometric_markers: list[str] | None = None,
) -> dict[str, Any]:
    """识别 HTML 片段中的登录字段。

    返回 ``{fields, unknown_fields, needs_browser, biometric_detected, hints, reasons}``。
    无法确定的字段不会出现在 ``fields`` 里，只会带 ``type=None`` 进 ``unknown_fields``。
    """
    markers = [m for m in (biometric_markers or DEFAULT_BIOMETRIC_MARKERS) if m]
    text = strip_html(html) + " " + (page_text or "")
    lowered = text.lower()
    hits = sorted({m for m in markers if (m.lower() in lowered)})

    collector = _Collector()
    if html:
        try:
            collector.feed(html)
            collector.close()
        except Exception:  # noqa: BLE001 残缺 HTML 不应抛给调用方
            pass

    fields: list[dict[str, Any]] = []
    unknown: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    for raw in collector.items:
        field_def, missing = _infer(raw)
        if field_def is not None:
            key = field_def["key"]
            if key in seen_keys:
                suffix = 2
                while f"{key}_{suffix}" in seen_keys:
                    suffix += 1
                field_def["key"] = f"{key}_{suffix}"
                field_def["key_conflict"] = True
            seen_keys.add(field_def["key"])
            fields.append(field_def)
        elif missing is not None:
            missing["type"] = None  # 不猜类型
            unknown.append(missing)

    hints = sorted({name for name, rx in BROWSER_HINTS if rx.search(html or "")})
    reasons: list[str] = []
    if unknown:
        reasons.append(f"{len(unknown)} 个字段无法确定语义")
    if hints:
        reasons.append("页面存在强反爬/JS 壳特征: " + ",".join(hints))
    if html and not fields and not unknown:
        reasons.append("未发现可填写的输入框（可能是纯 JS 渲染）")
    if hits:
        reasons.append("命中刷脸/活体标记: " + ",".join(hits))

    return {
        "fields": fields,
        "unknown_fields": unknown,
        "needs_browser": bool(unknown or hints or (html and not fields and not unknown)),
        "biometric_detected": bool(hits),
        "biometric_hits": hits,
        "hints": hints,
        "reasons": reasons,
    }


def discover_or_fallback(html: str, **kwargs: Any) -> dict[str, Any]:
    """``discover`` 的别名：调用方通常按"识别不了就浏览器"使用。"""
    return discover(html, **kwargs)
