"""S5.5-01 流量录制代理 —— 从录制推导 endpoint 资产并 upsert 进资产图。

对齐 ARTEX ``traffic/extract.go``：录下来的交换只是原料，真正给后续规划用的是
「**endpoint 资产**」——``method + 归一化 path`` 作身份，挂上每个参数的**位置**与
**样例值**。位置（query / body-json / body-form / header / cookie）决定这个参数该被
哪种注入器喂，样例值决定 fuzz 时从哪个形态出发，两者缺一不可。

写图这一层刻意只走公开 API：``AssetGraph.upsert_endpoint(url, method, params=...,
task_id=..., src={"tool": "traffic"})``。这样录制的 provenance 天然落到
``Asset.task_source == "traffic"``，与 subfinder / httpx 那些采集器同构；本模块不改
``asset_graph.py`` 一行。

读回同样按 task 过滤（``endpoints_for_task``）：一个 task 录出来的 endpoint 不能给
另一个 task 的规划器看见。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping, Sequence
from urllib.parse import parse_qsl, unquote_plus, urlencode, urlsplit, urlunsplit

from .traffic_record import HttpExchange, TrafficStore, body_bytes, normalize_query

__all__ = [
    "ParamSample",
    "EndpointCandidate",
    "TrafficAssetPublisher",
    "derive_endpoints",
    "extract_params",
    "mask_value",
    "normalize_path",
    "publish_exchange",
    "sync_task",
    "upsert_endpoint",
    "endpoints_for_task",
    "set_enrich_hook",
    "get_enrich_hook",
    "enrich_errors",
    "TASK_SOURCE",
]

TASK_SOURCE = "traffic"

# --------------------------------------------------------------- 补全钩子（WIRING）
#: ``upsert_endpoint`` 之后的可注入回调：``hook(graph, asset_id) -> Any``。
#: 默认 ``None`` —— 既有调用方的行为一字不变（只写图、不补全）。``traffic_boot``
#: 在 ``AIAS_TRAFFIC_ENRICH=1`` 时把它设成真补全函数，录制到的端点因此会被 enrich
#: 回填 ``last_seen`` / ``technologies``；测试也可以直接传 ``enrich_callback=``。
EnrichHook = Callable[[Any, int], Any]

_enrich_hook: EnrichHook | None = None
_enrich_errors: list[str] = []


def set_enrich_hook(hook: EnrichHook | None) -> EnrichHook | None:
    """设置/清除全局补全钩子，返回旧钩子（便于调用方还原）。"""
    global _enrich_hook
    previous = _enrich_hook
    _enrich_hook = hook
    return previous


def get_enrich_hook() -> EnrichHook | None:
    """当前全局补全钩子（``None`` = 只写图，不补全）。"""
    return _enrich_hook


def enrich_errors() -> list[str]:
    """钩子失败记录（补全失败不拖垮录制，但错误不吞掉）。"""
    return list(_enrich_errors)


def _run_enrich_hook(hook: EnrichHook | None, graph: Any, asset_id: int) -> Any:
    """执行钩子：任何异常折成一条记录，绝不让补全失败毁掉一次录制。"""
    if hook is None:
        return None
    try:
        return hook(graph, int(asset_id))
    except Exception as exc:  # noqa: BLE001 - 见 docstring
        message = f"{type(exc).__name__}: {exc}"
        _enrich_errors.append(message)
        del _enrich_errors[:-20]
        return None


#: 参数名一旦命中就整体打码（样例值只留长度，不留内容）。
_SECRET_NAME_RE = re.compile(
    r"(pass(word|wd)?|pwd|secret|token|api[-_]?key|apikey|auth|session|sessid|"
    r"\bsid\b|jsessionid|phpsessid|sess|"
    r"credential|private|signature|sign|otp|sms[-_]?code|captcha|id[-_]?card|"
    r"bank[-_]?card|cvv|ssn)",
    re.I,
)
_EMAIL_RE = re.compile(r"^[^@\s]+@([^@\s]+\.[^@\s]+)$")
_PHONE_RE = re.compile(r"^(\+?\d{1,3})?[\s-]?(\d{3})[\s-]?(\d{4})[\s-]?(\d{3,4})$")
_LONG_NUM_RE = re.compile(r"^\d{9,}$")
#: 转发时不带业务语义、也不算「参数」的头。
HOP_BY_HOP = frozenset(
    {
        "connection",
        "proxy-connection",
        "keep-alive",
        "te",
        "trailer",
        "upgrade",
        "proxy-authorization",
        "proxy-authenticate",
        "host",
        "content-length",
        "transfer-encoding",
        "accept-encoding",
    }
)
_SEG_ID_RE = re.compile(r"^\d{1,12}$")
_SEG_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
_SEG_HEX_RE = re.compile(r"^[0-9a-f]{16,}$", re.I)
_SEG_DATE_RE = re.compile(r"^(?:19|20)\d{2}-?\d{2}-?\d{2}$")


# --------------------------------------------------------------------- 归一化
def normalize_path(path: str) -> str:
    """路径模板化：数字/uuid/长 hex/日期段换成占位符，同资源的不同 id 合成一个端点。"""
    raw = (path or "/").split("?")[0]
    if not raw.startswith("/"):
        raw = "/" + raw
    out: list[str] = []
    for seg in raw.split("/"):
        if not seg:
            out.append(seg)
            continue
        if _SEG_ID_RE.match(seg):
            out.append("{id}")
        elif _SEG_UUID_RE.match(seg):
            out.append("{uuid}")
        elif _SEG_HEX_RE.match(seg):
            out.append("{hex}")
        elif _SEG_DATE_RE.match(seg):
            out.append("{date}")
        else:
            out.append(seg)
    text = "/".join(out)
    if len(text) > 1 and text.endswith("/"):
        text = text.rstrip("/")
    return text or "/"


def mask_value(name: str, value: str) -> str:
    """样例值脱敏：密钥类整体打码，PII 打中间，其余保留可读形态。"""
    text = "" if value is None else str(value)
    if not text:
        return ""
    if _SECRET_NAME_RE.search(name or ""):
        return f"<secret:{len(text)}>"
    email = _EMAIL_RE.match(text)
    if email:
        local = text.split("@", 1)[0]
        head = local[:1] if local else ""
        return f"{head}***@{email.group(1)}"
    if _PHONE_RE.match(text) and len(re.sub(r"\D", "", text)) >= 10:
        digits = re.sub(r"\D", "", text)
        return f"{digits[:3]}****{digits[-2:]}"
    if _LONG_NUM_RE.match(text):
        return f"{text[:2]}***{text[-2:]}"
    if len(text) > 24:
        return f"{text[:6]}...<redacted:{len(text)}>"
    return text


# --------------------------------------------------------------------- 参数
@dataclass
class ParamSample:
    """一个参数的观测：位置 + 名字 + 样例值（已脱敏）。"""

    location: str
    name: str
    value: str

    def key(self) -> tuple[str, str]:
        return (self.location.lower(), self.name)

    def as_dict(self) -> dict[str, str]:
        return {"location": self.location, "name": self.name, "value": self.value,
                "sink": "", "precondition_ref": ""}


def _flatten_json(prefix: str, node: Any, out: list[ParamSample], depth: int = 0) -> None:
    if depth > 3:
        return
    if isinstance(node, Mapping):
        for key, value in node.items():
            name = f"{prefix}.{key}" if prefix else str(key)
            _flatten_json(name, value, out, depth + 1)
    elif isinstance(node, (list, tuple)):
        for item in node[:3]:
            _flatten_json(prefix, item, out, depth + 1)
    else:
        leaf = "null" if node is None else str(node)
        out.append(ParamSample("body-json", prefix, mask_value(prefix, leaf)))


def _content_type(headers: Mapping[str, str]) -> str:
    for name, value in headers.items():
        if name.lower() == "content-type":
            return str(value).split(";")[0].strip().lower()
    return ""


def extract_params(exchange: HttpExchange) -> list[ParamSample]:
    """四类位置全扫：query / body(json|form) / header / cookie。"""
    params: list[ParamSample] = []
    seen: set[tuple[str, str]] = set()

    def push(sample: ParamSample) -> None:
        if not sample.name or sample.key() in seen:
            return
        seen.add(sample.key())
        params.append(sample)

    # 1) query（含被判定为随机的参数：身份上剔除，样例仍保留）
    for name, value in parse_qsl(exchange.query, keep_blank_values=True):
        push(ParamSample("query", name, mask_value(name, value)))

    # 2) body
    body_text = exchange.req_body_text()
    ctype = _content_type(exchange.headers)
    if body_text:
        if "json" in ctype or body_text.lstrip()[:1] in ("{", "["):
            try:
                parsed = json.loads(body_text)
            except (ValueError, TypeError):
                parsed = None
            if parsed is not None:
                _flatten_json("", parsed, params)
                for sample in params:
                    seen.add(sample.key())
        elif "x-www-form-urlencoded" in ctype or re.match(r"^[\w.\-%\[\]]+=[^&]*(&|$)", body_text):
            for name, value in parse_qsl(body_text, keep_blank_values=True):
                push(ParamSample("body-form", name, mask_value(name, value)))

    # 3) header：带业务语义的请求头（UA、Referer、X-* 都可能进注入点）
    for name, value in exchange.headers.items():
        low = name.lower()
        if low in HOP_BY_HOP or low == "cookie":
            continue
        push(ParamSample("header", low, mask_value(low, value)))

    # 4) cookie：拆成单个键，会话 cookie 是重点注入/越权素材
    for name, value in exchange.headers.items():
        if name.lower() != "cookie":
            continue
        for chunk in str(value).split(";"):
            chunk = chunk.strip()
            if not chunk or "=" not in chunk:
                continue
            cname, cvalue = chunk.split("=", 1)
            push(ParamSample("cookie", cname.strip(), mask_value(cname, unquote_plus(cvalue.strip()))))
    return params


# --------------------------------------------------------------------- endpoint 推导
@dataclass
class EndpointCandidate:
    """一个端点候选：身份 = method + 归一化 path，附带观测到的参数与状态码。"""

    method: str
    scheme: str
    host: str
    port: int
    path: str
    params: list[ParamSample] = field(default_factory=list)
    statuses: list[int] = field(default_factory=list)
    exchange_ids: list[int] = field(default_factory=list)
    query_names: list[str] = field(default_factory=list)
    first_ts: float = 0.0
    last_ts: float = 0.0
    tls: bool = False

    @property
    def count(self) -> int:
        return len(self.exchange_ids)

    def key(self) -> tuple:
        return (self.method.upper(), self.scheme.lower(), self.host.lower(),
                int(self.port), self.path)

    def netloc(self) -> str:
        default = 443 if self.scheme == "https" else 80
        return self.host if int(self.port) == default else f"{self.host}:{int(self.port)}"

    def url(self) -> str:
        """写资产图用的 URL：path 已模板化，query 只留稳定参数名（值为空）。"""
        query = urlencode([(name, "") for name in self.query_names])
        return urlunsplit((self.scheme, self.netloc(), self.path, query, ""))

    def param_dicts(self) -> list[dict[str, str]]:
        return [p.as_dict() for p in self.params]

    def merge(self, other: "EndpointCandidate") -> None:
        """同端点合并：参数按 (位置, 名字) 去重，样例值后到覆盖。"""
        known = {p.key(): p for p in self.params}
        for sample in other.params:
            existing = known.get(sample.key())
            if existing is None:
                self.params.append(sample)
                known[sample.key()] = sample
            elif sample.value:
                existing.value = sample.value
        self.statuses = sorted({*self.statuses, *other.statuses})
        self.exchange_ids.extend(x for x in other.exchange_ids
                                 if x not in self.exchange_ids)
        self.query_names = sorted({*self.query_names, *other.query_names})
        self.first_ts = min(filter(None, [self.first_ts, other.first_ts]), default=0.0)
        self.last_ts = max(self.last_ts, other.last_ts)
        self.tls = self.tls or other.tls

    def as_dict(self) -> dict[str, Any]:
        return {
            "method": self.method.upper(),
            "url": self.url(),
            "path": self.path,
            "scheme": self.scheme,
            "host": self.host,
            "port": int(self.port),
            "statuses": list(self.statuses),
            "hits": self.count,
            "tls": self.tls,
            "query_names": list(self.query_names),
            "params": self.param_dicts(),
        }


def candidate_from_exchange(exchange: HttpExchange) -> EndpointCandidate:
    """单条交换 → 端点候选（path 模板化、query 只留稳定名字）。"""
    kept, _dropped = normalize_query(exchange.query)
    return EndpointCandidate(
        method=(exchange.method or "GET").upper(),
        scheme=exchange.scheme,
        host=exchange.host,
        port=exchange.port,
        path=normalize_path(exchange.path),
        params=extract_params(exchange),
        statuses=[int(exchange.resp_status)] if exchange.resp_status else [],
        exchange_ids=[int(exchange.id)] if exchange.id else [],
        query_names=sorted({name for name, _ in kept}),
        first_ts=exchange.ts,
        last_ts=exchange.ts,
        tls=bool(exchange.tls),
    )


def derive_endpoints(exchanges: Iterable[HttpExchange]) -> list[EndpointCandidate]:
    """多条交换 → 合并后的端点列表（保持首次出现顺序，便于复现）。"""
    merged: dict[tuple, EndpointCandidate] = {}
    for exchange in exchanges:
        cand = candidate_from_exchange(exchange)
        existing = merged.get(cand.key())
        if existing is None:
            merged[cand.key()] = cand
        else:
            existing.merge(cand)
    return list(merged.values())


# --------------------------------------------------------------------- 写图
def upsert_endpoint(
    graph: Any,
    candidate: EndpointCandidate,
    *,
    task_id: int,
    extra_src: Mapping[str, Any] | None = None,
    enrich_callback: EnrichHook | None = None,
) -> int:
    """真实调用 ``AssetGraph.upsert_endpoint``，provenance 固定为 ``tool=traffic``。

    ``enrich_callback`` 是 WIRING 钩子：默认 ``None`` 时行为与接线前完全一致
    （只写图）；显式传入时在 upsert **之后**用它补全刚写入的端点，未显式传入时回落到
    :func:`set_enrich_hook` 设置的全局钩子（``traffic_boot`` 负责开它）。
    """
    if graph is None:
        raise ValueError("upsert_endpoint 需要 AssetGraph 实例")
    if int(task_id) <= 0:
        raise ValueError("upsert_endpoint 需要正数 task_id")
    src = {
        "tool": TASK_SOURCE,
        "summary": (f"{candidate.method.upper()} {candidate.path} "
                    f"x{candidate.count} {candidate.statuses or ''}".strip()),
        "attempt": 1,
        "task": int(task_id),
        "scheme": candidate.scheme,
        "hits": candidate.count,
        "params": len(candidate.params),
    }
    if extra_src:
        src.update({k: v for k, v in dict(extra_src).items()})
    asset_id = int(
        graph.upsert_endpoint(
            candidate.url(),
            candidate.method.upper(),
            params=candidate.param_dicts(),
            task_id=int(task_id),
            src=src,
        )
    )
    hook = enrich_callback if enrich_callback is not None else _enrich_hook
    _run_enrich_hook(hook, graph, asset_id)
    return asset_id



def publish_exchange(
    graph: Any,
    exchange: HttpExchange,
    *,
    task_id: int | None = None,
) -> int:
    """单条交换 → upsert：代理的 ``auto_publish`` 钩子走这里。"""
    tid = int(task_id if task_id is not None else exchange.task_id)
    return upsert_endpoint(graph, candidate_from_exchange(exchange), task_id=tid)


def sync_task(
    graph: Any,
    store: TrafficStore,
    task_id: int,
    *,
    exchanges: Sequence[HttpExchange] | None = None,
) -> list[int]:
    """把一个 task 的全部录制推导成端点资产批量写图，返回 asset_id 列表。"""
    items = list(exchanges) if exchanges is not None else store.list(task_id)
    return [upsert_endpoint(graph, cand, task_id=task_id)
            for cand in derive_endpoints(items)]


def endpoints_for_task(
    graph: Any,
    task_id: int,
    *,
    method: str | None = None,
    host: str | None = None,
) -> list[Any]:
    """按 task 读回端点资产：只返回 ``task_ids`` 含本 task 的那些（跨任务不可见）。"""
    if graph is None:
        return []
    out: list[Any] = []
    for asset in graph.by_type("endpoint"):
        try:
            task_ids = {int(t) for t in (asset.task_ids or [])}
        except (TypeError, ValueError):
            continue
        if int(task_id) not in task_ids:
            continue
        if method and (asset.method or "").upper() != method.upper():
            continue
        if host and (asset.domain or "").lower() != host.lower():
            continue
        out.append(asset)
    return out


def find_endpoint(graph: Any, task_id: int, url: str, method: str) -> Any | None:
    """按 (url, method) 精确找本 task 的端点资产，找不到返回 None。"""
    want_url = urlsplit(url)
    for asset in endpoints_for_task(graph, task_id, method=method):
        got = urlsplit(asset.url or "")
        if (got.scheme, got.netloc, got.path) == (want_url.scheme, want_url.netloc,
                                                  want_url.path):
            return asset
    return None


class TrafficAssetPublisher:
    """把 store 里的录制持续灌进资产图的发布器（代理可挂载，也可单独跑）。"""

    def __init__(self, graph: Any, *, task_id: int, store: TrafficStore | None = None) -> None:
        self.graph = graph
        self.task_id = int(task_id)
        self.store = store
        self.upserts = 0
        self.assets: set[int] = set()
        self.errors: list[str] = []

    def publish(self, exchange: HttpExchange) -> int | None:
        try:
            aid = publish_exchange(self.graph, exchange, task_id=self.task_id)
        except Exception as exc:  # noqa: BLE001 - 写图失败不能拖垮录制
            self.errors.append(f"{type(exc).__name__}: {exc}")
            return None
        self.upserts += 1
        self.assets.add(int(aid))
        return int(aid)

    def flush(self) -> list[int]:
        """把 store 里该 task 的全部录制重算一遍（幂等：同端点只合并不新增）。"""
        if self.store is None:
            return []
        ids = sync_task(self.graph, self.store, self.task_id)
        self.assets.update(int(i) for i in ids)
        return ids

    def stats(self) -> dict[str, Any]:
        return {"task_id": self.task_id, "upserts": self.upserts,
                "assets": len(self.assets), "errors": len(self.errors)}

    def endpoint_assets(self) -> list[Any]:
        return endpoints_for_task(self.graph, self.task_id)


def describe_graph_delta(graph: Any, task_id: int) -> dict[str, int]:
    """录制前后的资产增量，验收/报告里用一句话说清「到底进了什么」。"""
    eps = endpoints_for_task(graph, task_id)
    params = sum(len(a.params or []) for a in eps)
    return {"endpoints": len(eps), "params": params,
            "assets": len(graph.by_type("endpoint")) if graph is not None else 0}


def body_length(exchange: HttpExchange) -> tuple[int, int]:
    """(请求体字节, 响应体字节)：录制摘要与断言都用它。"""
    return len(body_bytes(exchange.req_body)), len(body_bytes(exchange.resp_body))
