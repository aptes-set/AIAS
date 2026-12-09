"""来源注册表 + 抓取（P2）。

只列**官方/可公开访问**的来源，优先 API/RSS：
- NVD（CVE 查询）
- GitHub Advisory（生态漏洞）
- CISA KEV（已知被利用）
- OWASP / PortSwigger（方法论，非题解）
- CTF Wiki（机制，非题解）

抓取纪律（§8.2）：遵守 robots、限速、UA 标识、体积上限、超时。
"""
from __future__ import annotations

import logging
import os
import time
import urllib.robotparser
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from urllib.parse import urlparse

from app.knowledge.sources import SOURCES, Source, sources_for  # noqa: F401

import httpx

logger = logging.getLogger(__name__)

UA = "SentinelX-KnowledgeBot/1.0 (+authorized-security-testing)"
TIMEOUT = 10.0
MAX_BYTES = 2_000_000
MIN_INTERVAL_SECONDS = 1.0
_ROBOTS_TTL = timedelta(hours=6)
_ALLOW_INTERNAL = os.getenv("KNOWLEDGE_ALLOW_INTERNAL", "0") == "1"

_robots_cache: dict[str, tuple[datetime, urllib.robotparser.RobotFileParser | None]] = {}
_last_hit: dict[str, float] = {}


@dataclass
class FetchResult:
    url: str
    status: int = 0
    text: str = ""
    content_type: str = ""
    error: str = ""
    fetched_at: str = ""

    @property
    def ok(self) -> bool:
        return self.status == 200 and bool(self.text) and not self.error

    def as_dict(self) -> dict:
        return {
            "url": self.url,
            "status": self.status,
            "content_type": self.content_type,
            "error": self.error,
            "fetched_at": self.fetched_at,
            "bytes": len(self.text or ""),
        }


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def robots_allows(url: str, *, client: httpx.Client) -> bool:
    """robots 不允许就抓不了；取不到 robots 时按允许处理（公开文档站常见）。"""
    parsed = urlparse(url)
    root = f"{parsed.scheme}://{parsed.netloc}"
    cached = _robots_cache.get(root)
    now = datetime.now(timezone.utc)
    if cached and (now - cached[0]) < _ROBOTS_TTL:
        parser = cached[1]
    else:
        parser = None
        try:
            resp = client.get(f"{root}/robots.txt", timeout=TIMEOUT, follow_redirects=True)
            if resp.status_code == 200:
                parser = urllib.robotparser.RobotFileParser()
                parser.parse(resp.text.splitlines())
        except Exception:  # noqa: BLE001
            parser = None
        _robots_cache[root] = (now, parser)
    if parser is None:
        return True
    try:
        return parser.can_fetch(UA, url)
    except Exception:  # noqa: BLE001
        return True


def _throttle(url: str) -> None:
    host = urlparse(url).netloc
    last = _last_hit.get(host, 0.0)
    delta = time.monotonic() - last
    if delta < MIN_INTERVAL_SECONDS:
        time.sleep(MIN_INTERVAL_SECONDS - delta)
    _last_hit[host] = time.monotonic()


def fetch(url: str, *, client: httpx.Client | None = None, respect_robots: bool = True) -> FetchResult:
    """抓一个 URL。失败返回带 ``error`` 的结果，**不抛**。"""
    url = (url or "").strip()
    if not url.startswith(("http://", "https://")):
        return FetchResult(url=url, error="unsupported_scheme", fetched_at=_now())

    host = urlparse(url).netloc.split(":")[0].lower()
    if not _ALLOW_INTERNAL and (host in ("localhost", "127.0.0.1", "::1")
                                or host.endswith(".local") or host.startswith("10.")
                                or host.startswith("192.168.") or host.startswith("169.254.")):
        return FetchResult(url=url, error="internal_target_blocked", fetched_at=_now())

    own_client = client is None
    client = client or httpx.Client(trust_env=False, timeout=TIMEOUT, follow_redirects=True,
                                    headers={"User-Agent": UA})
    try:
        if respect_robots and not robots_allows(url, client=client):
            return FetchResult(url=url, error="robots_disallow", fetched_at=_now())
        _throttle(url)
        resp = client.get(url)
        text = resp.text or ""
        if len(text.encode("utf-8", errors="ignore")) > MAX_BYTES:
            text = text[: MAX_BYTES // 2]
        return FetchResult(
            url=str(resp.url),
            status=resp.status_code,
            text=text,
            content_type=(resp.headers.get("content-type") or "").split(";")[0],
            fetched_at=_now(),
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("knowledge fetch failed url=%s type=%s", url, type(exc).__name__)
        return FetchResult(url=url, error=f"fetch_failed:{type(exc).__name__}", fetched_at=_now())
    finally:
        if own_client:
            client.close()
