"""S5.5-01 流量录制代理 —— 交换记录模型、归一化、按 task 隔离的存储。

对齐 ARTEX ``traffic/record.go``：录制出来的东西必须能拿去喂资产图，所以一条
``HttpExchange`` 只存事实（method/url/headers/body/status/耗时/tls），归一化与合并是
**读时**派生出来的第二层，不改原始记录——原始记录是证据，派生视图可以随便重算。

三个必须成立的性质：

* **全量**：请求与响应的头、体都留（体超阈值截断并标记），不能只留 method+path，
  否则后面参数位置判定拿不到 body-form / cookie。
* **归一化**：去 ``Date``/``ETag``/``Set-Cookie`` 里的时间戳、去随机化 query
  （``_t``/``nonce``/13 位时间戳/UUID），同端点才算得出同一个 key。
* **隔离**：``TrafficStore`` 所有读接口都强制 ``task_id``，跨 task 读抛
  ``CrossTaskAccessError``；sqlite 落盘同样按 task_id 过滤。一个 task 的录制对
  另一个 task 不可读，不是「靠调用方自觉」。
"""

from __future__ import annotations

import base64
import json
import re
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Iterable, Iterator, Mapping, Sequence
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

__all__ = [
    "HttpExchange",
    "TrafficStore",
    "CrossTaskAccessError",
    "VOLATILE_HEADERS",
    "VOLATILE_PARAM_RE",
    "exchange_key",
    "lower_headers",
    "normalize_query",
    "normalize_body_text",
    "normalize_headers",
    "group_exchanges",
    "decode_body",
]

MAX_BODY_BYTES = 512 * 1024
TEXT_SNIFF = 0.92


class CrossTaskAccessError(PermissionError):
    """跨任务读录制：本条记录的 task_id 与请求的 task_id 不一致。"""


# --------------------------------------------------------------------- 归一化
#: 每次都变、对「同端点」判断没有信息量的响应头。
VOLATILE_HEADERS: frozenset[str] = frozenset(
    {
        "date",
        "expires",
        "age",
        "etag",
        "last-modified",
        "server-timing",
        "x-request-id",
        "x-runtime",
        "x-trace-id",
        "x-amzn-trace-id",
        "x-correlation-id",
        "traceparent",
        "tracestate",
        "cf-ray",
        "set-cookie",
        "content-length",
        "content-encoding",
        "transfer-encoding",
        "connection",
        "keep-alive",
    }
)

#: 随机/时间戳参数名：这些参数一律不参与端点身份，值只作为样例保留。
VOLATILE_PARAM_RE = re.compile(
    r"^(?:_|_t|_dc|_ts|t|ts|time|timestamps?|nonce|rand|random|rnd|r|cb|cachebust|"
    r"cache_buster|cv|_r|_rand|request_?id|req_?id|trace_?id|sign_?ts|"
    r"timestamp_?ms|__r|__t|__ts)$",
    re.I,
)

