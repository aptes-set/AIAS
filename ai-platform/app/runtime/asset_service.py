"""S5.5-02 · 资产服务层：把 ``AssetGraph`` + ``asset_dsl`` + ``enrich`` 串成一条真链路。

三个零件原本各自完整却没有主流程：``asset_dsl`` 只把 DSL 文本编译成 MySQL 参数化
WHERE（从不执行）、``app/enrich/`` 只被单元测试直接调用、``AssetGraph`` 只被采集器写。
这一层给出唯一的真实调用点，router（``app/routers/assets.py``）、流量录制回调
（``app/traffic/``）与工具层都走它，所以「接线」不是 import 一个符号，而是真解析、
真执行、真补全、真回写。

DSL 的执行语义
--------------
``asset_dsl`` 产出的是 MySQL 方言的 WHERE（``%s`` 占位符 + 白名单列名），而资产图是
进程内对象，没有数据库可执行它。所以这里的做法是：

1. :func:`asset_dsl.parse` 解析出 AST —— 语法错 / 未知字段 / 危险输入在**这一步**抛
   :class:`asset_dsl.DslError`（HTTP 层翻成 400 + 原因）；
2. :func:`asset_dsl.to_where` 真编译一遍，拿到 SQL 与参数（响应里原样回给调用方，
   查询计划可审计）；
3. 用同一棵 AST 在内存里对 ``Asset.as_dict()`` 逐叶子求值，语义与 ``_emit_leaf``
   一一对应：``~`` 是大小写不敏感子串、``contains`` 走数组、数值字段按整数比、
   ``!=`` 把 NULL 也算命中、裸文本扫 ``FULLTEXT_COLUMNS`` + ``technologies``；
4. 任务隔离用 :func:`asset_dsl.query_dsl_in_scope`（scope 也真编译一遍），内存求值时
   再按同样的 AND 语义过滤一遍，避免「SQL 隔离了、内存没隔离」这种假隔离。

补全链路
--------
:func:`upsert_and_enrich` 先**真 upsert**（按资产类型分发到 ``graph.upsert_*``，
写图并回填 id / last_seen / provenance），再**真 enrich**（``app.enrich.enrich_asset``，
DNS + HTTP 探测 + favicon + 技术栈，结果回写 ``record_value`` / ``last_seen`` /
``technologies`` / ``favicon_mmh3``）。``resolver`` 与 ``client`` 全部可注入：测试用假
resolver + ``httpx.MockTransport`` 即可零外网跑完整条链路。
"""

from __future__ import annotations

import logging
import math
import re
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Mapping, Sequence
from urllib.parse import urlsplit

from app.enrich import enrich_asset as _real_enrich_asset
from app.runtime import asset_dsl
from app.runtime.asset_graph import (
    Asset,
    AssetGraph,
    coerce_asset_type,
    domain_key,
    is_ip,
    parse_url_parts,
)

logger = logging.getLogger(__name__)
from app.runtime.task_identity import resolve_task_key
from app.security.redact import redact_text as _redact_text

__all__ = [
    "AssetNotFoundError",
    "DEFAULT_PAGE_SIZE",
    "MAX_PAGE_SIZE",
    "query_assets",
    "evaluate_asset",
    "asset_row",
    "upsert_asset",
    "upsert_and_enrich",
    "upsert_and_enrich_many",
    "enrich_asset_by_id",
    "get_asset_graph",
    "set_asset_graph",
    "reset_asset_graph",
    "get_task_asset_view",
    "import_legacy_asset_graph",
    "sync_pivot_node",
    "task_asset_digest",
    "set_enrich_defaults",
    "enrich_defaults",
]

DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 200
#: 补全时的注入默认值（测试用假 resolver / 假 httpx 覆盖，生产为 None = 真实网络）。
_ENRICH_DEFAULTS: dict[str, Any] = {"resolver": None, "client": None, "timeout": None}

# --------------------------------------------------------------------------- 图实例
_GRAPH: AssetGraph | None = None


def _persist_asset_graph(graph: AssetGraph) -> None:
    try:
        from app.runtime.asset_ledger import get_asset_ledger_store

        get_asset_ledger_store().save(graph.to_dict())
    except Exception:  # noqa: BLE001 - 持久化旁路失败不能让资产写失败
        logger.exception("asset graph persistence failed")


def _attach_asset_ledger(graph: AssetGraph) -> AssetGraph:
    graph.set_on_change(_persist_asset_graph)
    return graph


def get_asset_graph() -> AssetGraph:
    """进程级资产图（懒创建，冷启动从 SQLite 快照恢复）。router、工具层与流量录制共用同一张图。"""
    global _GRAPH
    if _GRAPH is None:
        graph: AssetGraph | None = None
        try:
            from app.runtime.asset_ledger import get_asset_ledger_store

            payload = get_asset_ledger_store().load()
            if payload is not None:
                graph = AssetGraph.from_dict(payload)
        except Exception:  # noqa: BLE001 - 坏快照/坏库退化为空图
            logger.exception("asset graph hydrate failed; starting empty")
        _GRAPH = _attach_asset_ledger(graph or AssetGraph())
    return _GRAPH


def set_asset_graph(graph: AssetGraph | None) -> AssetGraph | None:
    """换掉进程级图（测试注入 / 任务级隔离）；返回被换下的旧图。"""
    global _GRAPH
    previous = _GRAPH
    _GRAPH = graph
    return previous


def reset_asset_graph() -> None:
    """清空进程级图（只清引用，不 dispose：调用方可能还持着旧图）。"""
    global _GRAPH
    _GRAPH = None


def set_enrich_defaults(*, resolver: Any = None, client: Any = None,
                        timeout: float | None = None) -> dict[str, Any]:
    """设置补全的注入默认值，返回旧值（便于 teardown 还原）。"""
    previous = dict(_ENRICH_DEFAULTS)
    _ENRICH_DEFAULTS.update({"resolver": resolver, "client": client, "timeout": timeout})
    return previous


def enrich_defaults() -> dict[str, Any]:
    """当前注入默认值的快照（只读）。"""
    return dict(_ENRICH_DEFAULTS)


class AssetNotFoundError(LookupError):
    """按 id 找不到资产（HTTP 层翻成 404，而不是静默返回空结果）。"""

    def __init__(self, asset_id: Any) -> None:
        super().__init__(f"asset not found: {asset_id}")
        self.asset_id = asset_id


# --------------------------------------------------------------- DSL：行视图与求值
def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set, frozenset)):
        return list(value)
    return [value]


def _text(value: Any) -> str:
    """任意列值 → 可 LIKE 的文本（数组列按空格拼接，模拟 SQL 的 CAST 语义）。"""
    if value is None:
        return ""
    if isinstance(value, (list, tuple, set, frozenset)):
        return " ".join(str(item) for item in value)
    return str(value)


