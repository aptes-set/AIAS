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

import math
from typing import Any, Callable, Iterable, Mapping, Sequence

from app.enrich import enrich_asset as _real_enrich_asset
from app.runtime import asset_dsl
from app.runtime.asset_graph import Asset, AssetGraph, coerce_asset_type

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
    "set_enrich_defaults",
    "enrich_defaults",
]

DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 200
#: 补全时的注入默认值（测试用假 resolver / 假 httpx 覆盖，生产为 None = 真实网络）。
_ENRICH_DEFAULTS: dict[str, Any] = {"resolver": None, "client": None, "timeout": None}

# --------------------------------------------------------------------------- 图实例
_GRAPH: AssetGraph | None = None


def get_asset_graph() -> AssetGraph:
    """进程级资产图（懒创建）。router、工具层与流量录制共用同一张图。"""
    global _GRAPH
    if _GRAPH is None:
        _GRAPH = AssetGraph()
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
