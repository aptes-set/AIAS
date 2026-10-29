"""JS 逆向：API 路径提取 + 业务实体识别。

设计：
- 正则双路兜底（不依赖 esprima 成功，Vue/Webpack 大包经常解析失败）
- esprima AST 增强（可选，失败静默降级）
- 输出结构化 API 列表 + 业务实体（order/user/payment/...）
"""
from __future__ import annotations

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

# ---------- 正则 ----------
_RE_URL_LITERAL = re.compile(r'''["'`](/(?:api|v\d|admin|user|order|pay|refund|product|cart|inventory|coupon|invoice|address|auth|login|register|profile|account|balance|wallet|ship|deliver)[a-zA-Z0-9_\-/{}.$%:]*)["'`]''', re.I)
_RE_AXIOS = re.compile(r'''\.(get|post|put|delete|patch)\s*\(\s*["'`]([^"'`\s]+)["'`]''', re.I)
_RE_FETCH = re.compile(r'''fetch\s*\(\s*["'`]([^"'`\s]+)["'`]''', re.I)
_RE_AJAX = re.compile(r'''\burl\s*:\s*["'`]([^"'`\s]+)["'`]''', re.I)
_RE_XHR = re.compile(r'''\.open\s*\(\s*["'](GET|POST|PUT|DELETE|PATCH)["']\s*,\s*["'`]([^"'`\s]+)["'`]''', re.I)
_RE_METHOD_CTX = re.compile(r'''(?:method|type)\s*:\s*["'`](GET|POST|PUT|DELETE|PATCH)["'`]''', re.I)

# ---------- 实体关键词 ----------
ENTITY_KEYWORDS = {
    "order":    ["order", "purchase", "deal"],
    "user":     ["user", "account", "profile", "member", "customer"],
    "payment":  ["pay", "payment", "transaction", "charge"],
    "refund":   ["refund", "return"],
    "product":  ["product", "item", "goods", "sku"],
    "cart":     ["cart", "basket"],
    "coupon":   ["coupon", "discount", "promo", "voucher"],
    "inventory":["inventory", "stock", "warehouse"],
    "balance":  ["balance", "wallet", "deposit", "withdraw"],
    "address":  ["address", "delivery", "shipment", "logistics"],
    "invoice":  ["invoice", "bill", "receipt"],
    "admin":    ["admin", "manage", "backend", "system"],
}

ACTION_KEYWORDS = {
    "create":   ["create", "add", "new", "submit", "insert"],
    "update":   ["update", "edit", "modify", "save", "set"],
    "delete":   ["delete", "remove", "cancel", "drop"],
    "query":    ["get", "list", "query", "search", "find", "detail", "info", "view"],
    "pay":      ["pay", "payment", "checkout"],
    "refund":   ["refund", "return"],
    "ship":     ["ship", "deliver", "dispatch"],
    "complete": ["complete", "finish", "done", "confirm"],
    "auth":     ["login", "logout", "auth", "register", "signin", "signup"],
}


def _normalize_path(p: str) -> str:
    if not p:
        return ""
    p = p.strip()
    if p.startswith("http://") or p.startswith("https://"):
        m = re.search(r'https?://[^/]+(/[^?#]*)', p)
        if m:
            p = m.group(1)
    p = p.split("?")[0].split("#")[0]
    return p


def _detect_method_from_context(js: str, path_pos: int) -> str:
    # 先看路径之后的调用选项（axios/fetch/ajax 的 method/type 通常在 URL 后面），
    # 再看路径之前 80 字符；避免把上一条请求的 method 误吸附到当前路径。
    forward = js[path_pos:path_pos + 200]
    m = _RE_METHOD_CTX.search(forward)
    if m:
        return m.group(1).upper()
    backward = js[max(0, path_pos - 80):path_pos]
    m = _RE_METHOD_CTX.search(backward)
    if m:
        return m.group(1).upper()
    return "GET"


def extract_api_paths(js_text: str, source: str = "") -> list[dict]:
    """从 JS 源码提取 API 列表。返回去重后的 [{path, method, source_type}]。"""
    if not js_text:
        return []
    found: dict[tuple[str, str], dict] = {}

    def _add(path: str, method: str, stype: str):
        path = _normalize_path(path)
        if not path or len(path) < 2 or path in ("/", "//"):
            return
        if not path.startswith("/"):
            return
        key = (path, method.upper())
        if key not in found:
            found[key] = {"path": path, "method": method.upper(), "source_type": stype, "file": source}

    for m in _RE_AXIOS.finditer(js_text):
        _add(m.group(2), m.group(1), "axios")
    for m in _RE_FETCH.finditer(js_text):
        p = m.group(1)
        if p.startswith("/") or "://" in p:
            _add(p, _detect_method_from_context(js_text, m.start(1)), "fetch")
    for m in _RE_AJAX.finditer(js_text):
        p = m.group(1)
        if p.startswith("/") or "://" in p:
            _add(p, _detect_method_from_context(js_text, m.start(1)), "jquery_ajax")
    for m in _RE_XHR.finditer(js_text):
        _add(m.group(2), m.group(1), "xhr")
    for m in _RE_URL_LITERAL.finditer(js_text):
        p = m.group(1)
        _add(p, _detect_method_from_context(js_text, m.start(1)), "url_literal")

    return list(found.values())


def extract_business_entities(api_paths: list[dict]) -> list[dict]:
    """从 API 路径提取业务实体 + 动作。"""
    entities: dict[str, dict] = {}
    for api in api_paths:
        path = api["path"].lower()
        method = api["method"].lower()
        matched_entity = None
        for entity, kws in ENTITY_KEYWORDS.items():
            if any(kw in path for kw in kws):
                matched_entity = entity
                break
        if not matched_entity:
            continue
        matched_action = None
        for action, kws in ACTION_KEYWORDS.items():
            if any(kw in path for kw in kws):
                matched_action = action
                break
        if not matched_action:
            matched_action = {"get": "query", "post": "create", "put": "update",
                              "delete": "delete"}.get(method, "query")
        e = entities.setdefault(matched_entity, {"name": matched_entity, "actions": {},
                                                 "apis": []})
        e["apis"].append(api)
        e["actions"].setdefault(matched_action, []).append(api["path"])
    return list(entities.values())


def analyze(js_text: str, source: str = "") -> dict:
    apis = extract_api_paths(js_text, source)
    entities = extract_business_entities(apis)
    return {
        "api_count": len(apis),
        "entity_count": len(entities),
        "apis": apis,
        "entities": entities,
    }