def _as_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None if value is None else int(value)
    if isinstance(value, int):
        return value
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def asset_row(asset: Asset) -> dict[str, Any]:
    """资产 → DSL 求值用的行视图（与 ``Asset.as_dict`` 同键，数组列多给一个文本视图）。"""
    row = asset.as_dict()
    row["record_value_text"] = _text(row.get("record_value"))
    return row


def _match_leaf(node: asset_dsl.Node, row: Mapping[str, Any]) -> bool:
    """一个叶子在内存行上的等价求值（对齐 ``asset_dsl._emit_leaf`` 的分支顺序）。"""
    field = (node.field or "").strip().lower()
    op = node.op
    if not field:                                   # 裸文本：全文检索
        needle = str(node.value).strip().lower()
        if not needle:
            return False
        for column in asset_dsl.FULLTEXT_COLUMNS:
            if needle in _text(row.get(column)).lower():
                return True
        return needle in _text(row.get("technologies")).lower()

    kind = asset_dsl.field_kind(field)
    if kind == "json_id":                           # task_id → task_ids 的成员判定
        want = _as_int(node.value)
        has = want in {_as_int(t) for t in _as_list(row.get("task_ids"))}
        return has if op == "=" else (not has)

    if kind in ("numeric", "numeric_id"):
        want = _as_int(node.value)
        got = _as_int(row.get(field))
        if op == "=":
            return got is not None and got == want
        if op == "!=":
            return got is None or got != want
        if got is None:
            return False
        if op == ">":
            return got > want
        if op == ">=":
            return got >= want
        if op == "<":
            return got < want
        return got <= want

    if kind == "array":                             # technologies
        items = [str(item).strip().lower() for item in _as_list(row.get(field))]
        needle = str(node.value).strip().lower()
        if op == "~":
            return needle in " ".join(items)
        hit = needle in items
        return hit if op != "!=" else (not hit)

    got = _text(row.get(field))
    if op == "=":
        return got == str(node.value)
    if op == "!=":
        return got != str(node.value)
    return str(node.value).strip().lower() in got.lower()


def _match_node(node: asset_dsl.Node, row: Mapping[str, Any]) -> bool:
    """递归求值（显式栈：AST 已被 ``MAX_NODE_DEPTH`` 限深，这里不吃递归风险）。"""
    if node.is_leaf():
        return _match_leaf(node, row)
    if node.kind == "and":
        return all(_match_node(child, row) for child in node.children)
    if node.kind == "or":
        return any(_match_node(child, row) for child in node.children)
    raise asset_dsl.DslError(f"未知节点类型: {node.kind}", code="bad_node")


def evaluate_asset(query: str | asset_dsl.Node, asset: Asset) -> bool:
    """单条资产是否命中 DSL（公共入口，工具层/报告可复用，不必走 HTTP）。"""
    node = asset_dsl.parse(query) if isinstance(query, str) else query
    return _match_node(node, asset_row(asset))


def _match_scope(scope: Mapping[str, Sequence[Any]] | None, row: Mapping[str, Any]) -> bool:
    """scope 的内存等价物：与 ``_build_scope_clause`` 一样是 AND 关系。"""
    if not scope:
        return True
    checks: list[bool] = []
    asset_ids = {_as_int(v) for v in _as_list(scope.get("asset_ids"))}
    if asset_ids:
        checks.append(_as_int(row.get("id")) in asset_ids)
    company_ids = {_as_int(v) for v in _as_list(scope.get("company_ids"))}
    if company_ids:
        checks.append(_as_int(row.get("company_id")) in company_ids)
    task_ids = {_as_int(v) for v in _as_list(scope.get("task_ids"))}
    if task_ids:
        owned = {_as_int(t) for t in _as_list(row.get("task_ids"))}
        checks.append(bool(owned & task_ids))
    domains = [str(d).strip().lower().rstrip(".") for d in _as_list(scope.get("root_domains"))]
    if domains:
        own = {_text(row.get("root_domain")).lower(), _text(row.get("domain")).lower()}
        own.discard("")
        hit = False
        for domain in domains:
            if domain in own or any(name.endswith("." + domain) for name in own):
                hit = True
                break
        checks.append(hit)
    return all(checks)


def _clamp_int(value: Any, default: int, *, low: int, high: int) -> int:
    number = _as_int(value)
    if number is None:
        return default
    return max(low, min(high, int(number)))


# --------------------------------------------------------------- DSL：查询（真执行）
def query_assets(
    query: str,
    *,
    graph: AssetGraph | None = None,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
    scope: Mapping[str, Any] | None = None,
    types: Sequence[str] | None = None,
) -> dict[str, Any]:
    """DSL 文本 → 资产子集（分页）。非法 DSL 抛 :class:`asset_dsl.DslError`。

    返回里既有**查询语义**（``where`` / ``params`` / ``fields_used`` / ``operators``），
    也有**结果**（``items`` / ``total`` / ``pages``），所以调用方既能拿数据，也能解释
    「为什么是这些数据」。
    """
    text = "" if query is None else str(query)
    node = asset_dsl.parse(text)                     # 语法 / 字段 / 危险输入在这里抛
    where, params = asset_dsl.to_where(node)          # 真编译（值类型错也在这里抛）
    stats = asset_dsl.validate_dsl(node)

    scope_snapshot: dict[str, Any] | None = None
    scope_sql = ""
    scope_params: list[Any] = []
    if scope is not None:
        scoped = asset_dsl.query_dsl_in_scope(text, scope)   # scope 也真编译一遍
        scope_snapshot = dict(scoped.get("scope") or {})
        scope_sql = str(scoped.get("scope_sql") or "")
        scope_params = list(scoped.get("scope_params") or [])

    graph = graph if graph is not None else get_asset_graph()
    wanted = {coerce_asset_type(t) for t in _as_list(types)} if types else None

    matched: list[Asset] = []
    for asset in graph.iter_assets():
        if wanted is not None and asset.type not in wanted:
            continue
        row = asset_row(asset)
        if not _match_scope(scope_snapshot, row):
            continue
        if not _match_node(node, row):
            continue
        matched.append(asset)

    total = len(matched)
    page = _clamp_int(page, 1, low=1, high=10 ** 9)
    page_size = _clamp_int(page_size, DEFAULT_PAGE_SIZE, low=1, high=MAX_PAGE_SIZE)
    pages = int(math.ceil(total / page_size)) if total else 0
    start = (page - 1) * page_size
    window = matched[start:start + page_size]

    return {
        "code": 200,
        "query": text,
        "table": asset_dsl.ASSET_TABLE,
        "where": where,
        "params": params,
        "statement": f"SELECT * FROM {asset_dsl.ASSET_TABLE} WHERE {where}",
        "fields_used": list(stats.get("fields_used") or []),
        "aliases_used": list(stats.get("aliases_used") or []),
        "operators": dict(stats.get("operators") or {}),
        "clauses": int(stats.get("clauses") or 0),
        "scope": scope_snapshot,
        "scope_sql": scope_sql,
        "scope_params": scope_params,
        "page": page,
        "page_size": page_size,
        "total": total,
        "pages": pages,
        "count": len(window),
        "order": "id:asc",
        "items": [asset.as_dict() for asset in window],
    }


