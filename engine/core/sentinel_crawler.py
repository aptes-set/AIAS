#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Sentinel-X 独立安全爬虫（Linux 服务器终端可直接运行）"""

import argparse
import asyncio
import hashlib
import ipaddress
import json
import re
import socket
import sys
import time
from collections import deque
from datetime import datetime
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import urljoin, urlparse, urlunparse, parse_qsl, urlencode
from urllib.robotparser import RobotFileParser

try:
    import aiohttp
except ImportError:
    print("[FATAL] 缺少 aiohttp"); sys.exit(1)

try:
    from bs4 import BeautifulSoup, Comment
except ImportError:
    print("[FATAL] 缺少 beautifulsoup4"); sys.exit(1)

DEFAULT_UA = "Mozilla/5.0 (compatible; SentinelX-Crawler/1.0)"
DEFAULT_TIMEOUT = 10.0
DEFAULT_CONCURRENCY = 20
DEFAULT_MAX_DEPTH = 3
DEFAULT_MAX_URLS = 500
MAX_BODY_BYTES = 2 * 1024 * 1024
MAX_REDIRECTS = 5
PER_HOST_INTERVAL = 0.2

IGNORED_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "_t", "_ts", "timestamp", "ts", "_", "random", "r",
    "sessionid", "jsessionid", "phpsessid", "sid", "sessid",
    "callback", "cb", "cache", "cachebust", "_v",
}
INDEX_SUFFIXES = ("index.html", "index.htm", "index.php", "index.jsp",
                  "index.asp", "index")
SKIP_URL_PREFIXES = ("javascript:", "mailto:", "tel:", "data:", "blob:",
                     "file:", "ftp:", "sms:", "about:", "chrome:")

API_PATTERNS = [
    re.compile(r'["\'`](/api/[a-zA-Z0-9/_.\-{}:]+)["\'`]'),
    re.compile(r'["\'`](/v[0-9]+/[a-zA-Z0-9/_.\-{}:]+)["\'`]'),
    re.compile(r'["\'`](/rest/[a-zA-Z0-9/_.\-{}:]+)["\'`]'),
    re.compile(r'["\'`](/graphql[a-zA-Z0-9/_.\-]*)["\'`]'),
    re.compile(r'["\'`](/admin/[a-zA-Z0-9/_.\-{}:]+)["\'`]'),
    re.compile(r'["\'`](/internal/[a-zA-Z0-9/_.\-{}:]+)["\'`]'),
    re.compile(r'["\'`](/[a-z][a-zA-Z0-9_\-]*/[a-zA-Z0-9/_.\-{}:]+)["\'`]'),
]

SENSITIVE_KEYWORDS = [
    "admin", "manage", "manager", "console", "internal", "private",
    "debug", "test", "backup", "config", "setting", "secret",
    "swagger", "actuator", "phpmyadmin", "druid", "nacos",
    ".git", ".env", ".svn", ".bak", ".sql", ".log", "id_rsa",
    "token", "password", "credential", "api-docs",
    "login", "logout", "auth", "session", "reset", "register",
    "wallet", "balance", "order", "basket", "card", "address",
    "user", "account", "profile", "role", "permission",
]
HIGH_RISK_KEYWORDS = [
    "admin", ".git", ".env", "backup", "config", "secret",
    "phpmyadmin", "actuator", "swagger", "druid", "api-docs",
]

LINK_ATTRS = [
    ("a", "href"), ("link", "href"), ("script", "src"),
    ("img", "src"), ("iframe", "src"), ("frame", "src"),
    ("area", "href"), ("source", "src"), ("embed", "src"),
]

STATIC_EXT = (".js", ".css", ".png", ".jpg", ".jpeg", ".gif", ".svg",
              ".ico", ".woff", ".woff2", ".ttf", ".eot", ".map",
              ".mp4", ".mp3", ".webp", ".bmp", ".pdf", ".zip")

