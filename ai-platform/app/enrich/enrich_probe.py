"""S5.5-02 · HTTP 探测 + 技术栈指纹（enrich · probe 层）。

补全的第二段：一个 URL 打开时能看到什么——状态码、标题、Content-Length、``Server``
头、TLS CN，以及"这台机器跑的是什么"。技术栈不是装饰字段：它决定后续打哪套
payload（ThinkPHP 的 RCE 链对 Spring 毫无意义），所以指纹必须**带证据**（命中的
header / cookie 名 / body 片段），而不是一个裸字符串。

指纹来源三处，按可信度递减：

* ``header``：``Server`` / ``X-Powered-By`` / ``X-Jenkins`` 这类自报家门的最可信；
* ``cookie``：``laravel_session`` / ``rememberMe`` / ``_gitlab_session`` 是框架默认
  cookie 名，站点不改就是活指纹；
* ``body``：``__NEXT_DATA__`` / ``wp-content/`` / ``ng-version`` 这类前端特征，
  单条弱，但同类多命中即可交叉确认。

重定向 ≤3 跳（超过就按最后一跳算，不无限跟）、超时可配、客户端可注入（测试用
127.0.0.1 与 MockTransport，零外网）。
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence
from urllib.parse import urljoin

import httpx

__all__ = [
    "MAX_REDIRECTS", "DEFAULT_TIMEOUT", "BODY_SNIFF_BYTES", "FAVICON_MAX_BYTES",
    "REDIRECT_CODES", "WHERE_HEADER", "WHERE_COOKIE", "WHERE_BODY", "TechRule", "TechHit",
    "TECH_RULES", "TECH_STACK_RULES", "TECH_RULE_COUNT", "ProbeResult", "infer_tech",
    "tech_names", "tech_evidence", "extract_title", "probe_http", "probe_host",
    "fetch_favicon",
]

MAX_REDIRECTS = 3
REDIRECT_CODES = frozenset({301, 302, 303, 307, 308})
DEFAULT_TIMEOUT = 5.0
BODY_SNIFF_BYTES = 200_000
FAVICON_MAX_BYTES = 512 * 1024
TITLE_MAX_LEN = 300

WHERE_HEADER = "header"
WHERE_COOKIE = "cookie"
WHERE_BODY = "body"

DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; AIAS-enrich/1.0)",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}


@dataclass(frozen=True)
class TechRule:
    """一条指纹规则：在哪找（header/cookie/body）、找什么、命中叫什么、多可信。"""

    name: str
    where: str
    key: str
    pattern: str
    confidence: float = 0.6

    @property
    def compiled(self) -> re.Pattern[str] | None:
        """空 pattern 表示"只看存在性"（如 ``X-Jenkins`` 头有值就是 Jenkins）。"""
        return re.compile(self.pattern, re.I) if self.pattern else None


# (name, where, key, pattern, confidence) —— ≥25 条，覆盖常见反向代理/中间件/框架/前端。
_RULE_SPECS: tuple[tuple[str, str, str, str, float], ...] = (
    # ---- 反向代理 / Web 服务器 / 中间件（header 自报）
    ("nginx", WHERE_HEADER, "server", r"\bnginx\b", 0.9),
    ("openresty", WHERE_HEADER, "server", r"\bopenresty\b", 0.9),
    ("apache", WHERE_HEADER, "server", r"\bapache\b", 0.9),
    ("iis", WHERE_HEADER, "server", r"microsoft-iis", 0.9),
    ("kestrel", WHERE_HEADER, "server", r"\bkestrel\b", 0.9),
    ("tomcat", WHERE_HEADER, "server", r"\btomcat\b|\bcoyote\b", 0.9),
    ("weblogic", WHERE_HEADER, "server", r"\bweblogic\b", 0.9),
    ("gunicorn", WHERE_HEADER, "server", r"\bgunicorn\b", 0.9),
    ("uwsgi", WHERE_HEADER, "server", r"\buwsgi\b", 0.9),
    ("cloudflare", WHERE_HEADER, "cf-ray", r".", 0.9),
    ("jenkins", WHERE_HEADER, "x-jenkins", r".", 0.9),
    ("iis", WHERE_HEADER, "x-aspnet-version", r".", 0.7),
    ("rails", WHERE_HEADER, "x-runtime", r".", 0.5),
    # ---- 语言运行时 / 框架（X-Powered-By）
    ("express", WHERE_HEADER, "x-powered-by", r"\bexpress\b", 0.9),
    ("php", WHERE_HEADER, "x-powered-by", r"\bphp\b", 0.85),
    ("aspnet", WHERE_HEADER, "x-powered-by", r"asp\.net", 0.85),
    ("nextjs", WHERE_HEADER, "x-powered-by", r"next\.js", 0.85),
    ("nodejs", WHERE_HEADER, "x-powered-by", r"\bnode\b", 0.6),
    ("thinkphp", WHERE_HEADER, "x-powered-by", r"thinkphp", 0.85),
    # ---- 会话 cookie 名（框架默认名，站点不改即指纹）
    ("php", WHERE_COOKIE, "", r"(?<![\w-])phpsessid=", 0.8),
    ("java", WHERE_COOKIE, "", r"(?<![\w-])jsessionid=", 0.6),
    ("laravel", WHERE_COOKIE, "", r"(?<![\w-])laravel_session=", 0.85),
    ("shiro", WHERE_COOKIE, "", r"(?<![\w-])rememberme=", 0.85),
    ("django", WHERE_COOKIE, "", r"(?<![\w-])csrftoken=", 0.6),
    ("aspnet", WHERE_COOKIE, "", r"(?<![\w-])asp\.net_sessionid=", 0.85),
    ("wordpress", WHERE_COOKIE, "", r"(?<![\w-])wordpress_(logged_in|sec|test_cookie)=", 0.8),
    ("gitlab", WHERE_COOKIE, "", r"(?<![\w-])_gitlab_session=", 0.85),
    ("grafana", WHERE_COOKIE, "", r"(?<![\w-])grafana_sess=", 0.85),
    ("thinkphp", WHERE_COOKIE, "", r"(?<![\w-])think_(lang|var)=", 0.7),
    ("drupal", WHERE_COOKIE, "", r"(?<![\w-])sssid=", 0.6),
    # ---- body 特征（前端 / 框架报错页 / 管理端）
    ("wordpress", WHERE_BODY, "", r"wp-(content|includes)/", 0.85),
    ("drupal", WHERE_BODY, "", r"drupal\.settings|sites/default/files", 0.7),
    ("joomla", WHERE_BODY, "", r"/media/jui/|/components/com_", 0.7),
    ("vue", WHERE_BODY, "", r"data-v-[0-9a-f]{8}|__vue__|vue(\.min)?\.js", 0.7),
    ("react", WHERE_BODY, "", r"data-reactroot|__react|react(-dom)?(\.production)?(\.min)?\.js", 0.7),
    ("nextjs", WHERE_BODY, "", r"__next_data__|/_next/static/", 0.85),
    ("nuxt", WHERE_BODY, "", r"__nuxt__|/_nuxt/", 0.8),
    ("angular", WHERE_BODY, "", r"ng-version=|ng-app=", 0.7),
    ("jquery", WHERE_BODY, "", r"jquery[.-]?\d|jquery(\.min)?\.js", 0.6),
    ("bootstrap", WHERE_BODY, "", r"bootstrap(\.min)?\.css", 0.6),
    ("layui", WHERE_BODY, "", r"layui\.(js|css)", 0.7),
    ("element-ui", WHERE_BODY, "", r"element-ui|el-button", 0.6),
    ("spring", WHERE_BODY, "", r"whitelabel error page", 0.8),
    ("spring_boot", WHERE_BODY, "", r"/actuator(/|\"|')", 0.7),
    ("thinkphp", WHERE_BODY, "", r"thinkphp", 0.8),
    ("struts2", WHERE_BODY, "", r"\bstruts\b", 0.6),
    ("swagger", WHERE_BODY, "", r"swagger-ui|swagger-resources|openapi\.json", 0.75),
    ("grafana", WHERE_BODY, "", r"grafana", 0.5),
    ("gitlab", WHERE_BODY, "", r"gitlab", 0.5),
    ("jenkins", WHERE_BODY, "", r"jenkins", 0.4),
    ("flask", WHERE_BODY, "", r"werkzeug", 0.6),
)

TECH_RULES: tuple[TechRule, ...] = tuple(TechRule(*spec) for spec in _RULE_SPECS)
# 同一张表的别名：技术栈（tech_stack）与 technologies[] 是同一份指纹的两个叫法。
TECH_STACK_RULES = TECH_RULES
TECH_RULE_COUNT = len(TECH_RULES)


@dataclass(frozen=True)
class TechHit:
    """命中一条指纹：名字 + 证据 + 可信度（证据是给报告看的，不是给日志看的）。"""

    name: str
    where: str
    evidence: str
    confidence: float = 0.6

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "where": self.where,
                "evidence": self.evidence, "confidence": self.confidence}


@dataclass
class ProbeResult:
    """一次 HTTP 探测的结果；失败也返回对象（``error`` 非空），不抛给编排层。"""

    url: str = ""
    final_url: str = ""
    status_code: int | None = None
    content_length: int | None = None
    page_title: str = ""
    server: str = ""
    tls_cn: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    cookies: dict[str, str] = field(default_factory=dict)
    tech: list[TechHit] = field(default_factory=list)
    error: str = ""
    elapsed: float = 0.0

    @property
    def ok(self) -> bool:
        """有状态码即视为探测成功（404 也是"服务器在、在应答"的事实）。"""
        return self.status_code is not None and not self.error

    @property
    def technologies(self) -> list[str]:
        return [hit.name for hit in self.tech]

    def as_dict(self) -> dict[str, Any]:
        return {"url": self.url, "final_url": self.final_url, "status_code": self.status_code,
                "content_length": self.content_length, "page_title": self.page_title,
                "server": self.server, "tls_cn": self.tls_cn,
                "technologies": [h.as_dict() for h in self.tech], "error": self.error}


def _lower_headers(headers: Mapping[str, Any] | None) -> dict[str, str]:
    """header 名折小写：``Server`` 与 ``server`` 是同一个头，指纹表只写小写。"""
    out: dict[str, str] = {}
    for key, value in dict(headers or {}).items():
        out[str(key).strip().lower()] = str(value if value is not None else "").strip()
    return out


def _cookie_items(cookies: Any) -> dict[str, str]:
    """httpx.Cookies / http.cookiejar / 普通 dict 统一成 ``{name: value}``（名折小写）。"""
    out: dict[str, str] = {}
    if cookies is None:
        return out
    try:
        jar = getattr(cookies, "jar", None)
        if jar is not None:
            for cookie in jar:
                out[str(cookie.name).strip().lower()] = str(cookie.value or "")
            return out
        for key, value in dict(cookies).items():
            out[str(key).strip().lower()] = str(value or "")
    except Exception:
        return out
    return out


def infer_tech(headers: Mapping[str, Any] | None = None, cookies: Any = None,
               body: str = "") -> list[TechHit]:
    """按 header / cookie 名 / body 三处指纹推断技术栈，返回去重后的命中列表。

    同一条技术多处命中只留**最强**的那条证据（header 命中不写 body 证据）：报告里
    "为什么判它是 nginx"必须一句话说得清。
    """
    head = _lower_headers(headers)
    jar = _cookie_items(cookies)
    cookie_blob = "; ".join(f"{name}={value}" for name, value in jar.items()).lower()
    text = body or ""
    best: dict[str, TechHit] = {}
    for rule in TECH_RULES:
        hit: TechHit | None = None
        if rule.where == WHERE_HEADER:
            value = head.get(rule.key)
            if value is None:
                continue
            matched = rule.compiled
            if matched is None and value:
                hit = TechHit(rule.name, rule.where, f"{rule.key}: {value}", rule.confidence)
            elif matched is not None and matched.search(value):
                hit = TechHit(rule.name, rule.where, f"{rule.key}: {value}", rule.confidence)
        elif rule.where == WHERE_COOKIE:
            if not cookie_blob:
                continue
            matched = rule.compiled
            if matched is not None and matched.search(cookie_blob):
                name = matched.search(cookie_blob).group(0)  # type: ignore[union-attr]
                hit = TechHit(rule.name, rule.where, f"cookie {name}", rule.confidence)
        elif rule.where == WHERE_BODY:
            matched = rule.compiled
            if matched is None or not text:
                continue
            found = matched.search(text)
            if found:
                snippet = text[max(0, found.start() - 24):found.end() + 24].strip()
                hit = TechHit(rule.name, rule.where, f"body ~{snippet[:80]}", rule.confidence)
        if hit is None:
            continue
        previous = best.get(hit.name)
        if previous is None or hit.confidence > previous.confidence:
            best[hit.name] = hit
    return sorted(best.values(), key=lambda h: (-h.confidence, h.name))


def tech_names(hits: Iterable[TechHit]) -> list[str]:
    """命中列表 → ``technologies[]``（去重保序，直接可回写资产）。"""
    out: list[str] = []
    for hit in hits or ():
        name = hit.name if isinstance(hit, TechHit) else str(hit)
        if name and name not in out:
            out.append(name)
    return out


def tech_evidence(hits: Iterable[TechHit]) -> dict[str, str]:
    """命中列表 → ``{技术: 证据}``，写进 ``extra`` 供报告引用。"""
    return {hit.name: f"{hit.where}:{hit.evidence}" for hit in hits or ()}


def extract_title(html: str, limit: int = TITLE_MAX_LEN) -> str:
    """抽 ``<title>``：折叠空白 + 反转义常见实体 + 截断（标题常被拿来当业务线索）。"""
    text = html or ""
    matched = re.search(r"<title[^>]*>(.*?)</title>", text, re.I | re.S)
    if not matched:
        return ""
    title = re.sub(r"\s+", " ", matched.group(1)).strip()
    for entity, char in (("&amp;", "&"), ("&lt;", "<"), ("&gt;", ">"),
                         ("&quot;", '"'), ("&#39;", "'"), ("&nbsp;", " ")):
        title = title.replace(entity, char)
    return title[:limit]


def _normalize_target(url: str) -> str:
    target = str(url or "").strip()
    if not target:
        return ""
    if "://" not in target:
        target = "http://" + target
    return target


def _tls_cn(response: httpx.Response) -> str:
    """取对端证书 CN（best-effort）：拿不到就是空串，绝不影响探测结论。"""
    try:
        stream = response.extensions.get("network_stream")
        if stream is None:
            return ""
        ssl_object = stream.get_extra_info("ssl_object")
        if ssl_object is None:
            return ""
        cert = ssl_object.getpeercert() or {}
        for rdn in cert.get("subject", ()) or ():
            for key, value in rdn:
                if key == "commonName":
                    return str(value)
    except Exception:
        return ""
    return ""


def _decode_body(raw: bytes) -> str:
    for encoding in ("utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(encoding, errors="replace")
        except Exception:
            continue
    return ""


def _build_client(timeout: float, max_redirects: int = MAX_REDIRECTS) -> httpx.Client:
    """自建客户端：不跟环境代理（内网目标常被 http_proxy 带偏）、不因自签证书失败。

    重定向自己跟（见 ``_follow_redirects``）：注入进来的 client 未必开了 follow，
    自己走一遍才能保证"≤3 跳"这条对所有客户端一致成立。
    """
    return httpx.Client(timeout=timeout, follow_redirects=False, max_redirects=max_redirects,
                        verify=False, trust_env=False, headers=DEFAULT_HEADERS)


def _follow_redirects(active: httpx.Client, target: str, headers: Mapping[str, str],
                      max_redirects: int) -> tuple[str, httpx.Response]:
    """手动跟跳：最多 ``max_redirects`` 跳，第 4 个 3xx 就按落地页返回（不无限跟）。"""
    current = target
    response = active.get(current, headers=dict(headers or {}), follow_redirects=False)
    for hop in range(max(0, int(max_redirects))):
        location = (response.headers.get("location") or "").strip()
        if response.status_code not in REDIRECT_CODES or not location:
            break
        current = urljoin(current, location)
        response = active.get(current, headers=dict(headers or {}), follow_redirects=False)
    return current, response



def probe_http(url: str, *, client: httpx.Client | None = None,
               timeout: float = DEFAULT_TIMEOUT, max_redirects: int = MAX_REDIRECTS,
               headers: Mapping[str, str] | None = None,
               sniff_bytes: int = BODY_SNIFF_BYTES) -> ProbeResult:
    """探测一个 URL：状态码 / 标题 / Content-Length / Server / TLS CN / 技术栈。

    ``client`` 可注入（测试用 127.0.0.1 或 ``httpx.MockTransport``）；异常一律折成
    ``ProbeResult.error`` 返回——补全链路上"一个站点打不开"不该中断整批。
    """
    target = _normalize_target(url)
    if not target:
        return ProbeResult(url=str(url or ""), error="empty url")
    started = time.monotonic()
    owned = False
    active = client
    try:
        if active is None:
            active = _build_client(timeout, max_redirects)
            owned = True
        final_url, response = _follow_redirects(active, target, headers or {}, max_redirects)
        raw = response.content or b""
        text = _decode_body(raw[:sniff_bytes])
        head = _lower_headers(response.headers)
        jar = _cookie_items(response.cookies)
        length_header = head.get("content-length", "")
        content_length = int(length_header) if length_header.isdigit() else len(raw)
        return ProbeResult(
            url=target,
            final_url=final_url or str(response.url),
            status_code=int(response.status_code),
            content_length=content_length,
            page_title=extract_title(text),
            server=head.get("server", ""),
            tls_cn=_tls_cn(response),
            headers=head,
            cookies=jar,
            tech=infer_tech(head, jar, text),
            elapsed=time.monotonic() - started,
        )
    except Exception as exc:
        return ProbeResult(url=target, error=f"{type(exc).__name__}: {exc}",
                           elapsed=time.monotonic() - started)
    finally:
        if owned and active is not None:
            try:
                active.close()
            except Exception:
                pass


def probe_host(host: str, port: int | None = None, *, client: httpx.Client | None = None,
               timeout: float = DEFAULT_TIMEOUT) -> ProbeResult:
    """先 HTTPS 再 HTTP 试一个主机（补全只拿到了域名/IP 时的入口）。"""
    name = str(host or "").strip()
    if not name:
        return ProbeResult(error="empty host")
    suffix = f":{int(port)}" if port else ""
    first: ProbeResult | None = None
    for scheme in ("https", "http"):
        result = probe_http(f"{scheme}://{name}{suffix}", client=client, timeout=timeout)
        if result.ok and result.status_code is not None and result.status_code < 500:
            return result
        first = first or result
    return first or ProbeResult(url=name, error="no scheme probed")


_FAVICON_MAGIC = (
    (b"\x00\x00\x01\x00", "image/x-icon"),
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"\xff\xd8\xff", "image/jpeg"),
)


def _looks_like_favicon(raw: bytes, content_type: str = "") -> bool:
    """是不是真图标：认 magic / image content-type；HTML 错误页一律不算（防站点 200 页）。"""
    if not raw:
        return False
    lowered = (content_type or "").lower()
    for magic, _ in _FAVICON_MAGIC:
        if raw.startswith(magic):
            return True
    if lowered.startswith("image/"):
        return True
    head = raw[:64].lstrip().lower()
    if head.startswith(b"<svg") or (head.startswith(b"<?xml") and b"<svg" in head):
        return True
    return False


def fetch_favicon(url: str, *, client: httpx.Client | None = None,
                  timeout: float = DEFAULT_TIMEOUT,
                  max_bytes: int = FAVICON_MAX_BYTES) -> bytes:
    """取 ``/favicon.ico`` 原始字节（取不到/不是图标返回 ``b""``，不抛）。"""
    target = _normalize_target(url)
    if not target:
        return b""
    base = target.rstrip("/")
    owned = False
    active = client
    try:
        if active is None:
            active = _build_client(timeout, MAX_REDIRECTS)
            owned = True
        response = active.get(base + "/favicon.ico")
        if response.status_code != 200:
            return b""
        raw = response.content or b""
        if not raw or len(raw) > max_bytes:
            return b""
        content_type = (response.headers.get("content-type") or "")
        return raw if _looks_like_favicon(raw, content_type) else b""
    except Exception:
        return b""
    finally:
        if owned and active is not None:
            try:
                active.close()
            except Exception:
                pass