# --------------------------------------------------------------- 写图（upsert）
def _first_task_id(asset: Asset) -> int | None:
    for value in asset.task_ids or []:
        number = _as_int(value)
        if number:
            return number
    return None


def _reupsert(graph: AssetGraph, asset: Asset, *, task_id: int | None,
              src: Mapping[str, Any] | None) -> int:
    """把已有资产的当前观测重新 upsert 一遍（按类型分发到 ``graph.upsert_*``）。"""
    tid = task_id if task_id is not None else _first_task_id(asset)
    source = dict(src or {"tool": "asset_service", "stage": "reupsert", "task": tid})
    kind = asset.type
    if kind == "endpoint":
        return int(graph.upsert_endpoint(
            asset.url, asset.method,
            params=[p.as_dict() for p in (asset.params or [])],
            task_id=tid, src=source))
    if kind == "http_service":
        return int(graph.upsert_http_service(
            asset.url, technologies=asset.technologies,
            status_code=asset.status_code, content_length=asset.content_length,
            page_title=asset.page_title, favicon_mmh3=asset.favicon_mmh3,
            ip=asset.ip, task_id=tid, src=source))
    if kind == "subdomain":
        return int(graph.upsert_subdomain(
            asset.domain, record_type=asset.record_type,
            record_value=asset.record_value, task_id=tid, src=source))
    if kind == "root_domain":
        return int(graph.upsert_root_domain(asset.domain, task_id=tid, src=source))
    if kind == "ip":
        return int(graph.upsert_ip(
            asset.ip, bound_domains=asset.bound_domains,
            open_ports=asset.open_ports, task_id=tid, src=source))
    if kind == "app":
        return int(graph.upsert_app(
            asset.app_name, bundle_id=asset.bundle_id, category=asset.category,
            description=asset.app_description, task_id=tid, src=source))
    if kind == "other_service":
        return int(graph.upsert_other_service(
            domain=asset.domain, ip=asset.ip, port=asset.port,
            service_name=asset.service_name, task_id=tid, src=source))
    raise asset_dsl.DslError(f"资产类型 {kind!r} 不支持 upsert", code="bad_asset_type")


def upsert_asset(
    graph: AssetGraph,
    *,
    asset_type: str = "http_service",
    url: str = "",
    method: str = "",
    domain: str = "",
    ip: str = "",
    app_name: str = "",
    bundle_id: str = "",
    port: int | None = None,
    service_name: str = "",
    record_type: str = "",
    record_value: Sequence[str] = (),
    technologies: Sequence[str] = (),
    page_title: str = "",
    status_code: int | None = None,
    params: Sequence[Any] = (),
    bound_domains: Sequence[str] = (),
    task_id: int | None = None,
    src: Mapping[str, Any] | None = None,
) -> int:
    """按类型真写一条资产（新键分配 id，同键合并），返回 asset_id。"""
    kind = coerce_asset_type(asset_type)
    source = dict(src or {"tool": "asset_service", "stage": "upsert", "task": task_id})
    if kind == "endpoint":
        return int(graph.upsert_endpoint(url, method or "GET", params=params,
                                          task_id=task_id, src=source))
    if kind == "http_service":
        return int(graph.upsert_http_service(
            url, technologies=technologies, status_code=status_code,
            page_title=page_title, ip=ip, task_id=task_id, src=source))
    if kind == "subdomain":
        return int(graph.upsert_subdomain(domain, record_type=record_type,
                                           record_value=record_value,
                                           task_id=task_id, src=source))
    if kind == "root_domain":
        return int(graph.upsert_root_domain(domain, task_id=task_id, src=source))
    if kind == "ip":
        return int(graph.upsert_ip(ip, bound_domains=bound_domains,
                                    task_id=task_id, src=source))
    if kind == "app":
        return int(graph.upsert_app(app_name, bundle_id=bundle_id,
                                     task_id=task_id, src=source))
    if kind == "other_service":
        return int(graph.upsert_other_service(domain=domain, ip=ip, port=port,
                                               service_name=service_name,
                                               task_id=task_id, src=source))
    raise asset_dsl.DslError(f"资产类型 {kind!r} 不支持 upsert", code="bad_asset_type")