# 静态资源扩展名（命中则永不算敏感）
STATIC_EXTENSIONS = {
    ".ico", ".css", ".js", ".mjs", ".png", ".jpg", ".jpeg", ".gif", ".svg",
    ".webp", ".bmp", ".woff", ".woff2", ".ttf", ".eot", ".otf", ".map",
    ".mp4", ".mp3", ".webm", ".ogg", ".pdf", ".zip", ".tar", ".gz", ".rar",
}


def normalize_url(url: str, base: Optional[str] = None) -> Optional[str]:
    if not url or not isinstance(url, str):
        return None
    url = url.strip()
    if not url or url.startswith("#"):
        return None
    if any(url.lower().startswith(p) for p in SKIP_URL_PREFIXES):
        return None
    try:
        if base:
            url = urljoin(base, url)
        parts = urlparse(url)
    except Exception:
        return None
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        return None
    host = (parts.hostname or "").lower()
    if not host:
        return None
    port = parts.port
    if (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        port = None
    netloc = host if port is None else f"{host}:{port}"
    path = parts.path or "/"
    path = re.sub(r"/{2,}", "/", path)
    lower_path = path.lower()
    for suffix in INDEX_SUFFIXES:
        if lower_path.endswith("/" + suffix):
            path = path[:-len(suffix)]
            break
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/") or "/"
    query = ""
    if parts.query:
        try:
            pairs = parse_qsl(parts.query, keep_blank_values=True)
            pairs = [(k, v) for k, v in pairs if k.lower() not in IGNORED_PARAMS]
            pairs.sort(key=lambda x: x[0])
            query = urlencode(pairs, doseq=True)
        except Exception:
            query = parts.query
    return urlunparse((scheme, netloc, path, "", query, ""))


def url_hash(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


def extract_domain(url: str) -> Optional[str]:
    try:
        host = urlparse(url).hostname
        return host.lower() if host else None
    except Exception:
        return None


def is_same_domain(url: str, domain: str) -> bool:
    if not domain:
        return True
    host = extract_domain(url)
    if not host:
        return False
    return host == domain or host.endswith("." + domain)


def _is_blocked_ip(ip) -> bool:
    return (ip.is_loopback or ip.is_private or ip.is_link_local
            or ip.is_reserved or ip.is_multicast or ip.is_unspecified)


def validate_url_safety(url: str, allow_internal: bool = False) -> Tuple[bool, str]:
    try:
        parts = urlparse(url)
    except Exception as e:
        return False, f"parse_error: {e}"
    if parts.scheme not in ("http", "https"):
        return False, f"scheme_blocked: {parts.scheme}"
    host = parts.hostname
    if not host:
        return False, "no_host"
    port = parts.port or (443 if parts.scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except OSError as e:
        return False, f"dns_failed: {type(e).__name__}"
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            continue
        if not allow_internal and _is_blocked_ip(ip):
            return False, f"internal_ip_blocked: {host} -> {ip}"
    return True, "ok"


def extract_api_routes(js_code: str) -> List[str]:
    if not js_code or len(js_code) > 5 * 1024 * 1024:
        return []
    routes: Set[str] = set()
    for pattern in API_PATTERNS:
        for match in pattern.finditer(js_code):
            route = match.group(1)
            if not route or len(route) > 200 or route.count("/") < 1:
                continue
            lower = route.lower()
            if lower.endswith(STATIC_EXT):
                continue
            if lower.startswith(("http://", "https://", "//")):
                continue
            # 清理转义符 + 长度限制
            route = route.replace('\\"', '').replace("\\'", '').replace('\\', '')
            if route.count('/') > 8 or len(route) > 120:
                continue
            routes.add(route)
    return list(routes)


def _clean_url_escapes(url: str) -> str:
    """清理 URL 里的 JS 转义字符"""
    if not url:
        return url
    return (url.replace('\\"', "")
              .replace("\\'", "")
              .replace("\\\\", "/")
              .replace("\\", "/"))


def _is_static_resource(path: str) -> bool:
    """路径末段是静态资源"""
    if not path:
        return False
    last = path.rstrip("/").split("/")[-1].lower()
    return any(last.endswith(ext) for ext in STATIC_EXTENSIONS)


def is_sensitive(url: str) -> bool:
    """敏感路径检测（严格模式）：
    - 先清理转义字符
    - 静态资源直接排除
    - 只匹配路径段（.git/.env 这类以点开头的关键词特殊处理）
    """
    url = _clean_url_escapes(url)
    if not url:
        return False
    # 含转义符/引号的 URL 一律视为误报（几乎都是 JS 字符串未清理干净）
    if any(c in url for c in ('\\', '"', "'")):
        return False
    try:
        parsed = urlparse(url)
    except Exception:
        return False
    path = (parsed.path or "").lower()
    if not path or path == "/":
        return False
    if _is_static_resource(path):
        return False
    segments = [s for s in path.split("/") if s]
    for seg in segments:
        for kw in SENSITIVE_KEYWORDS:
            if kw.startswith("."):
                # .git / .env / .bak / .sql 等：段以点开头且包含关键词
                if seg == kw[1:] or seg.startswith(kw[1:]):
                    return True
            else:
                if kw in seg:
                    return True
    return False


def is_high_risk(url: str) -> bool:
    """高风险路径检测（严格模式）"""
    url = _clean_url_escapes(url)
    if not url:
        return False
    try:
        parsed = urlparse(url)
    except Exception:
        return False
    path = (parsed.path or "").lower()
    if not path or _is_static_resource(path):
        return False
    segments = [s for s in path.split("/") if s]
    for seg in segments:
        for kw in HIGH_RISK_KEYWORDS:
            if kw.startswith("."):
                if seg == kw[1:] or seg.startswith(kw[1:]):
                    return True
            else:
                if kw in seg:
                    return True
    return False


def parse_page(url: str, html: str) -> Dict[str, Any]:
    out = {
        "url": url, "title": "", "links": [], "js_files": [],
        "forms": [], "api_routes": [], "sensitive_paths": [], "comments": [],
    }
    if not html:
        return out
    # 拒绝 JSON / 数组内容（避免把 API 响应误当 HTML 解析，产生畸形链接）
    stripped = html.lstrip()
    if stripped.startswith(("{", "[")):
        return out
    try:
        soup = BeautifulSoup(html, "lxml")
    except Exception:
        try:
            soup = BeautifulSoup(html, "html.parser")
        except Exception:
            return out

    title_tag = soup.find("title")
    if title_tag:
        out["title"] = title_tag.get_text(strip=True)[:200]

    seen = set()
    for tag_name, attr in LINK_ATTRS:
        for el in soup.find_all(tag_name):
            value = el.get(attr)
            if not value or not isinstance(value, str):
                continue
            abs_url = urljoin(url, value.strip())
            if not abs_url or abs_url in seen:
                continue
            seen.add(abs_url)
            out["links"].append(abs_url)
            if tag_name == "script" and attr == "src":
                out["js_files"].append(abs_url)
            if is_sensitive(abs_url):
                out["sensitive_paths"].append({
                    "url": abs_url,
                    "risk": "HIGH" if is_high_risk(abs_url) else "MEDIUM",
                })

    for form in soup.find_all("form"):
        action = form.get("action") or url
        method = (form.get("method") or "GET").upper()
        inputs = []
        for inp in form.find_all(["input", "select", "textarea"]):
            name = inp.get("name")
            if name:
                inputs.append({"name": name, "type": inp.get("type") or inp.name})
        out["forms"].append({
            "action": urljoin(url, action), "method": method,
            "inputs": inputs[:30],
        })

    for script in soup.find_all("script"):
        if script.string:
            for route in extract_api_routes(script.string):
                out["api_routes"].append({"path": route, "source": "inline_js"})

    for c in soup.find_all(string=lambda t: isinstance(t, Comment)):
        text = str(c).strip()
        if text and len(text) < 500:
            out["comments"].append(text)

    return out


class Fetcher:
    def __init__(self, timeout: float, concurrency: int, user_agent: str,
                 verify_ssl: bool = False, allow_internal: bool = False):
        self.timeout = timeout
        self.max_concurrency = concurrency
        self.user_agent = user_agent
        self.verify_ssl = verify_ssl
        self.allow_internal = allow_internal
        self._sem = asyncio.Semaphore(concurrency)
        self._session: Optional[aiohttp.ClientSession] = None
        self._host_last: Dict[str, float] = {}
        self._host_locks: Dict[str, asyncio.Lock] = {}

    async def __aenter__(self):
        connector = aiohttp.TCPConnector(
            ssl=self.verify_ssl, limit=self.max_concurrency,
            ttl_dns_cache=300,
        )
        self._session = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=self.timeout),
            headers={"User-Agent": self.user_agent, "Accept": "*/*"},
            connector=connector,
        )
        return self

    async def __aexit__(self, *args):
        if self._session:
            await self._session.close()

    async def fetch(self, url: str) -> Dict[str, Any]:
        result = {
            "url": url, "final_url": url, "status": 0, "content_type": "",
            "content_length": 0, "text": "", "error": None, "elapsed": 0.0,
        }
        ok, reason = validate_url_safety(url, allow_internal=self.allow_internal)
        if not ok:
            result["error"] = f"ssrf_blocked: {reason}"
            return result

        host = urlparse(url).hostname or ""
        async with self._sem:
            await self._respect_interval(host)
            start = time.time()
            try:
                async with self._session.get(url, allow_redirects=True) as resp:
                    result["status"] = resp.status
                    result["final_url"] = str(resp.url)
                    result["content_type"] = resp.headers.get("Content-Type", "")
                    body = await self._read_limited(resp)
                    result["content_length"] = len(body)
                    ct = result["content_type"].lower()
                    if not ct or any(t in ct for t in
                                     ("text/", "json", "xml", "javascript", "xhtml")):
                        charset = resp.charset or "utf-8"
                        try:
                            result["text"] = body.decode(charset, errors="ignore")
                        except Exception:
                            result["text"] = body.decode("utf-8", errors="ignore")
            except asyncio.TimeoutError:
                result["error"] = "timeout"
            except aiohttp.ClientError as e:
                result["error"] = f"client_error: {type(e).__name__}"
            except Exception as e:
                result["error"] = f"{type(e).__name__}: {e}"
            result["elapsed"] = round(time.time() - start, 3)
        return result

    async def _read_limited(self, resp) -> bytes:
        chunks, total = [], 0
        async for chunk in resp.content.iter_chunked(8192):
            chunks.append(chunk)
            total += len(chunk)
            if total >= MAX_BODY_BYTES:
                break
        return b"".join(chunks)

    async def _respect_interval(self, host: str):
        if not host or PER_HOST_INTERVAL <= 0:
            return
        lock = self._host_locks.setdefault(host, asyncio.Lock())
        async with lock:
            last = self._host_last.get(host, 0.0)
            wait = PER_HOST_INTERVAL - (time.time() - last)
            if wait > 0:
                await asyncio.sleep(wait)
            self._host_last[host] = time.time()


async def crawl(
    seed_url: str,
    max_depth: int = DEFAULT_MAX_DEPTH,
    max_urls: int = DEFAULT_MAX_URLS,
    concurrency: int = DEFAULT_CONCURRENCY,
    timeout: float = DEFAULT_TIMEOUT,
    user_agent: str = DEFAULT_UA,
    respect_robots: bool = True,
    follow_external: bool = False,
    verify_ssl: bool = False,
    allow_internal: bool = False,
    verbose: bool = True,
) -> Dict[str, Any]:
    normalized_seed = normalize_url(seed_url)
    if not normalized_seed:
        return {"error": "invalid_seed_url", "seed_url": seed_url}

    target_domain = extract_domain(normalized_seed)

    print(f"[*] 种子 URL: {normalized_seed}")
    print(f"[*] 目标域名: {target_domain}")
    print(f"[*] 深度: {max_depth}  最大 URL: {max_urls}  并发: {concurrency}")
    print(f"[*] robots.txt: {'遵守' if respect_robots else '忽略'}  "
          f"外链: {'跟随' if follow_external else '不跟随'}")
    print("-" * 60)

    robots_parser: Optional[RobotFileParser] = None
    if respect_robots:
        try:
            parts = urlparse(normalized_seed)
            robots_url = f"{parts.scheme}://{parts.netloc}/robots.txt"
            ok, _ = validate_url_safety(robots_url, allow_internal=allow_internal)
            if ok:
                async with aiohttp.ClientSession(
                    timeout=aiohttp.ClientTimeout(total=timeout)
                ) as s:
                    async with s.get(robots_url) as r:
                        if r.status == 200:
                            text = await r.text(errors="ignore")
                            rp = RobotFileParser()
                            rp.parse(text.splitlines())
                            robots_parser = rp
                            print(f"[*] 已加载 robots.txt ({len(text)} 字节)")
        except Exception as e:
            print(f"[!] robots.txt 加载失败: {e}")

    visited: Set[str] = set()
    queue: deque = deque()
    queue.append((normalized_seed, 0, None))
    visited.add(url_hash(normalized_seed))

    pages: List[Dict[str, Any]] = []
    findings: List[Dict[str, Any]] = []
    api_routes_all: List[Dict[str, Any]] = []
    sensitive_all: List[Dict[str, Any]] = []
    js_files_all: Set[str] = set()

    start = time.time()
    crawled = 0
    error_count = 0

    async with Fetcher(timeout, concurrency, user_agent, verify_ssl,
                       allow_internal=allow_internal) as fetcher:
        while queue and crawled < max_urls:
            batch_size = min(concurrency, max_urls - crawled, len(queue))
            batch: List[Tuple[str, int, Optional[str]]] = []
            for _ in range(batch_size):
                if not queue:
                    break
                batch.append(queue.popleft())

            tasks, valid = [], []
            for url, depth, parent in batch:
                if robots_parser:
                    try:
                        if not robots_parser.can_fetch("*", url):
                            continue
                    except Exception:
                        pass
                tasks.append(fetcher.fetch(url))
                valid.append((url, depth, parent))

            if not tasks:
                continue

            results = await asyncio.gather(*tasks, return_exceptions=True)

            for (url, depth, parent), fr in zip(valid, results):
                if not isinstance(fr, dict):
                    continue
                crawled += 1
                status = fr.get("status", 0)
                err = fr.get("error")

                if verbose and (crawled % 10 == 0 or crawled <= 5):
                    mark = "OK" if not err and 200 <= status < 400 else "!!"
                    print(f"  [{crawled:>4}/{max_urls}] {mark} "
                          f"{status:>3} d={depth} {url[:80]}")

                page_info = {
                    "url": url, "final_url": fr["final_url"], "depth": depth,
                    "status": status, "content_type": fr["content_type"],
                    "content_length": fr["content_length"],
                    "elapsed": fr["elapsed"],
                }
                if err:
                    page_info["error"] = err
                    error_count += 1
                pages.append(page_info)

                text = fr.get("text", "")
                if err or not text or not (200 <= status < 400):
                    continue

                parsed = parse_page(fr["final_url"], text)
                page_info["title"] = parsed["title"]

                for api in parsed["api_routes"]:
                    findings.append({
                        "type": "API", "value": api["path"],
                        "source": fr["final_url"], "risk": "MEDIUM",
                        "extra": {"origin": api["source"]},
                    })
                    api_routes_all.append(api)

                for sp in parsed["sensitive_paths"]:
                    findings.append({
                        "type": "SENSITIVE", "value": sp["url"],
                        "source": url, "risk": sp["risk"], "extra": {},
                    })
                    sensitive_all.append(sp)

                for js in parsed["js_files"]:
                    if js not in js_files_all:
                        js_files_all.add(js)
                        findings.append({
                            "type": "JS", "value": js, "source": url,
                            "risk": "INFO", "extra": {},
                        })

                for form in parsed["forms"]:
                    findings.append({
                        "type": "FORM", "value": form["action"],
                        "source": url, "risk": "INFO",
                        "extra": {"method": form["method"],
                                  "inputs": form["inputs"]},
                    })

                for c in parsed["comments"]:
                    findings.append({
                        "type": "COMMENT", "value": c[:500],
                        "source": url, "risk": "INFO", "extra": {},
                    })

                for link in parsed["links"]:
                    norm = normalize_url(link, base=fr["final_url"])
                    if not norm:
                        continue
                    h = url_hash(norm)
                    if h in visited:
                        continue
                    if not follow_external and target_domain:
                        if not is_same_domain(norm, target_domain):
                            continue
                    if depth + 1 > max_depth:
                        continue
                    if len(visited) >= max_urls * 2:
                        break
                    visited.add(h)
                    queue.append((norm, depth + 1, url))

        # ===== 阶段 2：下载 JS 文件并提取 API 路由 =====
        if js_files_all:
            print("-" * 60)
            js_list = list(js_files_all)[:50]
            print(f"[*] 阶段2：下载并解析 {len(js_list)} 个 JS 文件，提取 API 路由...")
            js_tasks = [fetcher.fetch(u) for u in js_list]
            js_results = await asyncio.gather(*js_tasks, return_exceptions=True)
            api_found = set()
            for js_url, jr in zip(js_list, js_results):
                if not isinstance(jr, dict) or jr.get("error") or not jr.get("text"):
                    continue
                for route in extract_api_routes(jr["text"]):
                    if route in api_found:
                        continue
                    api_found.add(route)
                    findings.append({
                        "type": "API", "value": route,
                        "source": js_url, "risk": "MEDIUM",
                        "extra": {"origin": "js_file"},
                    })
                    api_routes_all.append({
                        "path": route, "source": js_url, "origin": "js_file",
                    })
            print(f"  [OK] 从 JS 文件中提取到 {len(api_found)} 个 API 路由")

        # ===== 阶段 3：把 JS 中提取的路由入队并爬取一轮 =====
        if api_routes_all:
            route_candidates = set()
            for api in api_routes_all:
                path = api.get("path", "")
                if not path or not path.startswith("/"):
                    continue
                # 过滤模板/参数化路径（含 { } : * ? # 或 < >）
                if any(c in path for c in ("{", "}", ":", "*", "<", ">", "?", "#")):
                    continue
                if len(path) > 200:
                    continue
                route_candidates.add(path)

            new_urls = []
            for path in route_candidates:
                full_url = urljoin(normalized_seed, path)
                norm = normalize_url(full_url)
                if not norm:
                    continue
                h = url_hash(norm)
                if h in visited:
                    continue
                if not is_same_domain(norm, target_domain):
                    continue
                visited.add(h)
                new_urls.append(norm)

            print("-" * 60)
            print(f"[*] 阶段3：从 JS 路由入队并爬取 {len(new_urls)} 个新 URL...")

            if new_urls and crawled < max_urls:
                new_urls = new_urls[:max_urls - crawled]
                tasks = [fetcher.fetch(u) for u in new_urls]
                results = await asyncio.gather(*tasks, return_exceptions=True)

                for url, fr in zip(new_urls, results):
                    if not isinstance(fr, dict):
                        continue
                    crawled += 1
                    status = fr.get("status", 0)
                    err = fr.get("error")

                    if is_sensitive(url):
                        risk = "HIGH" if is_high_risk(url) else "MEDIUM"
                        findings.append({
                            "type": "SENSITIVE", "value": url,
                            "source": "js_route",
                            "risk": risk,
                            "extra": {"status": status},
                        })
                        sensitive_all.append({"url": url, "risk": risk})

                    if verbose:
                        mark = "OK" if not err and 200 <= status < 400 else "!!"
                        print(f"  [{crawled:>4}/{max_urls}] {mark} "
                              f"{status:>3} d=1 {url[:80]}")

                    page_info = {
                        "url": url, "final_url": fr["final_url"], "depth": 1,
                        "status": status, "content_type": fr["content_type"],
                        "content_length": fr["content_length"],
                        "elapsed": fr["elapsed"],
                    }
                    if err:
                        page_info["error"] = err
                        error_count += 1
                    pages.append(page_info)

                    text = fr.get("text", "")
                    if err or not text or not (200 <= status < 400):
                        continue

                    parsed = parse_page(fr["final_url"], text)
                    page_info["title"] = parsed["title"]

                    for sp in parsed["sensitive_paths"]:
                        findings.append({
                            "type": "SENSITIVE", "value": sp["url"],
                            "source": url, "risk": sp["risk"], "extra": {},
                        })
                        sensitive_all.append(sp)

    elapsed = round(time.time() - start, 2)
    result = {
        "seed_url": normalized_seed,
        "target_domain": target_domain,
        "total_urls_discovered": len(visited),
        "crawled_urls": crawled,
        "error_count": error_count,
        "max_depth": max_depth,
        "max_depth_reached": max((p.get("depth", 0) for p in pages), default=0),
        "elapsed_seconds": elapsed,
        "findings_summary": {
            "API": sum(1 for f in findings if f["type"] == "API"),
            "JS": sum(1 for f in findings if f["type"] == "JS"),
            "FORM": sum(1 for f in findings if f["type"] == "FORM"),
            "SENSITIVE": sum(1 for f in findings if f["type"] == "SENSITIVE"),
            "COMMENT": sum(1 for f in findings if f["type"] == "COMMENT"),
        },
        "pages": pages,
        "findings": findings,
        "api_routes": api_routes_all,
        "sensitive_paths": sensitive_all,
        "js_files": sorted(js_files_all),
    }
    return result


def main():
    parser = argparse.ArgumentParser(description="Sentinel-X 独立安全爬虫")
    parser.add_argument("target")
    parser.add_argument("-d", "--depth", type=int, default=DEFAULT_MAX_DEPTH)
    parser.add_argument("-n", "--max-urls", type=int, default=DEFAULT_MAX_URLS)
    parser.add_argument("-c", "--concurrency", type=int, default=DEFAULT_CONCURRENCY)
    parser.add_argument("-t", "--timeout", type=float, default=DEFAULT_TIMEOUT)
    parser.add_argument("-o", "--output", type=str, default=None)
    parser.add_argument("--ua", type=str, default=DEFAULT_UA)
    parser.add_argument("--no-robots", action="store_true")
    parser.add_argument("--follow-external", action="store_true")
    parser.add_argument("--verify-ssl", action="store_true")
    parser.add_argument("--allow-internal", action="store_true", help="允许访问内网IP，仅测试用")
    parser.add_argument("-q", "--quiet", action="store_true")

    args = parser.parse_args()

    print("=" * 60)
    print(" Sentinel-X 独立安全爬虫")
    print("=" * 60)

    try:
        result = asyncio.run(crawl(
            seed_url=args.target,
            max_depth=args.depth,
            max_urls=args.max_urls,
            concurrency=args.concurrency,
            timeout=args.timeout,
            user_agent=args.ua,
            respect_robots=not args.no_robots,
            follow_external=args.follow_external,
            verify_ssl=args.verify_ssl,
            allow_internal=args.allow_internal,
            verbose=not args.quiet,
        ))
    except KeyboardInterrupt:
        print("\n[!] 用户中断")
        sys.exit(130)

    print("-" * 60)
    print("[✓] 爬取完成")
    print(f"    发现 URL:  {result.get('total_urls_discovered', 0)}")
    print(f"    已爬取:    {result.get('crawled_urls', 0)}")
    print(f"    失败:      {result.get('error_count', 0)}")
    print(f"    耗时:      {result.get('elapsed_seconds', 0)} 秒")
    summary = result.get("findings_summary", {})
    print(f"    发现汇总:  API={summary.get('API', 0)}  "
          f"JS={summary.get('JS', 0)}  FORM={summary.get('FORM', 0)}  "
          f"SENSITIVE={summary.get('SENSITIVE', 0)}  "
          f"COMMENT={summary.get('COMMENT', 0)}")

    findings = result.get("findings", [])
    if findings:
        print("-" * 60)
        print("[*] 关键发现（前 30 条）:")
        for f in findings[:30]:
            print(f"    [{f['type']:<9}] [{f['risk']:<6}] {f['value'][:100]}")

    if args.output:
        output_path = args.output
    else:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        domain = result.get("target_domain", "unknown").replace(":", "_")
        output_path = f"crawl_{domain}_{ts}.json"

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2, default=str)
    print("-" * 60)
    print(f"[✓] 结果已保存: {output_path}")


if __name__ == "__main__":
    main()
