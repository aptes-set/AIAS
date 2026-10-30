"""Attack-surface inventory.

Turns heterogeneous inputs (seed URL, HTML, JS bundles, OpenAPI/Swagger JSON,
captured request lists) into a normalised endpoint/parameter inventory with
semantic labels and research priority.

The inventory is the input of every later stage: taint analysis uses it to
prioritise source files, patch-diff uses it to tie a patch to a reachable route,
and the live campaign uses it to know *which* parameter to mutate.

No third-party parser is required (stdlib ``html.parser`` + regex + json).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, asdict
from html.parser import HTMLParser
from typing import Any, Iterable
from urllib.parse import parse_qsl, urljoin, urlparse

# ---------------------------------------------------------------------------
# Parameter semantics
# ---------------------------------------------------------------------------
# name fragments -> (semantic class, cwe candidates, probe families, base risk)
SEMANTIC_RULES: list[tuple[re.Pattern, str, list[str], list[str], int]] = [
    (re.compile(r"(^|_)(id|uid|pid|sid|gid|oid|uuid|guid)(_|$)|Id$|ID$|_id$", re.I),
     "identity", ["CWE-639", "CWE-89"], ["idor", "sqli", "type_confusion"], 82),
    (re.compile(r"(user|member|account|owner|customer|tenant|org|team)", re.I),
     "identity", ["CWE-639"], ["idor", "tenant_escape"], 74),
    (re.compile(r"(file|filename|filepath|path|folder|(?:^|[_\-.])dir(?:$|[_\-.])|document|attachment|avatar|image|img|download|upload)", re.I),
     "file", ["CWE-22", "CWE-434"], ["traversal", "upload", "null_byte"], 88),
    (re.compile(r"(url|uri|link|callback|webhook|next|redirect|return|returnto|continue|dest|destination|target|proxy|fetch|image_url|avatar_url)", re.I),
     "url", ["CWE-918", "CWE-601"], ["ssrf", "open_redirect"], 86),
    (re.compile(r"(cmd|command|exec|execute|shell|system|run|ping|host|ip)", re.I),
     "command", ["CWE-78"], ["command_injection"], 92),
    (re.compile(r"(template|tpl|view|theme|layout|render|page|content|html|markdown|md)", re.I),
     "template", ["CWE-1336", "CWE-79"], ["ssti", "xss"], 84),
    (re.compile(r"(sql|query|where|order|sort|column|field|filter|search|keyword|q)\b", re.I),
     "query", ["CWE-89"], ["sqli", "nosqli"], 80),
    (re.compile(r"(token|jwt|session|auth|apikey|api_key|secret|password|passwd|pwd|sign|signature|nonce)", re.I),
     "credential", ["CWE-287", "CWE-798"], ["jwt", "weak_secret"], 78),
    (re.compile(r"(role|permission|is_admin|isadmin|admin|privilege|level|scope|grant)", re.I),
     "authorization", ["CWE-269", "CWE-639"], ["privilege_escalation"], 84),
    (re.compile(r"(price|amount|total|balance|credit|point|score|discount|coupon|quantity|qty|count|rate|fee)", re.I),
     "business", ["CWE-840"], ["business_logic", "negative_value", "race"], 78),
    (re.compile(r"(status|state|step|stage|approve|review|confirm|pay|refund|cancel)", re.I),
     "state", ["CWE-841"], ["state_machine", "race"], 74),
    (re.compile(r"(data|json|obj|object|payload|body|config|settings|options|meta|serialized)", re.I),
     "serialized", ["CWE-502", "CWE-915"], ["mass_assignment", "deserialization"], 70),
    (re.compile(r"(email|phone|mobile|name|address|remark|comment|message|title|description|bio)", re.I),
     "text", ["CWE-79"], ["xss", "stored_xss"], 62),
    (re.compile(r"(page|limit|offset|size|per_page|pagesize|cursor|start|end)", re.I),
     "pagination", ["CWE-400"], ["dos", "boundary"], 50),
]

CWE_TITLES = {
    "CWE-22": "路径穿越 / 任意文件读取",
    "CWE-78": "命令注入",
    "CWE-79": "跨站脚本 (XSS)",
    "CWE-89": "SQL 注入",
    "CWE-94": "代码注入",
    "CWE-95": "动态代码执行",
    "CWE-287": "认证缺陷",
    "CWE-269": "权限提升",
    "CWE-400": "资源耗尽",
    "CWE-434": "任意文件上传",
    "CWE-502": "不安全反序列化",
    "CWE-601": "开放重定向",
    "CWE-639": "IDOR / 越权访问",
    "CWE-798": "硬编码凭据",
    "CWE-840": "业务逻辑缺陷",
    "CWE-841": "状态机绕过",
    "CWE-915": "批量赋值",
    "CWE-918": "SSRF",
    "CWE-1336": "模板注入 (SSTI)",
}

# Path fragments that raise the value of an endpoint.
AUTH_HINTS = {
    "admin": 12, "manage": 8, "internal": 10, "debug": 14, "test": 6,
    "upload": 10, "export": 8, "download": 9, "backup": 12, "config": 8,
    "user": 6, "account": 7, "order": 7, "pay": 9, "file": 10, "api": 5,
    "v1": 2, "v2": 2, "graphql": 8, "actuator": 15, "swagger": 6,
}

HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options"}


@dataclass
class Param:
    name: str
    location: str = "query"          # query | body | path | header | cookie
    value_type: str = "string"
    sample: str = ""
    semantic: str = "unknown"
    risk: int = 0
    cwe: list[str] = field(default_factory=list)
    probes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Endpoint:
    method: str
    path: str
    params: list[Param] = field(default_factory=list)
    source: str = ""
    auth_hint: str = ""
    score: int = 0
    notes: list[str] = field(default_factory=list)

    @property
    def key(self) -> str:
        return f"{self.method.upper()} {self.path}"

    def to_dict(self) -> dict:
        return {
            "id": self.key,
            "method": self.method.upper(),
            "path": self.path,
            "source": self.source,
            "auth_hint": self.auth_hint,
            "score": self.score,
            "params": [p.to_dict() for p in self.params],
            "notes": self.notes,
        }


def classify_param(name: str, value: str = "") -> Param:
    """Classify one parameter by name (and optional sample value)."""
    semantic, cwe, probes, risk = "unknown", [], [], 40
    for rx, sem, cwes, pr, base in SEMANTIC_RULES:
        if rx.search(name or ""):
            semantic, cwe, probes, risk = sem, list(cwes), list(pr), base
            break
    vtype = "string"
    if re.fullmatch(r"-?\d{1,18}", str(value or "")):
        vtype = "integer"
        risk = min(100, risk + 4)
    elif re.fullmatch(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", str(value or "")):
        vtype = "uuid"
    elif str(value or "").lower() in ("true", "false"):
        vtype = "boolean"
    elif str(value or "").startswith(("http://", "https://", "/")):
        vtype = "url"
    elif str(value or "").startswith(("{", "[")):
        vtype = "json"
    return Param(name=name, value_type=vtype, sample=str(value or ""),
                 semantic=semantic, risk=risk, cwe=cwe, probes=probes)


class _FormParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.forms: list[dict] = []
        self.links: list[str] = []
        self.scripts: list[str] = []
        self._form: dict | None = None

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "form":
            self._form = {"action": a.get("action", ""), "method": (a.get("method") or "get").lower(),
                          "inputs": []}
            self.forms.append(self._form)
        elif tag in ("input", "textarea", "select") and self._form is not None:
            name = a.get("name") or a.get("id") or ""
            if name:
                self._form["inputs"].append({"name": name, "type": a.get("type", "text"),
                                             "value": a.get("value", "")})
        elif tag == "a" and a.get("href"):
            self.links.append(a["href"])
        elif tag == "script" and a.get("src"):
            self.scripts.append(a["src"])

    def handle_endtag(self, tag):
        if tag == "form":
            self._form = None


_JS_PATTERNS = [
    # fetch('/api/x', {method:'POST'})
    re.compile(r"""fetch\(\s*(['"`])(?P<url>[^'"`\n]{1,2048}?)\1""", re.I),
    # axios.get('/api/x'), axios({url:'/x'})
    re.compile(r"""axios\.(?P<method>get|post|put|patch|delete|head|options)\(\s*(['"`])(?P<url>[^'"`\n]{1,2048}?)\2""", re.I),
    re.compile(r"""axios\(\s*\{[^{}]{0,2000}?url\s*:\s*(['"`])(?P<url>[^'"`\n]{1,2048}?)\1""", re.I),
    # $.ajax({url:'/x', method:'POST'}) -- bounded to avoid catastrophic backtracking
    re.compile(r"""\$\.ajax\(\s*\{[^{}]{0,2000}?url\s*:\s*(['"`])(?P<url>[^'"`\n]{1,2048}?)\1""", re.I),
    # xhr.open('POST','/x')
    re.compile(r"""\.open\(\s*(['"`])(?P<method>GET|POST|PUT|PATCH|DELETE)\1\s*,\s*(['"`])(?P<url>[^'"`\n]{1,2048}?)\3""", re.I),
    # generic quoted absolute API paths
    re.compile(r"""(?P<q>['"`])(?P<url>/(?:api|v\d+|admin|user|upload|download|graphql|auth)[\w\-./{}$:]{0,300})(?P=q)""", re.I),
]

_METHOD_HINT = re.compile(r"""method\s*:\s*['"](GET|POST|PUT|PATCH|DELETE)['"]""", re.I)
_PATH_PARAM = re.compile(r"\$\{[^}]+\}|\{[^}]+\}|:[a-zA-Z_]\w*")


def _normalise_path(url: str) -> str:
    """Keep path + query, drop scheme/host, normalise dynamic segments."""
    if not url:
        return ""
    parsed = urlparse(url)
    path = parsed.path or url
    if not path.startswith("/"):
        path = "/" + path.lstrip("./")
    path = re.sub(r"\$\{[^}]+\}", "{id}", path)
    path = re.sub(r"\{[^}]+\}", "{id}", path)
    path = re.sub(r":[a-zA-Z_]\w*", "{id}", path)
    path = re.sub(r"/\d+(?=/|$)", "/{id}", path)
    path = re.sub(r"/[0-9a-fA-F-]{16,}(?=/|$)", "/{id}", path)
    return path[:300]


def _params_from_url(url: str) -> list[Param]:
    q = urlparse(url).query
    return [classify_param(k, v) for k, v in parse_qsl(q, keep_blank_values=True)]


def _merge_params(dst: list[Param], incoming: Iterable[Param]) -> None:
    seen = {(p.name, p.location) for p in dst}
    for p in incoming:
        if (p.name, p.location) not in seen:
            dst.append(p)
            seen.add((p.name, p.location))


def _add_endpoint(store: dict[str, Endpoint], method: str, path: str, *, source: str,
                  params: Iterable[Param] = (), note: str = "") -> None:
    path = _normalise_path(path)
    if not path or path == "/":
        return
    method = (method or "get").lower()
    if method not in HTTP_METHODS:
        method = "get"
    key = f"{method.upper()} {path}"
    ep = store.get(key)
    if ep is None:
        ep = Endpoint(method=method, path=path, source=source)
        store[key] = ep
    _merge_params(ep.params, params)
    if note and note not in ep.notes:
        ep.notes.append(note)


def _score_endpoint(ep: Endpoint) -> None:
    score = 20
    low = ep.path.lower()
    for frag, bump in AUTH_HINTS.items():
        if frag in low:
            score += bump
            if not ep.auth_hint:
                ep.auth_hint = frag
    for p in ep.params:
        score += p.risk // 8
    if any(p.risk >= 80 for p in ep.params):
        score += 10
    if any(p.semantic in ("command", "file", "url", "template") for p in ep.params):
        score += 12
    if ep.method in ("post", "put", "patch", "delete"):
        score += 6
    ep.score = min(100, score)


def build_surface(*, seed_url: str = "", html: str = "", js: str = "",
                  openapi: dict | str | None = None,
                  requests: list[dict] | None = None,
                  max_endpoints: int = 500) -> dict[str, Any]:
    """Build a normalised attack-surface inventory.

    Parameters are all optional; feed whatever you have.  ``requests`` accepts
    ``[{"method": "GET", "url": "/api/x?id=1"}]`` (HAR-like captures).
    """
    store: dict[str, Endpoint] = {}
    notes: list[str] = []

    if seed_url:
        _add_endpoint(store, "get", seed_url, source="seed",
                      params=_params_from_url(seed_url), note="seed-url")
        notes.append("seed-url")

    if html:
        parser = _FormParser()
        try:
            parser.feed(html)
        except Exception:  # malformed HTML must never break the inventory
            notes.append("html-parse-partial")
        for form in parser.forms:
            _add_endpoint(store, form["method"], form["action"] or "/", source="html-form",
                          params=[classify_param(i["name"], i["value"]) for i in form["inputs"]],
                          note="form")
        for link in parser.links:
            if not link:
                continue
            # 裸链接（/upload、/download、/login）也是攻击面；不要只收带 ? 的
            if re.search(r"\.(?:css|js|png|jpg|jpeg|gif|svg|ico|woff2?)(?:$|\?)", link, re.I):
                continue
            if "?" in link:
                _add_endpoint(store, "get", link, source="html-link", params=_params_from_url(link))
            elif link.startswith("/") or link.startswith("http"):
                _add_endpoint(store, "get", link, source="html-link")
        for src in parser.scripts:
            notes.append(f"script:{src[:120]}")

    if js:
        # Hard cap: a multi-MB bundle is still covered by the first 512 KB of
        # route definitions; refusing to scan the tail is safer than a ReDoS.
        js_scan = js[:524_288]
        if len(js) > len(js_scan):
            notes.append(f"js-truncated:{len(js)}->{len(js_scan)}")
        for rx in _JS_PATTERNS:
            for m in rx.finditer(js_scan):
                gd = m.groupdict()
                url = gd.get("url") or ""
                method = (gd.get("method") or "get").lower()
                if not gd.get("method"):
                    # look ahead for method hint within the same call
                    tail = js[m.end(): m.end() + 200]
                    mh = _METHOD_HINT.search(tail)
                    if mh:
                        method = mh.group(1).lower()
                _add_endpoint(store, method, url, source="js",
                              params=_params_from_url(url), note="js-call")
        # template-literal path parameters become {id} params
        for m in re.finditer(r"\$\{([^}]+)\}", js):
            name = re.sub(r"[^A-Za-z0-9_]", "", m.group(1).split(".")[-1]) or "id"
            # attach to nearest endpoint is ambiguous; expose as hint only
            notes.append(f"js-template-param:{name}")

    if openapi:
        if isinstance(openapi, str):
            try:
                openapi = json.loads(openapi)
            except json.JSONDecodeError:
                openapi = {}
        for path, item in (openapi.get("paths") or {}).items():
            if not isinstance(item, dict):
                continue
            shared = item.get("parameters") or []
            for method, op in item.items():
                if method.lower() not in HTTP_METHODS or not isinstance(op, dict):
                    continue
                params: list[Param] = []
                for prm in list(shared) + list(op.get("parameters") or []):
                    if not isinstance(prm, dict) or not prm.get("name"):
                        continue
                    loc = prm.get("in", "query")
                    schema = prm.get("schema") or {}
                    p = classify_param(prm["name"], str(schema.get("example", "")))
                    p.location = "body" if loc == "body" else loc
                    p.value_type = schema.get("type", p.value_type)
                    params.append(p)
                body = (op.get("requestBody") or {}).get("content") or {}
                for _, media in body.items():
                    schema = (media or {}).get("schema") or {}
                    for name, prop in (schema.get("properties") or {}).items():
                        p = classify_param(name)
                        p.location = "body"
                        p.value_type = (prop or {}).get("type", "string")
                        params.append(p)
                _add_endpoint(store, method, path, source="openapi", params=params,
                              note="documented")

    for req in requests or []:
        if not isinstance(req, dict):
            continue
        url = req.get("url") or req.get("path") or ""
        method = (req.get("method") or "get").lower()
        body = req.get("body") or req.get("json") or {}
        params = _params_from_url(url)
        if isinstance(body, dict):
            params += [classify_param(k, str(v)) for k, v in body.items()]
        _add_endpoint(store, method, url, source="capture", params=params, note="captured")

    endpoints = list(store.values())
    for ep in endpoints:
        for p in ep.params:
            if not p.cwe:
                p.cwe, p.probes = ["CWE-20"], ["boundary"]
        _score_endpoint(ep)
    endpoints.sort(key=lambda e: (-e.score, e.path))
    endpoints = endpoints[:max_endpoints]

    high_value = [e.to_dict() for e in endpoints if e.score >= 70]
    return {
        "endpoints": [e.to_dict() for e in endpoints],
        "high_value": high_value,
        "stats": {
            "endpoints": len(endpoints),
            "high_value": len(high_value),
            "params": sum(len(e.params) for e in endpoints),
            "sources": sorted({e.source for e in endpoints}),
        },
        "notes": notes[:50],
        "assumptions": [
            "动态路径段已归一化为 {id}；具体值需在 live 阶段回填",
            "query/body 参数来自 URL、表单或 OpenAPI，未做真实请求校验",
        ],
    }