# --------------------------------------------------------------- 补全（enrich）
def enrich_asset_by_id(
    asset_id: int,
    *,
    graph: AssetGraph | None = None,
    enable_c_segment: bool = False,
    now: Any = None,
    resolver: Any = None,
    client: Any = None,
    timeout: float | None = None,
    task_id: int | None = None,
    enrich_fn: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """按 id 补全一条资产并返回结构化结果；资产不存在抛 :class:`AssetNotFoundError`。"""
    graph = graph if graph is not None else get_asset_graph()
    target = graph.get(int(asset_id))
    if target is None:
        raise AssetNotFoundError(asset_id)
    defaults = enrich_defaults()
    outcome = (enrich_fn or _real_enrich_asset)(
        int(asset_id), graph,
        bool(enable_c_segment),
        now,
        resolver=defaults["resolver"] if resolver is None else resolver,
        client=defaults["client"] if client is None else client,
        timeout=defaults["timeout"] if timeout is None else timeout,
        task_id=task_id if task_id is not None else _first_task_id(target),
    )
    refreshed = graph.get(int(asset_id)) or target
    return {
        "asset_id": int(asset_id),
        "status": getattr(outcome, "status", ""),
        "outcome": outcome.as_dict() if hasattr(outcome, "as_dict") else dict(outcome),
        "asset": refreshed.as_dict(),
    }


def upsert_and_enrich(
    graph: AssetGraph | None = None,
    *,
    asset_id: int | None = None,
    asset_type: str = "http_service",
    url: str = "",
    method: str = "",
    domain: str = "",
    ip: str = "",
    app_name: str = "",
    bundle_id: str = "",
    port: int | None = None,
    service_name: str = "",
    record_type: str = "",
    record_value: Sequence[str] = (),
    technologies: Sequence[str] = (),
    page_title: str = "",
    status_code: int | None = None,
    params: Sequence[Any] = (),
    bound_domains: Sequence[str] = (),
    task_id: int | None = None,
    src: Mapping[str, Any] | None = None,
    enrich: bool = True,
    enable_c_segment: bool = False,
    now: Any = None,
    resolver: Any = None,
    client: Any = None,
    timeout: float | None = None,
    enrich_fn: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """**先 upsert 再 enrich**：写图 → 按 id 补全 → 回读，一次调用拿到两段事实。

    传 ``asset_id`` 时是对已有资产再观测一遍（重新 upsert 当前字段，再由补全刷新
    ``last_seen`` / ``technologies`` / ``record_value`` / ``favicon_mmh3``）；不传则先
    建一条新资产。``enrich=False`` 只写图不补全（离线/批量导入用）。
    """
    graph = graph if graph is not None else get_asset_graph()
    created = False
    if asset_id is not None:
        existing = graph.get(int(asset_id))
        if existing is None:
            raise AssetNotFoundError(asset_id)
        target_id = _reupsert(graph, existing, task_id=task_id, src=src)
    else:
        before = len(graph)
        target_id = upsert_asset(
            graph, asset_type=asset_type, url=url, method=method, domain=domain, ip=ip,
            app_name=app_name, bundle_id=bundle_id, port=port, service_name=service_name,
            record_type=record_type, record_value=record_value,
            technologies=technologies, page_title=page_title, status_code=status_code,
            params=params, bound_domains=bound_domains, task_id=task_id, src=src)
        created = len(graph) > before

    result: dict[str, Any] = {
        "asset_id": int(target_id),
        "created": created,
        "upserted": True,
        "enriched": False,
        "asset": (graph.get(int(target_id)) or Asset()).as_dict(),
        "outcome": None,
        "status": "",
    }
    if not enrich:
        return result

    enriched = enrich_asset_by_id(
        int(target_id), graph=graph, enable_c_segment=enable_c_segment, now=now,
        resolver=resolver, client=client, timeout=timeout, task_id=task_id,
        enrich_fn=enrich_fn)
    result.update({"enriched": True, "asset": enriched["asset"],
                   "outcome": enriched["outcome"], "status": enriched["status"]})
    return result


def upsert_and_enrich_many(
    graph: AssetGraph | None = None,
    items: Iterable[Mapping[str, Any]] = (),
    *,
    enrich: bool = True,
    task_id: int | None = None,
    **enrich_kwargs: Any,
) -> list[dict[str, Any]]:
    """批量 ``upsert_and_enrich``：逐条隔离，单条失败只记一条错误。"""
    graph = graph if graph is not None else get_asset_graph()
    out: list[dict[str, Any]] = []
    for item in items or ():
        payload = dict(item or {})
        payload.setdefault("task_id", task_id)
        try:
            out.append(upsert_and_enrich(graph, enrich=enrich, **payload, **enrich_kwargs))
        except Exception as exc:  # noqa: BLE001 - 批量里单条失败不能中断整批
            out.append({"asset_id": 0, "error": f"{type(exc).__name__}: {exc}"})
    return out


# =====================================================================================
# 任务级统一资产视图（UUID 任务 → 后端 TaskIdAlias 整数键）
# =====================================================================================
# 进程 AssetGraph 的 task_ids 是 int；AI 任务对外是 UUID。traffic / enrich / 资产 API
# 写入时都带 ``task_graph_key(uuid)``，这里按同一个别名键把任务资产读成 AI 可用的安全
# 结构（hosts/services/credentials/edges/assets），不把 auth 里的明文密码/token 带出去。

_VIEW_MASK = "***REDACTED***"
_SENSITIVE_KEY_PARTS = (
    "password", "passwd", "secret", "token", "api_key", "apikey", "cookie",
    "authorization", "private_key", "access_key",
)
_SENSITIVE_KEY_EXACT = {"pwd", "pass", "session", "credential", "credentials"}
_SECRET_PARAM_NAME_RE = re.compile(
    r"(pass(word|wd)?|pwd|secret|token|api[-_]?key|apikey|auth|session|sessid|"
    r"jsessionid|phpsessid|credential|private|signature|sign|otp|captcha)", re.I)


def _is_sensitive_key(key: Any) -> bool:
    norm = str(key or "").strip().lower().replace("-", "_")
    if norm in _SENSITIVE_KEY_EXACT:
        return True
    return any(part in norm for part in _SENSITIVE_KEY_PARTS)


def _scrub(value: Any, depth: int = 0) -> Any:
    """递归抹掉敏感键 + 常见秘密文本形态（Bearer / token= / Cookie: ...）。"""
    if depth > 16:
        return "<max-depth>"
    if isinstance(value, Mapping):
        out: dict[str, Any] = {}
        for key, item in value.items():
            name = str(key)
            if _is_sensitive_key(name):
                out[name] = _VIEW_MASK if item not in (None, "") else item
            else:
                out[name] = _scrub(item, depth + 1)
        return out
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_scrub(item, depth + 1) for item in value]
    if isinstance(value, str):
        return _redact_text(value)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return _redact_text(str(value))


def _safe_params(raw_params: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """参数样例值：敏感参数名整体抹掉，其余只做文本级脱敏。"""
    out: list[dict[str, Any]] = []
    for raw in raw_params or ():
        if not isinstance(raw, Mapping):
            continue
        name = str(raw.get("name") or "")
        value = str(raw.get("value") or "")
        if name and _SECRET_PARAM_NAME_RE.search(name):
            value = _VIEW_MASK if value else ""
        else:
            value = _redact_text(value)
        out.append({
            "location": str(raw.get("location") or ""),
            "name": name,
            "value": value,
            "sink": str(raw.get("sink") or ""),
            "precondition_ref": str(raw.get("precondition_ref") or ""),
        })
    return out


def _safe_credentials_from_asset(asset: Asset) -> list[dict[str, Any]]:
    """资产 auth → 安全凭证视图：只保留存在性/元数据，绝不含 password/token 值。"""
    out: list[dict[str, Any]] = []
    for auth in asset.auth:
        if (auth.type or "").strip().lower() == "session_ref" and auth.scope_hint:
            out.append({
                "session_id": auth.scope_hint,
                "label": auth.description or "",
                "role_tag": auth.username or "",
                "active": None,
                "type": auth.type,
                "source": "asset_auth",
                "asset_id": asset.id,
            })
            continue
        out.append({
            "type": auth.type,
            "username": auth.username,
            "description": _redact_text(auth.description or ""),
            "scope_hint": _redact_text(auth.scope_hint or ""),
            "expires_at": auth.expires_at,
            "has_password": bool(auth.password),
            "has_token": bool(auth.token),
            "active": None,
            "source": "asset_auth",
            "asset_id": asset.id,
        })
    return out


def _normalize_credential_ref(raw: Any, *, asset_id: int | None = None,
                              default_source: str = "legacy") -> dict[str, Any] | None:
    """外部/持久化的凭据引用 → 安全引用（仅 session_id / label / role_tag / active）。"""
    if isinstance(raw, Mapping):
        session_id = str(raw.get("session_id") or raw.get("sessionId") or "").strip()
        if not session_id:
            return None
        active = raw.get("active")
        if not isinstance(active, bool):
            active = None
        entry: dict[str, Any] = {
            "session_id": session_id,
            "label": _redact_text(str(raw.get("label") or "")),
            "role_tag": _redact_text(str(raw.get("role_tag") or raw.get("roleTag") or "")),
            "active": active,
            "source": str(raw.get("source") or default_source),
        }
    elif isinstance(raw, str) and raw.strip():
        entry = {"session_id": raw.strip(), "label": "", "role_tag": "",
                 "active": None, "source": default_source}
    else:
        return None
    if asset_id is not None:
        entry["asset_id"] = int(asset_id)
    return entry


def _credential_key(entry: Mapping[str, Any]) -> tuple:
    if entry.get("session_id"):
        return ("session", str(entry["session_id"]))
    return (
        "auth", str(entry.get("type") or ""), str(entry.get("username") or ""),
        str(entry.get("scope_hint") or ""), str(entry.get("description") or ""),
        bool(entry.get("has_password")), bool(entry.get("has_token")),
    )


def _merge_credential_refs(refs: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """按 session_id / auth 键去重并补齐空字段（不覆盖已有非空值）。"""
    merged: dict[tuple, dict[str, Any]] = {}
    for raw in refs or ():
        if not isinstance(raw, Mapping):
            continue
        entry = dict(raw)
        key = _credential_key(entry)
        current = merged.get(key)
        if current is None:
            merged[key] = entry
            continue
        for field in ("session_id", "label", "role_tag", "active", "type", "username",
                      "description", "scope_hint", "asset_id", "source"):
            if current.get(field) in (None, "") and entry.get(field) not in (None, ""):
                current[field] = entry[field]
    return list(merged.values())


def _dedupe_flat_credentials(entries: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple] = set()
    out: list[dict[str, Any]] = []
    for raw in entries or ():
        if not isinstance(raw, Mapping):
            continue
        entry = dict(raw)
        key = (str(entry.get("host") or ""), _credential_key(entry))
        if key in seen:
            continue
        seen.add(key)
        out.append(entry)
    return out


def _asset_host_name(asset: Asset) -> str:
    """资产归属的主机名（host 层视角），统一小写去尾点。"""
    if asset.type in ("root_domain", "subdomain"):
        return domain_key(asset.domain)
    if asset.type == "ip":
        return str(asset.ip or "").strip().lower().rstrip(".")
    if asset.type in ("http_service", "endpoint"):
        host = asset.domain or ""
        if not host and asset.url:
            try:
                host = parse_url_parts(asset.url)[0]
            except Exception:  # noqa: BLE001 - 畸形 URL 不应打挂读取
                host = ""
        return domain_key(host or asset.ip)
    if asset.type == "other_service":
        return domain_key(asset.domain or asset.ip)
    return ""


def _iso_ts(value: Any) -> str:
    try:
        number = float(value or 0.0)
    except (TypeError, ValueError):
        return ""
    if number <= 0:
        return ""
    return (datetime.fromtimestamp(number, tz=timezone.utc)
            .replace(microsecond=0).isoformat().replace("+00:00", "Z"))


def _jsonable_key(value: Any) -> Any:
    if isinstance(value, tuple):
        return [_jsonable_key(item) for item in value]
    if isinstance(value, list):
        return [_jsonable_key(item) for item in value]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)


def _service_entries_from_asset(asset: Asset) -> list[dict[str, Any]]:
    """http_service / other_service 资产 → 旧契约兼容的 service 视图。"""
    if asset.type not in ("http_service", "other_service"):
        return []
    if asset.type == "http_service":
        try:
            scheme = (urlsplit(asset.url or "").scheme or "").lower()
        except ValueError:
            scheme = ""
        protocol = scheme or "http"
        port = asset.port
        if port is None:
            try:
                port = parse_url_parts(asset.url)[1]
            except Exception:  # noqa: BLE001
                port = None
        extra_sample = (str(asset.extra.get("sample_url") or "")
                        if isinstance(asset.extra, Mapping) else "")
        sample_url = extra_sample or asset.url or ""
        service_name = asset.service_name or ""
    else:
        protocol = (asset.service_name or "tcp").lower()
        port = asset.port
        sample_url = str(asset.extra.get("sample_url") or "") if isinstance(asset.extra, Mapping) else ""
        service_name = asset.service_name or protocol
    service_id = f"{port}/{protocol}" if port else asset.ref()
    entry = {
        "id": service_id,
        "asset_id": asset.id,
        "asset_type": asset.type,
        "host": _asset_host_name(asset),
        "port": port,
        "protocol": protocol,
        "service_name": service_name,
        "last_status": asset.status_code,
        "status_code": asset.status_code,
        "sample_url": sample_url,
        "url": sample_url,
        "page_title": asset.page_title,
        "technologies": list(asset.technologies or []),
        "channel_id": (str(asset.extra.get("channel_id") or "")
                       if isinstance(asset.extra, Mapping) else ""),
        "banner": (str(asset.extra.get("banner") or "")
                   if isinstance(asset.extra, Mapping) else ""),
        "first_seen": _iso_ts(asset.first_seen_ts),
        "last_seen": asset.last_seen or "",
        "source": asset.task_source or (
            str(asset.src.get("tool") or "") if isinstance(asset.src, Mapping) else ""),
        "extra": _scrub(asset.extra),
    }
    return [_scrub(entry)]


def _safe_asset_dict(asset: Asset, *, task_key: int | None = None) -> dict[str, Any]:
    """单条任务资产 → 安全导出（auth 只留存在性，参数样例按敏感名抹掉）。"""
    raw = asset.as_dict()
    raw_params = raw.pop("params", []) or []
    raw.pop("auth", None)
    safe = _scrub(raw)
    if task_key is not None:
        # 视图按任务隔离：共享资产不把其他任务的 task_id 暴露给当前 AI 任务。
        safe["task_ids"] = [int(task_key)]
    safe["auth"] = _safe_credentials_from_asset(asset)
    safe["params"] = _safe_params(raw_params)
    safe["asset_id"] = safe.get("id")
    safe["ref"] = _scrub(asset.ref())
    safe["natural_key"] = _scrub(_jsonable_key(asset.natural_key()))
    return safe


def _credential_refs_for_host(graph: AssetGraph, asset_key: int, host: str) -> list[dict[str, Any]]:
    """该任务里同一主机上已记录的凭据引用（用于合并而非覆盖）。"""
    host_key = domain_key(host)
    refs: list[dict[str, Any]] = []
    for asset in graph.iter_assets():
        if asset_key not in (asset.task_ids or []):
            continue
        if _asset_host_name(asset) != host_key:
            continue
        for raw in (asset.extra.get("credential_refs") or []):
            entry = _normalize_credential_ref(raw, asset_id=asset.id)
            if entry is not None:
                refs.append(entry)
    return _merge_credential_refs(refs)


def _url_host(host: str) -> str:
    return f"[{host}]" if ":" in host and is_ip(host) else host


def _base_service_url(host: str, port: int | None, protocol: str) -> str:
    netloc = _url_host(host)
    default_port = 443 if protocol == "https" else 80
    if port and int(port) != default_port:
        netloc = f"{netloc}:{int(port)}"
    return f"{protocol}://{netloc}"


def _upsert_host_asset(graph: AssetGraph, key: int, host: str,
                       refs: Sequence[Mapping[str, Any]], src: Mapping[str, Any],
                       extra: Mapping[str, Any] | None = None) -> int:
    payload_extra = {"credential_refs": [dict(ref) for ref in refs]}
    if extra:
        payload_extra.update(dict(extra))
    if is_ip(host):
        item = {"type": "ip", "ip": host, "task_id": key, "src": dict(src),
                "extra": payload_extra}
    else:
        item = {"type": "subdomain", "domain": host, "task_id": key, "src": dict(src),
                "extra": payload_extra}
    return int(graph.upsert_many([item])[0])


def _legacy_service_item(key: int, host: str, service: Mapping[str, Any],
                         src: Mapping[str, Any]) -> dict[str, Any] | None:
    """旧 backend service 节点 → upsert_many 条目；http(s) 落 http_service，其余落 other_service。"""
    port = _as_int(service.get("port")) or 0
    protocol = str(service.get("protocol") or "").strip().lower()
    sample_url = str(service.get("sample_url") or "").strip()
    if not protocol:
        protocol = "https" if port == 443 else "http"
    if protocol not in ("http", "https") and sample_url.lower().startswith(("http://", "https://")):
        try:
            protocol = urlsplit(sample_url).scheme.lower()
        except ValueError:
            pass
    extra: dict[str, Any] = {
        "sample_url": sample_url,
        "channel_id": str(service.get("channel_id") or ""),
        "banner": str(service.get("banner") or ""),
        "legacy_service_id": str(service.get("id") or ""),
        "legacy": True,
    }
    if protocol in ("http", "https") or sample_url.lower().startswith(("http://", "https://")):
        url = sample_url or _base_service_url(host, port, protocol or "http")
        item: dict[str, Any] = {
            "type": "http_service", "url": url, "task_id": key, "src": dict(src),
            "extra": extra,
        }
        status = _as_int(service.get("last_status"))
        if status is not None:
            item["status_code"] = status
        return item
    if port <= 0:
        return None
    return {
        "type": "other_service",
        "domain": "" if is_ip(host) else host,
        "ip": host if is_ip(host) else "",
        "port": port,
        "service_name": protocol or "tcp",
        "task_id": key,
        "src": dict(src),
        "extra": extra,
    }


def _legacy_credential_refs(raw_credentials: Any) -> list[dict[str, Any]]:
    """只取 session 引用；旧对象里即使混入 password/token 也一律丢弃。"""
    out: list[dict[str, Any]] = []
    for raw in _as_list(raw_credentials):
        entry = _normalize_credential_ref(raw, default_source="legacy")
        if entry is not None:
            out.append(entry)
    return _merge_credential_refs(out)


def _empty_task_view(task_id: str, key: int | None, *, version: int = 0) -> dict[str, Any]:
    return {
        "task_id": task_id,
        "task_key": key,
        "version": int(version or 0),
        "updated_at": "",
        "hosts": [],
        "services": [],
        "credentials": [],
        "edges": [],
        "assets": [],
        "asset_ids": [],
        "asset_keys": [],
        "host_count": 0,
        "service_count": 0,
        "credential_count": 0,
    }


def _graph_version(graph: AssetGraph) -> int:
    try:
        return int(getattr(graph, "_mutations", 0) or 0)
    except (TypeError, ValueError):
        return 0


def get_task_asset_view(task_id: Any = "", *, graph: AssetGraph | None = None,
                        asset_key: int | None = None) -> dict[str, Any]:
    """任务级统一视图：进程 ``AssetGraph`` 中属于该任务（别名键）的安全资产快照。

    返回键兼容旧 ``asset_graph_get``：``hosts`` / ``edges`` / 计数 / ``version`` /
    ``updated_at``；另给 AI 读的 ``assets``（安全脱敏 + 原始 asset id / natural_key）、
    顶层扁平 ``services`` / ``credentials``。按 ``task_graph_key(task_id)`` 过滤，
    传 ``asset_key`` 时使用显式整数键。没有别名键或没有资产时返回空视图（不抛异常）。
    """
    graph = graph if graph is not None else get_asset_graph()
    tid = "" if task_id is None else str(task_id)
    key = resolve_task_key(task_id, asset_key)
    version = _graph_version(graph)
    if key is None:
        return _empty_task_view(tid, None, version=version)
    task_assets = [asset for asset in graph.iter_assets()
                   if key in (asset.task_ids or [])]
    if not task_assets:
        return _empty_task_view(tid, key, version=version)

    asset_id_set = {int(asset.id) for asset in task_assets}
    hosts_map: dict[str, dict[str, Any]] = {}
    loose_credentials: list[dict[str, Any]] = []

    def ensure_host(name: str) -> dict[str, Any] | None:
        clean = domain_key(name)
        if not clean:
            return None
        host = hosts_map.get(clean)
        if host is None:
            host = {
                "host": clean,
                "first_seen": "",
                "last_seen": "",
                "services": [],
                "credentials": [],
                "asset_ids": [],
                "asset_types": [],
            }
            hosts_map[clean] = host
        return host

    def touch_host(host: dict[str, Any], asset: Asset) -> None:
        if int(asset.id) not in host["asset_ids"]:
            host["asset_ids"].append(int(asset.id))
        if asset.type not in host["asset_types"]:
            host["asset_types"].append(asset.type)
        first_seen = _iso_ts(asset.first_seen_ts)
        if first_seen and (not host["first_seen"] or first_seen < host["first_seen"]):
            host["first_seen"] = first_seen
        last_seen = str(asset.last_seen or "")
        if last_seen and last_seen > host["last_seen"]:
            host["last_seen"] = last_seen

    for asset in task_assets:
        host_name = _asset_host_name(asset)
        host = ensure_host(host_name) if host_name else None
        credentials = _safe_credentials_from_asset(asset)
        for raw in (asset.extra.get("credential_refs") or []):
            entry = _normalize_credential_ref(raw, asset_id=asset.id)
            if entry is not None:
                credentials.append(entry)
        if host is not None:
            touch_host(host, asset)
            host["credentials"].extend(credentials)
            for service in _service_entries_from_asset(asset):
                host["services"].append(service)
        else:
            loose_credentials.extend(credentials)

    hosts: list[dict[str, Any]] = []
    services: list[dict[str, Any]] = []
    credentials_flat: list[dict[str, Any]] = []
    for name in sorted(hosts_map):
        host = hosts_map[name]
        host["asset_ids"] = sorted(set(host["asset_ids"]))
        host["asset_types"] = sorted(set(host["asset_types"]))
        host["credentials"] = _merge_credential_refs(host["credentials"])
        hosts.append(host)
        for service in host["services"]:
            item = dict(service)
            item["host"] = name
            services.append(item)
        for credential in host["credentials"]:
            item = dict(credential)
            item["host"] = name
            credentials_flat.append(item)
    credentials_flat = _dedupe_flat_credentials(credentials_flat)
    credentials_flat = _dedupe_flat_credentials([*credentials_flat, *loose_credentials])

    edges: list[dict[str, Any]] = []
    seen_edges: set[tuple] = set()

    def add_edge(edge: dict[str, Any]) -> None:
        marker = (str(edge.get("from") or ""), str(edge.get("to") or ""),
                  str(edge.get("type") or ""))
        if marker in seen_edges:
            return
        seen_edges.add(marker)
        edges.append(edge)

    for host in hosts:
        for service in host["services"]:
            add_edge({
                "from": f"host:{host['host']}",
                "to": f"service:{host['host']}:{service.get('id')}",
                "type": "host_service",
            })
    for host in hosts:
        for credential in host["credentials"]:
            session_id = credential.get("session_id")
            if session_id:
                add_edge({
                    "from": f"credential:{session_id}",
                    "to": f"host:{host['host']}",
                    "type": "credential_use",
                })
    try:
        relations = graph.build_relations()
    except Exception:  # noqa: BLE001 - 关系计算失败不能挡住资产读取
        relations = []
    for relation in relations:
        # actor_company 的 source_ref 可能把 auth.token 拼进 ref；凭证边已由
        # credential_use 单独给出，这里跳过 actor 层，避免任何 secret 值进入读模型。
        if relation.layer == "actor" or relation.relation == "actor_company":
            continue
        ids = [int(i) for i in (relation.source_id, relation.target_id) if i is not None]
        if not ids or not any(i in asset_id_set for i in ids):
            continue
        if len(ids) == 2 and not all(i in asset_id_set for i in ids):
            continue
        edge = _scrub({
            "from": relation.source_ref,
            "to": relation.target_ref,
            "type": relation.relation,
            "relation": relation.relation,
            "layer": relation.layer,
            "source_ref": relation.source_ref,
            "target_ref": relation.target_ref,
            "source_id": relation.source_id,
            "target_id": relation.target_id,
            "evidence_ids": list(relation.evidence_ids),
            "reason": relation.reason or "",
        })
        add_edge(edge)

    assets = [_safe_asset_dict(asset, task_key=key) for asset in task_assets]
    updated_at = max((str(asset.last_seen or "") for asset in task_assets), default="")
    return {
        "task_id": tid,
        "task_key": key,
        "version": version,
        "updated_at": updated_at,
        "hosts": hosts,
        "services": services,
        "credentials": credentials_flat,
        "edges": edges,
        "assets": assets,
        "asset_ids": [int(asset.id) for asset in task_assets],
        "asset_keys": [
            {"asset_id": int(asset.id), "ref": _scrub(asset.ref()),
             "natural_key": _scrub(_jsonable_key(asset.natural_key()))}
            for asset in task_assets
        ],
        "host_count": len(hosts),
        "service_count": len(services),
        "credential_count": len(credentials_flat),
    }


def task_asset_digest(task_id: Any = "", *, graph: AssetGraph | None = None,
                      asset_key: int | None = None, limit: int = 20) -> dict[str, Any]:
    """有界的任务资产摘要，供 reasoner payload 使用（不放明文凭证/参数）。"""
    graph = graph if graph is not None else get_asset_graph()
    view = get_task_asset_view(task_id, graph=graph, asset_key=asset_key)
    assets = list(view.get("assets") or [])
    items: list[dict[str, Any]] = []
    for asset in assets[: max(0, int(limit))]:
        item: dict[str, Any] = {}
        for key in ("asset_id", "ref", "type", "domain", "ip", "url", "method", "port",
                    "service_name", "status_code", "title", "source", "last_seen"):
            value = asset.get(key)
            if value in (None, "", [], {}):
                continue
            if isinstance(value, str):
                value = value[:300]
            item[key] = value
        technologies = [str(v)[:80] for v in (asset.get("technologies") or [])[:10]]
        if technologies:
            item["technologies"] = technologies
        if item:
            items.append(item)
    bound_items: list[dict[str, Any]] = []
    bound_total = 0
    try:
        from app.runtime.task_assets import get_task_asset_store

        bindings = get_task_asset_store().list_bindings(str(task_id))
        bound_total = len(bindings)
        for asset_id in bindings[:max(0, int(limit))]:
            asset = graph.get(int(asset_id))
            if asset is None:
                continue
            safe = _safe_asset_dict(asset, task_key=view.get("task_key"))
            item: dict[str, Any] = {
                "asset_id": int(asset.id), "ref": safe.get("ref"),
                "type": asset.type, "domain": asset.domain, "ip": asset.ip,
                "url": asset.url, "method": asset.method, "port": asset.port,
                "service_name": asset.service_name,
            }
            item = {k: (v[:300] if isinstance(v, str) else v)
                    for k, v in item.items() if v not in (None, "", [], {})}
            if item:
                bound_items.append(item)
    except Exception as exc:  # noqa: BLE001 - 绑定读取失败不阻断资产摘要
        logger.warning("task asset bindings unavailable: %s", exc)
    if not assets and not bound_items:
        return {}
    out = {
        "task_key": view.get("task_key"),
        "asset_count": len(assets),
        "host_count": int(view.get("host_count") or 0),
        "service_count": int(view.get("service_count") or 0),
        "credential_count": int(view.get("credential_count") or 0),
        "assets": items,
        "truncated": len(assets) > len(items),
        "note": "known task assets from the shared runtime AssetGraph; use asset_graph_get for detail",
    }
    if bound_items or bound_total:
        out["bound_asset_count"] = bound_total
        out["bound_assets"] = bound_items
        out["bound_note"] = "task_asset_bindings are operator-selected context, not extra authorization"
    return out


def import_legacy_asset_graph(task_id: Any, legacy_graph: Mapping[str, Any] | None, *,
                              graph: AssetGraph | None = None,
                              asset_key: int | None = None) -> dict[str, Any]:
    """把后端旧 pivot ``asset_graph`` 节点并入进程 AssetGraph（按任务别名键）。

    只迁移 host / service / credential 引用（``session_id`` 等），忽略任何 password /
    token / cookie 字段；来源记为 ``src={"tool": "pivot", "legacy": True, ...}``。
    幂等：同自然键合并不新增；凭据引用先读取已有值再合并。返回导入计数与 asset_id。
    """
    graph = graph if graph is not None else get_asset_graph()
    tid = "" if task_id is None else str(task_id)
    key = resolve_task_key(task_id, asset_key)
    result: dict[str, Any] = {
        "task_id": tid, "task_key": key, "imported": False,
        "host_count": 0, "service_count": 0, "credential_count": 0,
        "asset_ids": [], "errors": [],
        "legacy_version": (legacy_graph.get("version")
                           if isinstance(legacy_graph, Mapping) else None),
        "legacy_updated_at": (legacy_graph.get("updated_at")
                              if isinstance(legacy_graph, Mapping) else None),
    }
    if key is None:
        result["reason"] = "task id has no asset-graph alias"
        return result
    if not isinstance(legacy_graph, Mapping):
        result["reason"] = "legacy asset graph is not a mapping"
        return result

    raw_hosts = legacy_graph.get("hosts") or []
    if isinstance(raw_hosts, Mapping):
        host_items: list[Mapping[str, Any]] = []
        for host_name, raw_node in raw_hosts.items():
            if isinstance(raw_node, Mapping):
                item = dict(raw_node)
                item.setdefault("host", host_name)
                host_items.append(item)
    elif isinstance(raw_hosts, (list, tuple)):
        host_items = [item for item in raw_hosts if isinstance(item, Mapping)]
    else:
        host_items = []

    seen_credentials: set[tuple] = set()
    for raw_node in host_items:
        host = str(raw_node.get("host") or "").strip().lower().rstrip(".")
        if not host:
            continue
        src_host = {
            "tool": "pivot", "legacy": True, "stage": "import_legacy_asset_graph",
            "summary": f"legacy pivot asset graph host {host}",
        }
        refs = _merge_credential_refs([
            *_credential_refs_for_host(graph, key, host),
            *_legacy_credential_refs(raw_node.get("credentials")),
        ])
        for ref in refs:
            if ref.get("session_id"):
                seen_credentials.add(("session", str(ref["session_id"])))
        try:
            host_id = _upsert_host_asset(
                graph, key, host, refs, src_host,
                extra={"legacy": True, "legacy_host": {
                    "first_seen": str(raw_node.get("first_seen") or ""),
                    "last_seen": str(raw_node.get("last_seen") or ""),
                }})
            result["asset_ids"].append(host_id)
            result["host_count"] += 1
        except Exception as exc:  # noqa: BLE001 - 单节点坏数据不拖垮整图导入
            result["errors"].append(f"host {host}: {type(exc).__name__}: {exc}")
        for raw_service in _as_list(raw_node.get("services")):
            if not isinstance(raw_service, Mapping):
                continue
            src_service = {
                "tool": "pivot", "legacy": True, "stage": "import_legacy_asset_graph",
                "summary": f"legacy pivot service {raw_service.get('id') or raw_service.get('port') or ''}@{host}",
            }
            item = _legacy_service_item(key, host, raw_service, src_service)
            if item is None:
                continue
            try:
                service_id = int(graph.upsert_many([item])[0])
                result["asset_ids"].append(service_id)
                result["service_count"] += 1
            except Exception as exc:  # noqa: BLE001
                result["errors"].append(
                    f"service {host}:{raw_service.get('port')}: {type(exc).__name__}: {exc}")
    result["credential_count"] = len(seen_credentials)
    result["asset_ids"] = sorted(set(result["asset_ids"]))
    result["imported"] = bool(result["asset_ids"])
    return result


def sync_pivot_node(task_id: Any, node: Mapping[str, Any] | None, *,
                    graph: AssetGraph | None = None,
                    asset_key: int | None = None) -> dict[str, Any]:
    """把一次成功的 pivot 节点（host/port/protocol/status/url）同步进进程 AssetGraph。

    ``exec_channel`` 在 backend ``write_asset_node`` 成功后调用；按任务别名键写入，
    provenance 为 ``tool="pivot"``，sessionId 只作为凭据引用保存。返回同步结果。
    """
    graph = graph if graph is not None else get_asset_graph()
    tid = "" if task_id is None else str(task_id)
    key = resolve_task_key(task_id, asset_key)
    result: dict[str, Any] = {
        "task_id": tid, "task_key": key, "synced": False, "asset_ids": [], "errors": [],
    }
    if key is None:
        result["reason"] = "task id has no asset-graph alias"
        return result
    if not isinstance(node, Mapping):
        result["reason"] = "pivot node is not a mapping"
        return result
    host = str(node.get("host") or "").strip().lower().rstrip(".")
    if not host:
        result["reason"] = "pivot node has no host"
        return result
    port = _as_int(node.get("port")) or 0
    url = str(node.get("url") or "").strip()
    protocol = str(node.get("protocol") or "").strip().lower()
    if not protocol:
        try:
            protocol = (urlsplit(url).scheme.lower() if url else "")
        except ValueError:
            protocol = ""
        protocol = protocol or ("https" if port == 443 else "http")
    channel_id = str(node.get("channelId") or node.get("channel_id") or "")
    session_id = str(node.get("sessionId") or node.get("session_id") or "").strip()
    banner = str(node.get("banner") or "")
    status = node.get("status")
    if status is None:
        status = node.get("last_status")
    if status is None:
        status = node.get("status_code")

    src_host = {
        "tool": "pivot", "stage": "pivot_exec",
        "summary": f"pivot target {host}", "channel_id": channel_id,
    }
    src_service = {
        "tool": "pivot", "stage": "pivot_exec",
        "summary": f"pivot {protocol} {host}:{port or ''}".strip(),
        "channel_id": channel_id,
    }
    refs = _credential_refs_for_host(graph, key, host)
    if session_id:
        fresh = _normalize_credential_ref({
            "session_id": session_id,
            "label": node.get("label") or "",
            "role_tag": node.get("role_tag") or "",
            "active": node.get("active"),
            "source": "pivot",
        }, default_source="pivot")
        if fresh is not None:
            refs = _merge_credential_refs([*refs, fresh])
    try:
        host_id = _upsert_host_asset(graph, key, host, refs, src_host)
        result["asset_ids"].append(host_id)
    except Exception as exc:  # noqa: BLE001
        result["errors"].append(f"host {host}: {type(exc).__name__}: {exc}")

    if protocol in ("http", "https"):
        base_url = _base_service_url(host, port, protocol)
        extra = {
            "sample_url": url or base_url,
            "channel_id": channel_id,
            "banner": banner,
            "pivot": True,
        }
        item: dict[str, Any] = {
            "type": "http_service", "url": base_url, "task_id": key,
            "src": src_service, "extra": extra,
        }
        if status is not None:
            item["status_code"] = status
    elif port > 0:
        item = {
            "type": "other_service",
            "domain": "" if is_ip(host) else host,
            "ip": host if is_ip(host) else "",
            "port": port,
            "service_name": protocol or "tcp",
            "task_id": key,
            "src": src_service,
            "extra": {"sample_url": url, "channel_id": channel_id, "banner": banner,
                      "pivot": True},
        }
    else:
        item = None
        result["errors"].append(f"service {host}:{port}: unsupported pivot service")
    if item is not None:
        try:
            service_id = int(graph.upsert_many([item])[0])
            result["asset_ids"].append(service_id)
        except Exception as exc:  # noqa: BLE001
            result["errors"].append(
                f"service {host}:{port or ''}: {type(exc).__name__}: {exc}")
    result["asset_ids"] = sorted(set(result["asset_ids"]))
    result["synced"] = bool(result["asset_ids"])
    result["host"] = host
    result["port"] = port
    result["protocol"] = protocol
    return result
