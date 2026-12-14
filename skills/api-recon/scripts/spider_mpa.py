"""同源多页站（MPA）只读爬取：BFS 出 URL 图与表单清单。

SPA 时代仍然有一大类目标是服务端渲染的：每个 URL 返回完整 HTML，接口面就写死在
``<form action>`` 与 ``<input name>`` 里。这类站点的接口面**不需要猜**——它是 HTML 里的确定字段，
``status_code`` 也能直接给。所以本脚本只做一件事：把同源的 URL 与表单摊开。

三条硬约束，写在代码里而不是文档里：

1. **只发 GET**：没有 ``--method`` 参数，也不读 ``<form method="post">`` 去跟随提交。
   提交表单是 ``input`` 角色的动作，且会写数据。
2. **同源硬约束**：``--same-origin-only`` 永远为真（不提供关闭开关）。跨域链接只登记不请求。
3. **硬截断**：``--max-urls`` 是总预算，到顶立即停，并在输出里写 ``truncated=true``——
   无限翻页是多页站最常见的预算杀手（``?page=1..99999``）。

输出：

* ``urls.jsonl``：``{"url","status","content_type","bytes","title","depth","src"}``
* ``forms.json``：``{"action","method","inputs":[{"name","type"}],"src"}``

只写 ``--outdir``，不落盘页面全文（全文在 ``bundles/`` 由 Phase 1 单独管，避免两份真相）。
"""

from __future__ import annotations

import argparse
import gzip
import json
import logging
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Sequence

LOGGER = logging.getLogger("api-recon.spider_mpa")

DEFAULT_MAX_URLS = 200
DEFAULT_RATE_MS = 500
DEFAULT_TIMEOUT = 10.0
MAX_BODY_BYTES = 2_000_000

#: 明确不进的路径：登出、删除、导出、支付。这些一请求就改状态。
BLOCKED_PATH_HINTS = ("/logout", "/signout", "/delete", "/remove", "/export", "/pay",
                      "/checkout", "/unsubscribe", "/reset")

#: 常见静态后缀：图片、样式、字体、脚本——不是页面，不进 BFS 队列。
STATIC_SUFFIX = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".ico",
                 ".css", ".js", ".map", ".woff", ".woff2", ".ttf", ".pdf")

TITLE_PATTERN = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


