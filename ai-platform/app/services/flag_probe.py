"""flag 主动探测（FLAG）：拿到登录态后主动去找 flag/敏感文件，而不是等它出现。

探测清单（按常见度排序，与 Phase-3 规格一致）
    1. /flag              web
    2. /flag.txt          web
    3. /robots.txt        web
    4. /sitemap.xml       web
    5. ./flag             本地文件（相对 local_roots）
    6. /tmp/flag          本地文件（相对 local_roots，去掉前导 /）
    7. 环境变量           FLAG / CTF_FLAG / GZCTF_FLAG / AIAS_FLAG / FLAG_VALUE
    8. 响应头             X-Flag / X-CTF-Flag / Flag
    9. HTML/JS 注释       页面里的 <!-- --> /* */ // 注释

每探测一处都会落一条 {location, result}（result=hit|miss|error），命中即停；
全失败时返回完整清单（>=5 项），绝不编造命中。

强特征 vs 弱特征（防误报的唯一定义）
    强：FLAG{...}、DASCTF{...}、任意大写标签{...}、flag=<>=8 位值>
    弱：只出现 "flag" 这个词（"the flag is not here"、`X-Flag: none`、
        `flag parsing disabled`、`flags: []`）——一律不算命中
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

import httpx

# ---------------------------------------------------------------------------
# 探测清单默认值
# ---------------------------------------------------------------------------
DEFAULT_WEB_PATHS: tuple[str, ...] = ("/flag", "/flag.txt", "/robots.txt", "/sitemap.xml")
DEFAULT_FILE_PATHS: tuple[str, ...] = ("./flag", "/tmp/flag", "./flag.txt")
DEFAULT_ENV_KEYS: tuple[str, ...] = ("FLAG", "CTF_FLAG", "GZCTF_FLAG", "AIAS_FLAG", "FLAG_VALUE")
DEFAULT_HEADER_KEYS: tuple[str, ...] = ("x-flag", "x-ctf-flag", "flag")
DEFAULT_PAGE_PATHS: tuple[str, ...] = ("/", "/dashboard")

MAX_BODY = 200_000
MAX_FILE = 64_000

# ---------------------------------------------------------------------------
# 强特征
# ---------------------------------------------------------------------------
_BRACED_RE = re.compile(
    r"(?:"
    r"flag|FLAG|Flag|FLG|KEY|CTF|ctf|DASCTF|JDHflag|HTB|NSSCTF|ISCC|SYC|GZCTF"
    r")\{[^{}\r\n:]{3,120}\}"
    r"|"
    r"(?<![A-Za-z0-9_])[A-Z][A-Z0-9_]{1,15}\{[^{}\r\n:]{4,120}\}"
)
_KV_RE = re.compile(r"\bflag\s*[=:]\s*[\"']?([A-Za-z0-9_\-]{8,})", re.IGNORECASE)

# 这些"值"看起来像 flag 字段但其实是开关/占位符，判为弱特征
WEAK_VALUES: frozenset[str] = frozenset(
    {
        "none",
        "null",
        "false",
        "true",
        "disabled",
        "enabled",
        "empty",
        "unknown",
        "missing",
        "required",
        "optional",
        "defined",
        "undefined",
        "notfound",
        "not_found",
        "placeholder",
        "changeme",
        "example",
        "redacted",
        "hidden",
    }
)

_COMMENT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("html", re.compile(r"<!--(.*?)-->", re.DOTALL)),
    ("block", re.compile(r"/\*(.*?)\*/", re.DOTALL)),
    ("line", re.compile(r"(?://|#)\s*(.+)")),
)


def find_flag(text: str) -> tuple[str, str] | None:
    """只认强特征：返回 (命中原文, 模式名) 或 None。"""
    if not text:
        return None
    match = _BRACED_RE.search(text)
    if match:
        return match.group(0), "braced"
    for candidate in _KV_RE.finditer(text):
        value = (candidate.group(1) or "").strip()
        if len(value) >= 8 and value.lower() not in WEAK_VALUES:
            return candidate.group(0), "key_value"
    return None


def looks_like_flag(value: str) -> bool:
    """单个值（响应头/环境变量）是否算强特征。"""
    text = str(value or "").strip()
    if not text or text.lower() in WEAK_VALUES:
        return False
    if _BRACED_RE.search(text):
        return True
    if len(text) >= 12 and re.fullmatch(r"[A-Za-z0-9_\-+/=]{12,}", text):
        return True
    return False


def extract_comments(html: str) -> list[tuple[str, str]]:
    """抽取页面注释，返回 [(kind, comment_body)]。"""
    out: list[tuple[str, str]] = []
    for kind, pattern in _COMMENT_PATTERNS:
        for match in pattern.finditer(html or ""):
            body = (match.group(1) or "").strip()
            if body:
                out.append((kind, body))
    return out


# ---------------------------------------------------------------------------
# 探测结果
# ---------------------------------------------------------------------------
@dataclass
class ProbeResult:
    location: str
    kind: str
    result: str  # hit | miss | error
    status: int | None = None
    match: str | None = None
    evidence: str = ""

    def as_dict(self) -> dict:
        payload = {"location": self.location, "kind": self.kind, "result": self.result}
        if self.status is not None:
            payload["status"] = self.status
        if self.match:
            payload["match"] = self.match
        if self.evidence:
            payload["evidence"] = self.evidence[:300]
        return payload


class FlagProbe:
    """对一个 base_url 跑完整探测清单。client 可注入（带登录态 cookie）。"""

    def __init__(
        self,
        base_url: str,
        *,
        client: httpx.Client | None = None,
        headers: Mapping[str, str] | None = None,
        cookies: Mapping[str, str] | None = None,
        local_roots: Iterable[str | Path] | None = None,
        env: Mapping[str, str] | None = None,
        web_paths: Iterable[str] = DEFAULT_WEB_PATHS,
        file_paths: Iterable[str] = DEFAULT_FILE_PATHS,
        env_keys: Iterable[str] = DEFAULT_ENV_KEYS,
        header_keys: Iterable[str] = DEFAULT_HEADER_KEYS,
        page_paths: Iterable[str] = DEFAULT_PAGE_PATHS,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._client = client
        self._owns_client = client is None
        self.headers = dict(headers or {})
        self.cookies = dict(cookies or {})
        self.local_roots = [Path(root) for root in (local_roots or [Path.cwd()])]
        self.env = dict(env if env is not None else os.environ)
        self.web_paths = tuple(web_paths)
        self.file_paths = tuple(file_paths)
        self.env_keys = tuple(env_keys)
        self.header_keys = tuple(header_keys)
        self.page_paths = tuple(page_paths)
        # 会话 cookie 装到 client 上（httpx 已弃用"每次请求带 cookies="）。
        # 注入的 client 会被就地更新：调用方传 client 就是为了让探测器复用同一会话。
        if self._client is not None and self.cookies:
            self._client.cookies.update(self.cookies)

    # -- http ---------------------------------------------------------------
    @property
    def client(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(
                timeout=10.0,
                trust_env=False,
                follow_redirects=True,
                cookies=self.cookies,
            )
        return self._client

    def close(self) -> None:
        if self._owns_client and self._client is not None:
            self._client.close()
            self._client = None

    def __enter__(self) -> "FlagProbe":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _get(self, path: str) -> httpx.Response | None:
        try:
            return self.client.get(self.base_url + path, headers=self.headers)
        except Exception:  # noqa: BLE001 - 网络错误算 miss，不中断整轮探测
            return None

    # -- 各类探测 -----------------------------------------------------------
    def _probe_web(self, path: str) -> ProbeResult:
        resp = self._get(path)
        if resp is None:
            return ProbeResult(location=path, kind="web", result="error")
        found = find_flag(resp.text)
        if found:
            return ProbeResult(
                location=path,
                kind="web",
                result="hit",
                status=resp.status_code,
                match=found[0],
                evidence=f"GET {path} -> {resp.status_code}, pattern={found[1]}",
            )
        return ProbeResult(
            location=path,
            kind="web",
            result="miss",
            status=resp.status_code,
            evidence=f"GET {path} -> {resp.status_code}, no strong flag pattern",
        )

    def _local_candidates(self, rel: str) -> list[Path]:
        cleaned = str(rel).replace("\\", "/").lstrip("./").lstrip("/")
        if not cleaned:
            return []
        candidate = Path(cleaned)
        if ".." in candidate.parts:
            return []
        return [root / candidate for root in self.local_roots]

    def _probe_file(self, rel: str) -> ProbeResult:
        for candidate in self._local_candidates(rel):
            try:
                if not candidate.is_file():
                    continue
                text = candidate.read_text("utf-8", errors="replace")[:MAX_FILE]
            except OSError:
                continue
            found = find_flag(text)
            if found:
                return ProbeResult(
                    location=rel,
                    kind="file",
                    result="hit",
                    match=found[0],
                    evidence=f"read {candidate.as_posix()}, pattern={found[1]}",
                )
            return ProbeResult(
                location=rel,
                kind="file",
                result="miss",
                evidence=f"read {candidate.as_posix()}, no strong flag pattern",
            )
        return ProbeResult(location=rel, kind="file", result="miss", evidence="file absent")

    def _probe_env(self, key: str) -> ProbeResult:
        value = self.env.get(key)
        if value is None:
            return ProbeResult(location=f"env:{key}", kind="env", result="miss",
                               evidence="variable unset")
        if looks_like_flag(value):
            return ProbeResult(
                location=f"env:{key}",
                kind="env",
                result="hit",
                match=value.strip(),
                evidence=f"env {key} satisfies strong flag profile",
            )
        return ProbeResult(location=f"env:{key}", kind="env", result="miss",
                           evidence=f"env {key} set but value is too weak/generic")

    def _probe_headers(self) -> list[ProbeResult]:
        resp = self._get(self.page_paths[0] if self.page_paths else "/")
        if resp is None:
            return [ProbeResult(location="header:<all>", kind="header", result="error")]
        out: list[ProbeResult] = []
        for key in self.header_keys:
            value = resp.headers.get(key)
            location = f"header:{key}"
            if value is None:
                out.append(ProbeResult(location=location, kind="header", result="miss",
                                       evidence="header absent"))
                continue
            if looks_like_flag(value):
                out.append(
                    ProbeResult(
                        location=location,
                        kind="header",
                        result="hit",
                        status=resp.status_code,
                        match=value.strip(),
                        evidence=f"GET / -> {resp.status_code} header {key} looks like a flag",
                    )
                )
            else:
                out.append(
                    ProbeResult(
                        location=location,
                        kind="header",
                        result="miss",
                        status=resp.status_code,
                        evidence=f"GET / -> {resp.status_code} header {key} is weak/generic",
                    )
                )
        return out

    def _probe_comments(self) -> list[ProbeResult]:
        out: list[ProbeResult] = []
        for path in self.page_paths:
            resp = self._get(path)
            if resp is None:
                out.append(ProbeResult(location=f"{path}#comment", kind="comment",
                                       result="error"))
                continue
            comments = extract_comments(resp.text)
            location = f"{path}#comment"
            if not comments:
                out.append(ProbeResult(location=location, kind="comment", result="miss",
                                       status=resp.status_code,
                                       evidence=f"GET {path} -> {resp.status_code}, no comments"))
                continue
            hit: tuple[str, str] | None = None
            for kind, body in comments:
                found = find_flag(body)
                if found:
                    hit = found
                    location = f"{path}#comment:{kind}"
                    break
            if hit:
                out.append(
                    ProbeResult(
                        location=location,
                        kind="comment",
                        result="hit",
                        status=resp.status_code,
                        match=hit[0],
                        evidence=f"GET {path} -> {resp.status_code}, comment pattern={hit[1]}",
                    )
                )
            else:
                out.append(
                    ProbeResult(
                        location=location,
                        kind="comment",
                        result="miss",
                        status=resp.status_code,
                        evidence=f"GET {path} -> {resp.status_code}, "
                                 f"{len(comments)} comments without strong pattern",
                    )
                )
        return out

    # -- 主流程 -------------------------------------------------------------
    def run(self, stop_on_hit: bool = True) -> dict:
        tested: list[ProbeResult] = []
        steps = 0
        hit: ProbeResult | None = None

        def take(results: list[ProbeResult]) -> bool:
            nonlocal steps, hit
            for item in results:
                steps += 1
                tested.append(item)
                if item.result == "hit":
                    hit = item
                    return True
            return False

        for path in self.web_paths:
            if take([self._probe_web(path)]) and stop_on_hit:
                break
        if hit is None:
            for rel in self.file_paths:
                if take([self._probe_file(rel)]) and stop_on_hit:
                    break
        if hit is None:
            for key in self.env_keys:
                if take([self._probe_env(key)]) and stop_on_hit:
                    break
        if hit is None:
            take(self._probe_headers())
        if hit is None:
            take(self._probe_comments())

        rows = [item.as_dict() for item in tested]
        by_kind: dict[str, int] = {}
        for item in tested:
            by_kind[item.kind] = by_kind.get(item.kind, 0) + 1
        return {
            "found": hit is not None,
            "flag": hit.match if hit else None,
            "location": hit.location if hit else None,
            "kind": hit.kind if hit else None,
            "steps": steps,
            "probed": len(tested),
            "by_kind": by_kind,
            "tested": rows,
            "missed_locations": [row["location"] for row in rows if row["result"] != "hit"],
        }

    # -- 产物 ---------------------------------------------------------------
    @staticmethod
    def to_events(result: dict) -> list[dict]:
        """每探测一处一条 flag_probe 事件；命中补一条 flag_found。"""
        events = [
            {"type": "flag_probe", "payload": {"location": row["location"],
                                               "result": row["result"]}}
            for row in result.get("tested", [])
        ]
        if result.get("found"):
            events.append(
                {
                    "type": "flag_found",
                    "payload": {
                        "flag": result.get("flag"),
                        "location": result.get("location"),
                        "steps": result.get("steps"),
                    },
                }
            )
        else:
            events.append(
                {
                    "type": "flag_probe_exhausted",
                    "payload": {
                        "probed": result.get("probed", 0),
                        "locations": result.get("missed_locations", []),
                    },
                }
            )
        return events

    @staticmethod
    def to_finding(result: dict) -> dict | None:
        """命中时写成 finding：flag 原文 + 位置 + 请求证据。"""
        if not result.get("found"):
            return None
        evidence = next(
            (row for row in result.get("tested", []) if row.get("result") == "hit"), {}
        )
        return {
            "title": f"flag leaked at {result.get('location')}",
            "severity": "critical",
            "category": "flag_exposure",
            "flag": result.get("flag"),
            "location": result.get("location"),
            "evidence": evidence.get("evidence", ""),
            "steps": result.get("steps"),
        }


def probe_flags(base_url: str, **kwargs: Any) -> dict:
    """便捷入口：一次性跑完并关闭自建 client。"""
    client = kwargs.pop("client", None)
    with FlagProbe(base_url, client=client, **kwargs) as probe:
        return probe.run()