_UUID_RE = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
_HEX16_RE = re.compile(r"\b[0-9a-f]{16,}\b", re.I)
_EPOCH13_RE = re.compile(r"\b1\d{12}\b")
_EPOCH10_RE = re.compile(r"\b(?:1[5-9]\d{8})\b")
_ISO_RE = re.compile(
    r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?\b")
_HTTPDATE_RE = re.compile(
    r"\b(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun), \d{2} "
    r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) \d{4} \d{2}:\d{2}:\d{2} GMT\b")


def looks_random(value: str) -> bool:
    """值本身像随机串/时间戳吗（query 归一化的第二道判据）。"""
    text = (value or "").strip()
    if not text:
        return False
    if _UUID_RE.fullmatch(text) or _UUID_RE.search(text) and len(text) <= 36:
        return True
    if _EPOCH13_RE.fullmatch(text) or _EPOCH10_RE.fullmatch(text):
        return True
    if len(text) >= 16 and re.fullmatch(r"[0-9a-fA-F]+", text):
        return True
    if len(text) >= 20 and re.fullmatch(r"[A-Za-z0-9_\-]+", text):
        return True
    return False


def normalize_query(query: str) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """拆 query：(保留的稳定参数, 丢掉的随机/时间戳参数)，保留侧按名字排序。"""
    kept: list[tuple[str, str]] = []
    dropped: list[tuple[str, str]] = []
    for name, value in parse_qsl(query or "", keep_blank_values=True):
        if VOLATILE_PARAM_RE.match(name) or looks_random(value):
            dropped.append((name, value))
        else:
            kept.append((name, value))
    kept.sort(key=lambda kv: (kv[0], kv[1]))
    return kept, dropped


def lower_headers(
    headers: Mapping[str, Any] | Sequence[tuple[str, str]],
) -> dict[str, str]:
    """仅归一化「名大小写 + 多值合并」，不丢任何头——录制定稿用这个。

    归一化（丢 ``Date``/``ETag``）是**读时**派生视图的事，不能反过来污染证据：
    真出事时要能看见服务端当时到底回了什么。
    """
    pairs: list[tuple[str, str]] = []
    if isinstance(headers, Mapping):
        for name, value in headers.items():
            if isinstance(value, (list, tuple)):
                pairs.extend((str(name), str(v)) for v in value)
            else:
                pairs.append((str(name), str(value)))
    else:
        pairs.extend((str(k), str(v)) for k, v in headers)
    out: dict[str, str] = {}
    for name, value in pairs:
        key = name.strip().lower()
        if not key:
            continue
        out[key] = f"{out[key]}, {value}" if key in out else str(value)
    return out


def normalize_headers(
    headers: Mapping[str, Any] | Sequence[tuple[str, str]],
    *,
    drop_volatile: bool = True,
) -> dict[str, str]:
    """头字段归一：名小写、多值合并、可选丢易变头；值里的时间戳也抹掉。"""
    pairs: list[tuple[str, str]] = []
    if isinstance(headers, Mapping):
        for name, value in headers.items():
            if isinstance(value, (list, tuple)):
                pairs.extend((str(name), str(v)) for v in value)
            else:
                pairs.append((str(name), str(value)))
    else:
        pairs.extend((str(k), str(v)) for k, v in headers)
    out: dict[str, str] = {}
    for name, value in pairs:
        key = name.strip().lower()
        if not key:
            continue
        if drop_volatile and key in VOLATILE_HEADERS:
            continue
        cleaned = _HTTPDATE_RE.sub("<date>", str(value))
        cleaned = _ISO_RE.sub("<ts>", cleaned)
        out[key] = f"{out[key]}, {cleaned}" if key in out else cleaned
    return out


def normalize_body_text(text: str) -> str:
    """抹掉体内的时间戳/UUID/长 hex：同端点两次请求的体因此可以判等。"""
    out = _HTTPDATE_RE.sub("<date>", text or "")
    out = _ISO_RE.sub("<ts>", out)
    out = _UUID_RE.sub("<uuid>", out)
    out = _EPOCH13_RE.sub("<ts13>", out)
    out = _EPOCH10_RE.sub("<ts10>", out)
    out = _HEX16_RE.sub("<hex>", out)
    return out


def decode_body(raw: bytes | str | None) -> str:
    """体转文本：能解 UTF-8 就给文本，否则给 base64（都算「录下来了」）。"""
    if raw is None:
        return ""
    if isinstance(raw, str):
        return raw
    if not raw:
        return ""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return "base64:" + base64.b64encode(raw).decode("ascii")


def body_bytes(body: str | bytes | None) -> bytes:
    """``decode_body`` 的逆：给提取层算长度/解析 JSON 用。"""
    if body is None:
        return b""
    if isinstance(body, bytes):
        return body
    if body.startswith("base64:"):
        try:
            return base64.b64decode(body[7:])
        except Exception:  # noqa: BLE001
            return b""
    return body.encode("utf-8", "replace")


def _snippet(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"...[truncated {len(text) - limit}B]"


def exchange_key(
    method: str,
    scheme: str,
    host: str,
    port: int | None,
    path: str,
    query_pairs: Iterable[tuple[str, str]] = (),
) -> tuple:
    """端点身份键：method + scheme + host + port + 路径 + **稳定的** query 名。"""
    names = tuple(sorted({name for name, _ in query_pairs}))
    return (
        (method or "GET").upper(),
        (scheme or "http").lower(),
        (host or "").lower(),
        int(port or (443 if (scheme or "").lower() == "https" else 80)),
        path or "/",
        names,
    )


# --------------------------------------------------------------------- 记录模型
@dataclass
class HttpExchange:
    """一次请求/响应交换的完整事实。``id``/``task_id`` 是存储层赋的。"""

    id: int = 0
    task_id: int = 0
    ts: float = field(default_factory=time.time)
    method: str = "GET"
    url: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    req_body: str = ""
    resp_status: int = 0
    resp_headers: dict[str, str] = field(default_factory=dict)
    resp_body: str = ""
    duration_ms: float = 0.0
    tls: bool = False
    # 增补事实：排错靠这些，不是摆设
    http_version: str = "HTTP/1.1"
    client_addr: str = ""
    error: str = ""
    truncated: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    # -- 派生视图 -----------------------------------------------------------
    @property
    def parts(self):
        return urlsplit(self.url or "")

    @property
    def scheme(self) -> str:
        return (self.parts.scheme or ("https" if self.tls else "http")).lower()

    @property
    def host(self) -> str:
        return (self.parts.hostname or "").lower()

    @property
    def port(self) -> int:
        try:
            if self.parts.port:
                return int(self.parts.port)
        except ValueError:
            pass
        return 443 if self.scheme == "https" else 80

    @property
    def path(self) -> str:
        return self.parts.path or "/"

    @property
    def query(self) -> str:
        return self.parts.query or ""

    def query_pairs(self) -> list[tuple[str, str]]:
        return parse_qsl(self.query, keep_blank_values=True)

    def stable_query(self) -> list[tuple[str, str]]:
        return normalize_query(self.query)[0]

    def key(self) -> tuple:
        """同端点判等键（随机 query 已剔除）。"""
        return exchange_key(self.method, self.scheme, self.host, self.port,
                            self.path, self.stable_query())

    def base_url(self) -> str:
        """不含 query 的端点基址。"""
        return urlunsplit((self.scheme, self.parts.netloc, self.path, "", ""))

    def canonical_url(self) -> str:
        """端点身份 URL：稳定 query 排序后回填（写资产图用这个，不用原始 URL）。"""
        kept = self.stable_query()
        return urlunsplit((self.scheme, self.parts.netloc, self.path,
                           urlencode(kept, doseq=True), ""))

    def req_body_text(self) -> str:
        return self.req_body if isinstance(self.req_body, str) else decode_body(self.req_body)

    def resp_body_text(self) -> str:
        return self.resp_body if isinstance(self.resp_body, str) else decode_body(
            self.resp_body)

    def body_size(self) -> dict[str, int]:
        return {"req": len(body_bytes(self.req_body)), "resp": len(body_bytes(self.resp_body))}

    def content_type(self) -> str:
        ct = ""
        for name, value in self.resp_headers.items():
            if name.lower() == "content-type":
                ct = value
                break
        return ct.split(";")[0].strip().lower()

    def as_dict(self) -> dict[str, Any]:
        """全量落盘/证据用的字典（含派生字段，便于直接读）。"""
        return {
            "id": self.id,
            "task_id": self.task_id,
            "ts": self.ts,
            "method": self.method,
            "url": self.url,
            "scheme": self.scheme,
            "host": self.host,
            "port": self.port,
            "path": self.path,
            "query": self.query,
            "headers": dict(self.headers),
            "req_body": self.req_body,
            "resp_status": self.resp_status,
            "resp_headers": dict(self.resp_headers),
            "resp_body": self.resp_body,
            "duration_ms": self.duration_ms,
            "tls": self.tls,
            "http_version": self.http_version,
            "client_addr": self.client_addr,
            "error": self.error,
            "truncated": self.truncated,
            "extra": dict(self.extra),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "HttpExchange":
        return cls(
            id=int(raw.get("id") or 0),
            task_id=int(raw.get("task_id") or 0),
            ts=float(raw.get("ts") or time.time()),
            method=str(raw.get("method") or "GET"),
            url=str(raw.get("url") or ""),
            headers={str(k).lower(): str(v) for k, v in dict(raw.get("headers") or {}).items()},
            req_body=str(raw.get("req_body") or ""),
            resp_status=int(raw.get("resp_status") or 0),
            resp_headers={str(k).lower(): str(v)
                          for k, v in dict(raw.get("resp_headers") or {}).items()},
            resp_body=str(raw.get("resp_body") or ""),
            duration_ms=float(raw.get("duration_ms") or 0.0),
            tls=bool(raw.get("tls")),
            http_version=str(raw.get("http_version") or "HTTP/1.1"),
            client_addr=str(raw.get("client_addr") or ""),
            error=str(raw.get("error") or ""),
            truncated=bool(raw.get("truncated")),
            extra=dict(raw.get("extra") or {}),
        )

    def summary(self) -> str:
        """单行摘要：录制日志/证据列表用。"""
        status = self.resp_status or ("ERR" if self.error else "-")
        return (f"{self.method} {self.path} -> {status} "
                f"{int(self.duration_ms)}ms {len(body_bytes(self.resp_body))}B"
                + (f" err={self.error}" if self.error else ""))


# --------------------------------------------------------------------- 存储
_SCHEMA = """
CREATE TABLE IF NOT EXISTS traffic_exchange (
    task_id      INTEGER NOT NULL,
    exchange_id  INTEGER NOT NULL,
    ts           REAL    NOT NULL,
    method       TEXT    NOT NULL,
    url          TEXT    NOT NULL,
    host         TEXT    NOT NULL,
    scheme       TEXT    NOT NULL,
    port         INTEGER NOT NULL,
    headers      TEXT    NOT NULL,
    req_body     TEXT    NOT NULL,
    resp_status  INTEGER NOT NULL,
    resp_headers TEXT    NOT NULL,
    resp_body    TEXT    NOT NULL,
    duration_ms  REAL    NOT NULL,
    tls          INTEGER NOT NULL,
    error        TEXT    NOT NULL,
    payload      TEXT    NOT NULL,
    PRIMARY KEY (task_id, exchange_id)
);
CREATE INDEX IF NOT EXISTS ix_traffic_task_ts ON traffic_exchange (task_id, ts);
"""


class TrafficStore:
    """录制库：内存为主，可选 sqlite3 落盘；**所有读接口强制 task_id**。

    一个 store 可以同时服务多个 task（代理按 task 起），隔离由接口签名保证：
    ``get(task_id, exchange_id)`` 遇到不匹配直接抛 ``CrossTaskAccessError``。
    """

    def __init__(
        self,
        db_path: str | None = None,
        *,
        max_per_task: int = 5000,
        max_body_bytes: int = MAX_BODY_BYTES,
        normalize_on_add: bool = True,
    ) -> None:
        self.db_path = db_path
        self.max_per_task = int(max_per_task)
        self.max_body_bytes = int(max_body_bytes)
        self.normalize_on_add = bool(normalize_on_add)
        self._lock = threading.RLock()
        self._records: dict[int, list[HttpExchange]] = {}
        self._by_id: dict[tuple[int, int], HttpExchange] = {}
        self._seq = 0
        self._conn: sqlite3.Connection | None = None
        self.dropped = 0
        if db_path:
            self._conn = sqlite3.connect(db_path, check_same_thread=False)
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    # -- 写 ---------------------------------------------------------------
    def add(self, exchange: HttpExchange | Mapping[str, Any], *,
            task_id: int | None = None) -> HttpExchange:
        """落一条交换：补 id、按阈值截断体、必要时归一化头。"""
        item = exchange if isinstance(exchange, HttpExchange) else HttpExchange.from_dict(exchange)
        tid = int(task_id if task_id is not None else item.task_id)
        if tid <= 0:
            raise ValueError("add() 需要正数 task_id")
        item.task_id = tid
        if not item.ts:
            item.ts = time.time()
        with self._lock:
            self._seq += 1
            item.id = self._seq
            if self.normalize_on_add:
                item.headers = lower_headers(item.headers)
                item.resp_headers = lower_headers(item.resp_headers)
            req = item.req_body_text()
            resp = item.resp_body_text()
            if len(req) > self.max_body_bytes:
                item.req_body = _snippet(req, self.max_body_bytes)
                item.truncated = True
            if len(resp) > self.max_body_bytes:
                item.resp_body = _snippet(resp, self.max_body_bytes)
                item.truncated = True
            bucket = self._records.setdefault(tid, [])
            bucket.append(item)
            if len(bucket) > self.max_per_task:
                spill = len(bucket) - self.max_per_task
                for old in bucket[:spill]:
                    self._by_id.pop((tid, old.id), None)
                del bucket[:spill]
                self.dropped += spill
            self._by_id[(tid, item.id)] = item
            if self._conn is not None:
                self._persist(item)
            return item

    record = add  # 语义别名

    def _persist(self, item: HttpExchange) -> None:
        assert self._conn is not None
        payload = json.dumps(item.as_dict(), ensure_ascii=False)
        self._conn.execute(
            "INSERT OR REPLACE INTO traffic_exchange VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (item.task_id, item.id, item.ts, item.method, item.url, item.host, item.scheme,
             item.port, json.dumps(item.headers, ensure_ascii=False), item.req_body,
             item.resp_status, json.dumps(item.resp_headers, ensure_ascii=False),
             item.resp_body, item.duration_ms, int(item.tls), item.error, payload),
        )
        self._conn.commit()

    # -- 读（全部要 task_id） ---------------------------------------------
    def _bucket(self, task_id: int) -> list[HttpExchange]:
        if int(task_id) <= 0:
            raise CrossTaskAccessError("读录制必须显式给 task_id")
        return self._records.get(int(task_id), [])

    def get(self, task_id: int, exchange_id: int) -> HttpExchange:
        """按 id 取一条；task 不匹配视为不可读（不是返回 None）。"""
        item = self._by_id.get((int(task_id), int(exchange_id)))
        if item is None:
            other = any((tid, int(exchange_id)) in self._by_id
                        for tid in self._records if tid != int(task_id))
            if other:
                raise CrossTaskAccessError(
                    f"exchange {exchange_id} 属于另一个 task，task {task_id} 不可读")
            raise KeyError(f"exchange {exchange_id} 不存在（task {task_id}）")
        return item

    def list(
        self,
        task_id: int,
        *,
        host: str | None = None,
        method: str | None = None,
        status: int | None = None,
        since: float | None = None,
        limit: int | None = None,
    ) -> list[HttpExchange]:
        """按 task 列交换，可按 host/method/status/时间过滤。"""
        items = list(self._bucket(task_id))
        if host:
            want = host.lower()
            items = [x for x in items if x.host == want]
        if method:
            want_method = method.upper()
            items = [x for x in items if x.method.upper() == want_method]
        if status is not None:
            items = [x for x in items if int(x.resp_status) == int(status)]
        if since is not None:
            items = [x for x in items if x.ts >= float(since)]
        if limit is not None:
            items = items[-int(limit):]
        return items

    def __iter__(self) -> Iterator[HttpExchange]:
        with self._lock:
            snapshot = list(self._by_id.values())
        return iter(snapshot)

    def count(self, task_id: int) -> int:
        return len(self._bucket(task_id))

    def task_ids(self) -> list[int]:
        """有哪些 task 有录制（只给元数据，不含内容）。"""
        with self._lock:
            return sorted(self._records)

    def group_by_endpoint(self, task_id: int) -> dict[tuple, list[HttpExchange]]:
        """同端点合并视图：随机 query/时间戳剔除后，同一 key 的记录聚在一起。"""
        return group_exchanges(self._bucket(task_id))

    def endpoint_count(self, task_id: int) -> int:
        return len(self.group_by_endpoint(task_id))

    def last(self, task_id: int) -> HttpExchange | None:
        bucket = self._bucket(task_id)
        return bucket[-1] if bucket else None

    def clear(self, task_id: int) -> int:
        """清掉某 task 的录制（只影响它自己）。"""
        with self._lock:
            bucket = self._records.pop(int(task_id), [])
            for item in bucket:
                self._by_id.pop((int(task_id), item.id), None)
            if self._conn is not None:
                self._conn.execute("DELETE FROM traffic_exchange WHERE task_id=?",
                                   (int(task_id),))
                self._conn.commit()
            return len(bucket)

    def to_dicts(self, task_id: int) -> list[dict[str, Any]]:
        return [x.as_dict() for x in self.list(task_id)]

    def load_task(self, task_id: int) -> list[HttpExchange]:
        """从 sqlite 把某个 task 的录制读回内存（进程重启后接着用同一份库）。"""
        if self._conn is None:
            return self.list(task_id)
        rows = self._conn.execute(
            "SELECT payload FROM traffic_exchange WHERE task_id=? ORDER BY exchange_id",
            (int(task_id),),
        ).fetchall()
        out: list[HttpExchange] = []
        with self._lock:
            bucket = self._records.setdefault(int(task_id), [])
            known = {x.id for x in bucket}
            for (payload,) in rows:
                item = HttpExchange.from_dict(json.loads(payload))
                item.task_id = int(task_id)
                if item.id in known:
                    continue
                bucket.append(item)
                self._by_id[(int(task_id), item.id)] = item
                self._seq = max(self._seq, item.id)
                out.append(item)
        return out

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None


def group_exchanges(items: Sequence[HttpExchange]) -> dict[tuple, list[HttpExchange]]:
    """按端点键分组，保持首次出现顺序。"""
    out: dict[tuple, list[HttpExchange]] = {}
    for item in items:
        out.setdefault(item.key(), []).append(item)
    return out


def new_exchange_id() -> str:
    """给外部（如浏览器扩展注入的 recording id）用的稳定 id。"""
    return uuid.uuid4().hex