class PageProbe(HTMLParser):
    """抽链接、表单、脚本引用。只用标准库 ``HTMLParser``：不引第三方解析器。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[str] = []
        self.scripts: list[str] = []
        self.forms: list[dict[str, object]] = []
        self._current_form: dict[str, object] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        table = {key.lower(): (value or "") for key, value in attrs}
        if tag == "a" and table.get("href"):
            self.links.append(table["href"])
        elif tag == "script" and table.get("src"):
            self.scripts.append(table["src"])
        elif tag == "form":
            self._current_form = {
                "action": table.get("action", ""),
                "method": (table.get("method") or "get").lower(),
                "inputs": [],
            }
            self.forms.append(self._current_form)
        elif tag in ("input", "select", "textarea") and self._current_form is not None:
            name = table.get("name")
            if name:
                inputs = self._current_form.get("inputs")
                if isinstance(inputs, list):
                    inputs.append({"name": name, "type": table.get("type", tag)})

    def handle_endtag(self, tag: str) -> None:
        if tag == "form":
            self._current_form = None


@dataclass
class SpiderConfig:
    """爬取参数（与命令行一一对应）。"""

    base_url: str
    outdir: Path
    depth: int = 2
    max_urls: int = DEFAULT_MAX_URLS
    rate_ms: int = DEFAULT_RATE_MS
    timeout: float = DEFAULT_TIMEOUT
    cookie: str = ""
    user_agent: str = "MOZILLA_BASELINE"
    stats: dict[str, int] = field(default_factory=dict)


@dataclass
class FetchResult:
    """一次 GET 的结果（不含正文，正文只在解析时短暂存在）。"""

    url: str
    status: int
    content_type: str
    size: int
    title: str
    body: str


def same_origin(base: str, candidate: str) -> bool:
    """同源判定：scheme + host + port 三项全等。"""
    a = urllib.parse.urlsplit(base)
    b = urllib.parse.urlsplit(candidate)
    return (a.scheme, a.netloc) == (b.scheme, b.netloc)


def normalize_url(base: str, href: str) -> str | None:
    """把 ``href`` 归一成绝对 URL；出去的东西一律先过这里。"""
    href = (href or "").strip()
    if not href or href.startswith(("#", "mailto:", "tel:", "javascript:", "data:")):
        return None
    absolute = urllib.parse.urljoin(base, href)
    parts = urllib.parse.urlsplit(absolute)
    if parts.scheme not in ("http", "https"):
        return None
    if parts.path.lower().endswith(STATIC_SUFFIX):
        return None
    if any(hint in parts.path.lower() for hint in BLOCKED_PATH_HINTS):
        return None
    # 去掉 fragment；query 保留（分页、筛选都在 query 上）
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path or "/",
                                    parts.query, ""))


def fetch(url: str, config: SpiderConfig) -> FetchResult | None:
    """发一次 GET。错误一律吞掉并记日志——爬虫不该因为一个 500 就整轮退出。"""
    request = urllib.request.Request(url, method="GET", headers={
        "User-Agent": config.user_agent,
        "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "zh-CN,zh;q=0.9",
    })
    if config.cookie:
        request.add_header("Cookie", config.cookie)
    try:
        with urllib.request.urlopen(request, timeout=config.timeout) as response:
            raw = response.read(MAX_BODY_BYTES)
            status = int(getattr(response, "status", 0) or 0)
            content_type = response.headers.get("Content-Type", "")
            encoding = "gzip" if response.headers.get("Content-Encoding") == "gzip" else ""
    except urllib.error.HTTPError as exc:
        LOGGER.info("HTTP %s %s", exc.code, url)
        body = ""
        try:
            body = exc.read(MAX_BODY_BYTES).decode("utf-8", errors="replace")
        except Exception:  # pragma: no cover - 读错误页失败不影响主流程
            body = ""
        return FetchResult(url=url, status=int(exc.code), content_type="", size=len(body),
                           title=_title_of(body), body=body)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        LOGGER.info("请求失败 %s：%s", url, exc)
        return None
    if encoding == "gzip":
        try:
            raw = gzip.decompress(raw)
        except OSError:  # pragma: no cover
            pass
    body = raw.decode("utf-8", errors="replace")
    return FetchResult(url=url, status=status, content_type=content_type,
                       size=len(raw), title=_title_of(body), body=body)


def _title_of(body: str) -> str:
    match = TITLE_PATTERN.search(body or "")
    if not match:
        return ""
    return re.sub(r"\s+", " ", match.group(1)).strip()[:120]


def crawl(config: SpiderConfig) -> dict[str, int]:
    """BFS：队列 + 访问集 + 预算。到 ``max_urls`` 立即停。"""
    start = normalize_url(config.base_url, "/") or config.base_url
    queue: deque[tuple[str, int]] = deque([(start, 0)])
    visited: set[str] = set()
    stats = {"fetched": 0, "queued": 1, "forms": 0, "links": 0,
             "skipped_cross_origin": 0, "blocked": 0, "truncated": 0}
    config.outdir.mkdir(parents=True, exist_ok=True)
    urls_path = config.outdir / "urls.jsonl"
    forms: list[dict[str, object]] = []

    with urls_path.open("w", encoding="utf-8", newline="\n") as handle:
        while queue and stats["fetched"] < config.max_urls:
            url, depth = queue.popleft()
            if url in visited:
                continue
            visited.add(url)
            if not same_origin(config.base_url, url):
                stats["skipped_cross_origin"] += 1
                continue
            result = fetch(url, config)
            if result is None:
                continue
            stats["fetched"] += 1
            handle.write(json.dumps({
                "url": result.url, "status": result.status,
                "content_type": result.content_type, "bytes": result.size,
                "title": result.title, "depth": depth,
                "src": f"urls.jsonl#L{stats['fetched']}",
            }, ensure_ascii=False) + "\n")
            if "html" not in result.content_type.lower():
                continue
            probe = PageProbe()
            try:
                probe.feed(result.body)
            except Exception as exc:  # pragma: no cover - 畸形 HTML
                LOGGER.warning("HTML 解析失败 %s：%s", url, exc)
                continue
            for form in probe.forms:
                action = normalize_url(url, str(form.get("action") or "")) or url
                inputs = form.get("inputs") or []
                stats["forms"] += 1
                stats["links"] += len(inputs) if isinstance(inputs, list) else 0
                forms.append({"action": action,
                              "method": str(form.get("method") or "get"),
                              "inputs": inputs,
                              "src": f"{result.url}#form{len(forms) + 1}"})
            if depth >= config.depth:
                continue
            for href in probe.links:
                target = normalize_url(url, href)
                if target is None:
                    continue
                if not same_origin(config.base_url, target):
                    stats["skipped_cross_origin"] += 1
                    continue
                if target in visited:
                    continue
                if stats["fetched"] + len(queue) >= config.max_urls:
                    stats["truncated"] = 1
                    continue
                queue.append((target, depth + 1))
                stats["queued"] += 1
            time.sleep(max(0, config.rate_ms) / 1000.0)
    (config.outdir / "forms.json").write_text(
        json.dumps({"forms": forms, "truncated": bool(stats["truncated"])},
                   ensure_ascii=False, indent=2), encoding="utf-8")
    config.stats.update(stats)
    return stats


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="spider_mpa.py",
        description="同源多页站只读 BFS 爬取（仅 GET，硬截断 max-urls）",
    )
    parser.add_argument("--base-url", required=True, help="起点 URL（BASE_URL）")
    parser.add_argument("--outdir", required=True, help="输出目录（OUTDIR）")
    parser.add_argument("--depth", type=int, default=2, help="BFS 深度，默认 2")
    parser.add_argument("--max-urls", type=int, default=DEFAULT_MAX_URLS, help="总 URL 预算")
    parser.add_argument("--rate-ms", type=int, default=DEFAULT_RATE_MS, help="请求间隔（毫秒）")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, help="单请求超时（秒）")
    parser.add_argument("--cookie", default="", help="会话凭据（COOKIE 占位符，可留空）")
    parser.add_argument("--user-agent", default="MOZILLA_BASELINE", help="固定 UA，保证可比")
    parser.add_argument("--log-level", default="INFO")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """入口。退出码：0 正常，2 参数/目录问题，3 零页面。"""
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=str(args.log_level).upper(),
                        format="%(levelname)s %(name)s %(message)s")
    if not str(args.base_url).startswith(("http://", "https://")):
        LOGGER.error("--base-url 必须是 http(s) URL")
        return 2
    config = SpiderConfig(
        base_url=str(args.base_url), outdir=Path(args.outdir),
        depth=max(0, int(args.depth)), max_urls=max(1, int(args.max_urls)),
        rate_ms=max(0, int(args.rate_ms)), timeout=max(1.0, float(args.timeout)),
        cookie=str(args.cookie), user_agent=str(args.user_agent),
    )
    stats = crawl(config)
    LOGGER.info("爬完：fetched=%d forms=%d truncated=%s cross_origin_skipped=%d",
                stats["fetched"], stats["forms"], bool(stats["truncated"]),
                stats["skipped_cross_origin"])
    return 0 if stats["fetched"] else 3


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
