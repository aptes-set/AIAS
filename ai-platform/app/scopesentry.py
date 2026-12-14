"""ARTEX A9 对等实现：ScopeSentry 数据源同步（``server/sync_scopesentry.go``）。

ScopeSentry 是一台 ASM 资产测绘平台，"某个项目/任务下到底有哪些资产"由它做唯一
真源。对外形态是**一条 http 传输的 MCP 数据源**：JSON-RPC 2.0 POST，凭据走
``X-API-Key`` 头，工具面固定为 ``list_projects_data`` / ``list_tasks`` /
``get_project`` / ``list_assets``。

这一层做三件事，与 Go 侧一一对应：

1. :class:`ScopeSentryClient` —— 最小 MCP over HTTP 客户端，只覆盖 ``tools/list``
   与 ``tools/call``：``result.content`` 里的 text 块按序拼接后解析，``isError``
   翻成领域异常，SSE 应答从 ``data:`` 帧里挑 id 匹配的 JSON-RPC 结果。
2. :class:`DataSourceStore` —— 数据源配置（url / api key / enabled / tools）的存取。
   :class:`JsonDataSourceStore` 原子写（临时文件 + ``os.replace``），半截 JSON 不会把
   配置读成空；``status()`` 只回"key 配没配"，**永不回明文**。
3. :class:`ScopeSentryService` —— 状态探活、项目/任务列表，以及**真入库**的分页同步：
   ``list_assets`` 一页页拉到短页/空页为止，单类型封顶 ``MAX_PER_TYPE``（截断写
   warning），同一次同步内按 (kind, key) 去重，再映射成资产图（subdomain /
   http_service / other_service / app，顺带补 ip）；项目维度可按
   ``get_project.target`` 建公司。

依赖全部可注入（``client_factory`` / ``store`` / ``asset_sink`` / ``company_sink``），
所以单测不用真联网，也不用真资产图。

已知边界
--------
* 只发 ``tools/list`` / ``tools/call``，**不发** ``initialize``：ScopeSentry 的
  Streamable HTTP 是无状态实现，不需要握手。对端若强制 ``initialize`` +
  ``Mcp-Session-Id`` 透传，在 :class:`ScopeSentryClient` 里补一步即可（留了
  :meth:`ScopeSentryClient.request` 这个口子）。
* SSE 只做"整段响应里挑 id 匹配的 JSON-RPC 应答"，不做长连接流式消费、不接服务端
  主动推送（``notifications/*`` 一律忽略）。
* ``list_assets`` 的 filter 形状固定成 ``{"project": [id]}`` / ``{"task": [name]}``，
  与 Go 侧一致；服务端若把 filter 当字符串处理，需要在此处改形状。
* ``app`` 的 category / description / icp 与 service 的 favicon(mmh3) 在
  :func:`app.runtime.asset_service.upsert_asset` 的签名里没有落点，随 ``src``
  溯源信息一起存，不丢但也不进资产字段。
"""

from __future__ import annotations

import abc
import inspect
import json
import logging
import os
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import httpx

logger = logging.getLogger(__name__)

__all__ = [
    "API_KEY_HEADER",
    "DATASOURCE_NAME",
    "DEFAULT_ASSET_TYPES",
    "DEFAULT_CONFIG_PATH",
    "DEFAULT_PAGE_SIZE",
    "ENV_CONFIG_PATH",
    "MAX_PER_TYPE",
    "MAX_PAGE_SIZE",
    "MCP_ASSET_TYPES",
    "SYNCED_KEYS",
    "AssetServiceSink",
    "DataSourceStore",
    "JsonDataSourceStore",
    "MemoryDataSourceStore",
    "ScopeSentryClient",
    "ScopeSentryConfigError",
    "ScopeSentryError",
    "ScopeSentryProtocolError",
    "ScopeSentryRequestError",
    "ScopeSentryRpcError",
    "ScopeSentryService",
    "ScopeSentryToolError",
    "ScopeSentryTransportError",
    "SyncRequest",
    "build_default_store",
    "default_config_path",
]

#: 单目标单类型的入库保护上限（Go ``syncMaxPerType``）。
MAX_PER_TYPE = 5000
#: 分页默认页长（Go ``syncDefaultPage``）。
DEFAULT_PAGE_SIZE = 100
#: 服务端 pageSize 上限（Go 侧 pageSize > 500 视为非法，回退默认值）。
MAX_PAGE_SIZE = 500
#: 单次 RPC 超时。
DEFAULT_TIMEOUT = 20.0
#: 数据源在 MCP 清单里的名字（Go ``scopeSentryMCPName``）。
DATASOURCE_NAME = "ScopeSentry"
#: 默认同步的资产类型（Go 的 ``[]string{"subdomain", "service", "app"}``）。
DEFAULT_ASSET_TYPES: tuple[str, ...] = ("subdomain", "service", "app")
#: 统计口径里的四个键（与 Go 的 ``synced`` map 一致）。
SYNCED_KEYS: tuple[str, ...] = ("subdomain", "app", "service", "ip")
#: AIAS 的 asset_type → ScopeSentry 的 ``list_assets.asset_type``。
MCP_ASSET_TYPES: Mapping[str, str] = {
    "subdomain": "subdomain",
    "service": "asset",
    "app": "app",
}
#: 配置文件路径覆盖项；默认 ``data/scopesentry.json``（相对 ai-platform 根）。
ENV_CONFIG_PATH = "AIAS_SCOPESENTRY_CONFIG"
DEFAULT_CONFIG_PATH = os.path.join("data", "scopesentry.json")
#: ScopeSentry 的凭据头（不是 ``Authorization``）。
API_KEY_HEADER = "X-API-Key"
#: MCP 协议版本（只用于 UA/探测注释，不参与握手）。
PROTOCOL_VERSION = "2025-06-18"

_DIMENSIONS: tuple[str, ...] = ("project", "task")


# --------------------------------------------------------------------------- 领域异常


class ScopeSentryError(RuntimeError):
    """ScopeSentry 相关错误的基类；``code`` 供 HTTP 层落到 ``detail.code``。"""

    code = "scopesentry_error"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        if code:
            self.code = code


class ScopeSentryRequestError(ScopeSentryError):
    """调用方传参不合法（dimension / targets / asset_types）。→ 400"""

    code = "invalid_sync_request"


class ScopeSentryConfigError(ScopeSentryError):
    """数据源没配 url / 配置读不出来。→ 400"""

    code = "scopesentry_not_configured"


class ScopeSentryTransportError(ScopeSentryError):
    """网络层失败（连不上、HTTP 4xx/5xx、超时）。→ 502"""

    code = "scopesentry_unreachable"


class ScopeSentryProtocolError(ScopeSentryError):
    """应答不是预期的 JSON-RPC / 工具返回不是 JSON。→ 502"""

    code = "scopesentry_bad_response"


class ScopeSentryRpcError(ScopeSentryError):
    """JSON-RPC 层返回了 ``error`` 对象。→ 502"""

    code = "scopesentry_rpc_error"


class ScopeSentryToolError(ScopeSentryError):
    """工具返回 ``isError: true``（业务侧失败，不是传输失败）。→ 502"""

    code = "scopesentry_tool_error"


# --------------------------------------------------------------------------- 小工具


def _clip(text: Any, limit: int = 400) -> str:
    value = str(text or "").replace("\n", " ").strip()
    return value if len(value) <= limit else value[:limit] + "…"


def _as_str_list(value: Any) -> list[str]:
    """宽松地把任意 JSON 值摊成字符串列表（``value`` 常是 list 或逗号串）。"""
    if value is None:
        return []
    if isinstance(value, str):
        text = value.strip()
        return [text] if text else []
    if isinstance(value, Mapping):
        return []
    if isinstance(value, (list, tuple, set, frozenset)):
        out: list[str] = []
        for item in value:
            if isinstance(item, Mapping):
                continue
            text = str(item).strip()
            if text:
                out.append(text)
        return out
    text = str(value).strip()
    return [text] if text else []


def _as_int(value: Any) -> int | None:
    """宽松转 int：``"80"`` / ``80`` / ``80.0`` 都收，其它回 ``None``。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value == value and value not in (float("inf"), float("-inf")) else None
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value).strip().lower() in {"1", "true", "yes", "on", "y"}


async def _maybe_await(value: Any) -> Any:
    """同步/异步两种依赖实现都能用（注入的 sink 常见是同步函数）。"""
    if inspect.isawaitable(value):
        return await value
    return value


async def _close_client(client: Any) -> None:
    closer = getattr(client, "aclose", None)
    if closer is None:
        return
    try:
        await _maybe_await(closer())
    except Exception:  # noqa: BLE001 - 收尾失败不影响结果
        logger.debug("ScopeSentry client close failed", exc_info=True)


def _json_from_sse(text: str, request_id: int | None) -> Any:
    """从 SSE 文本里挑一条 JSON-RPC 应答（优先 id 匹配，其次任意 result/error）。"""
    frames: list[str] = []
    buffer: list[str] = []
    for line in text.splitlines():
        if not line.strip():
            if buffer:
                frames.append("\n".join(buffer))
                buffer = []
            continue
        if line.startswith(":"):
            continue
        buffer.append(line)
    if buffer:
        frames.append("\n".join(buffer))

    payloads: list[Any] = []
    for frame in frames:
        data_lines = [line[5:].lstrip() for line in frame.splitlines()
                      if line.startswith("data:")]
        if not data_lines:
            continue
        blob = "\n".join(data_lines).strip()
        if not blob or blob == "[DONE]":
            continue
        try:
            payloads.append(json.loads(blob))
        except ValueError:
            continue
    for payload in payloads:
        if isinstance(payload, dict) and payload.get("id") == request_id:
            return payload
    for payload in payloads:
        if isinstance(payload, dict) and ("result" in payload or "error" in payload):
            return payload
    raise ScopeSentryProtocolError("SSE 应答里没有可用的 JSON-RPC 结果")


def _result_text(result: Mapping[str, Any]) -> str:
    """把 ``result`` 摊成文本：``content`` 里 text 块按序拼接。"""
    content = result.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, Sequence) and not isinstance(content, (bytes, bytearray)):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, Mapping):
                text = block.get("text")
                if isinstance(text, str) and text:
                    parts.append(text)
        if parts:
            return "".join(parts)
    text = result.get("text")
    if isinstance(text, str):
        return text
    structured = result.get("structuredContent")
    if structured is not None:
        try:
            return json.dumps(structured, ensure_ascii=False)
        except (TypeError, ValueError):
            return str(structured)
    return ""


# --------------------------------------------------------------------------- MCP 客户端


class ScopeSentryClient:
    """ScopeSentry 的 MCP over HTTP 客户端（JSON-RPC 2.0，``X-API-Key`` 头）。

    只覆盖 :meth:`list_tools` 与 :meth:`call_tool` 两个面。``transport`` 可注入
    （单测用 ``httpx.MockTransport`` 走完整解析路径，不联网）。
    """

    def __init__(self, url: str, api_key: str = "", *, timeout: float = DEFAULT_TIMEOUT,
                 transport: httpx.AsyncBaseTransport | None = None,
                 headers: Mapping[str, str] | None = None) -> None:
        self.url = str(url or "").strip()
        self.api_key = str(api_key or "").strip()
        self.timeout = float(timeout or DEFAULT_TIMEOUT)
        self._transport = transport
        self._extra_headers = {str(k): str(v) for k, v in (headers or {}).items()}
        self._client: httpx.AsyncClient | None = None
        self._next_id = 0

    # -- 生命周期 -------------------------------------------------------
    def _ensure_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(self.timeout),
                transport=self._transport,
                follow_redirects=True,
            )
        return self._client

    async def aclose(self) -> None:
        client, self._client = self._client, None
        if client is not None:
            await client.aclose()

    async def __aenter__(self) -> "ScopeSentryClient":
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.aclose()

    # -- 传输 -----------------------------------------------------------
    def _headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "User-Agent": f"aias-scopesentry/{PROTOCOL_VERSION}",
        }
        if self.api_key:
            headers[API_KEY_HEADER] = self.api_key
        headers.update(self._extra_headers)
        return headers

    async def _post(self, payload: Mapping[str, Any]) -> httpx.Response:
        if not self.url:
            raise ScopeSentryConfigError("数据源 ScopeSentry 未配置 URL，请先配置")
        client = self._ensure_client()
        try:
            response = await client.post(self.url, json=dict(payload), headers=self._headers())
        except httpx.HTTPError as exc:
            raise ScopeSentryTransportError(f"ScopeSentry 请求失败: {_clip(exc)}") from exc
        if response.status_code >= 400:
            raise ScopeSentryTransportError(
                f"ScopeSentry HTTP {response.status_code}: {_clip(response.text)}")
        return response

    def _decode(self, response: httpx.Response, request_id: int) -> Any:
        text = response.text or ""
        content_type = (response.headers.get("content-type") or "").lower()
        stripped = text.lstrip()
        if "text/event-stream" in content_type or stripped.startswith(("event:", "data:")):
            data = _json_from_sse(text, request_id)
        else:
            try:
                data = json.loads(text)
            except ValueError as exc:
                raise ScopeSentryProtocolError(
                    f"ScopeSentry 返回非 JSON: {_clip(text)}") from exc
        if not isinstance(data, Mapping):
            raise ScopeSentryProtocolError(f"ScopeSentry 返回非对象: {_clip(data)}")
        error = data.get("error")
        if error:
            if isinstance(error, Mapping):
                raise ScopeSentryRpcError(
                    f"ScopeSentry RPC 错误 {error.get('code')}: {_clip(error.get('message'))}",
                    code="scopesentry_rpc_error")
            raise ScopeSentryRpcError(f"ScopeSentry RPC 错误: {_clip(error)}")
        return data.get("result")

    async def request(self, method: str, params: Mapping[str, Any] | None = None) -> Any:
        """发一次 JSON-RPC 请求并返回 ``result``（错误已翻成领域异常）。"""
        self._next_id += 1
        payload: dict[str, Any] = {"jsonrpc": "2.0", "id": self._next_id, "method": method}
        if params is not None:
            payload["params"] = dict(params)
        response = await self._post(payload)
        return self._decode(response, self._next_id)

    # -- MCP 面 ---------------------------------------------------------
    async def list_tools(self) -> list[str]:
        """工具名清单（``tools/list``）。状态卡片就用这一份。"""
        result = await self.request("tools/list", {})
        tools = result.get("tools") if isinstance(result, Mapping) else result
        if not isinstance(tools, Sequence) or isinstance(tools, (str, bytes, bytearray)):
            return []
        names: list[str] = []
        for tool in tools:
            if isinstance(tool, Mapping):
                name = str(tool.get("name") or "").strip()
            else:
                name = str(tool or "").strip()
            if name:
                names.append(name)
        return names

    async def list_tool_specs(self) -> list[dict[str, Any]]:
        """``tools/list`` 的原始条目（排障用）。"""
        result = await self.request("tools/list", {})
        tools = result.get("tools") if isinstance(result, Mapping) else result
        if not isinstance(tools, Sequence) or isinstance(tools, (str, bytes, bytearray)):
            return []
        return [dict(tool) for tool in tools if isinstance(tool, Mapping)]

    async def call_tool(self, name: str, arguments: Mapping[str, Any] | None = None) -> str:
        """``tools/call``：返回拼接后的文本；``isError`` 抛 :class:`ScopeSentryToolError`。"""
        tool = str(name or "").strip()
        if not tool:
            raise ScopeSentryRequestError("工具名不能为空")
        result = await self.request("tools/call",
                                    {"name": tool, "arguments": dict(arguments or {})})
        if not isinstance(result, Mapping):
            raise ScopeSentryProtocolError(f"tools/call {tool} 的 result 不是对象")
        if _as_bool(result.get("isError")):
            detail = _result_text(result)
            raise ScopeSentryToolError(
                f"{tool} 返回错误: {_clip(detail) or '（无错误文本）'}")
        return _result_text(result)

    async def call_tool_json(self, name: str, arguments: Mapping[str, Any] | None = None) -> Any:
        """``tools/call`` + 把文本按 JSON 解析（空文本按 ``{}`` 处理）。"""
        text = await self.call_tool(name, arguments)
        if not str(text or "").strip():
            return {}
        try:
            return json.loads(text)
        except ValueError as exc:
            raise ScopeSentryProtocolError(
                f"{name} 返回的不是 JSON: {_clip(text)}") from exc


# --------------------------------------------------------------------------- 配置存储


def _normalize_config(config: Mapping[str, Any] | None) -> dict[str, Any]:
    """把配置摊平成固定形状：只留 url / api_key / enabled / tools 这些真字段。"""
    data = dict(config or {})
    url = str(data.get("url") or "").strip()
    api_key = str(data.get("api_key") or "").strip()
    tools = [str(name).strip() for name in _as_str_list(data.get("tools"))]
    return {
        "name": str(data.get("name") or DATASOURCE_NAME).strip() or DATASOURCE_NAME,
        "transport": "http",
        "url": url,
        "api_key": api_key,
        "enabled": _as_bool(data.get("enabled")) and bool(url) and bool(api_key),
        "tools": tools,
        "updated_at": float(data.get("updated_at") or time.time()),
    }


class DataSourceStore(abc.ABC):
    """数据源配置存取抽象（内存 / JSON 两种实现，测试可注入替身）。"""

    @abc.abstractmethod
    def load(self) -> dict[str, Any]:
        """读配置；不存在 / 坏文件一律返回空 dict（fail-safe，不让服务起不来）。"""

    @abc.abstractmethod
    def save(self, config: Mapping[str, Any]) -> dict[str, Any]:
        """整份写回（归一化后的形状），返回落盘后的配置。"""

    def update(self, patch: Mapping[str, Any]) -> dict[str, Any]:
        """局部更新：先读再合并再写（``url`` / ``api_key`` 空值由调用方决定留不留）。"""
        merged = self.load()
        merged.update({key: value for key, value in dict(patch or {}).items()
                       if value is not None})
        return self.save(merged)

    def clear(self) -> dict[str, Any]:
        return self.save({})


class MemoryDataSourceStore(DataSourceStore):
    """进程内存储（单测 / 灰度默认）。"""

    def __init__(self, initial: Mapping[str, Any] | None = None) -> None:
        self._lock = threading.RLock()
        self._config: dict[str, Any] = _normalize_config(initial) if initial else {}

    def load(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._config)

    def save(self, config: Mapping[str, Any]) -> dict[str, Any]:
        normalized = _normalize_config(config)
        with self._lock:
            self._config = normalized
            return dict(self._config)


class JsonDataSourceStore(DataSourceStore):
    """JSON 文件存储：临时文件 + ``os.replace`` 原子写。

    写入方每次落一整份配置；半截 JSON 只可能出现在崩溃瞬间，此时读侧按"没配"
    处理，不会把坏数据当成有效配置。
    """

    def __init__(self, path: str | os.PathLike[str] | None = None) -> None:
        self.path = Path(path) if path is not None else default_config_path()

    def load(self) -> dict[str, Any]:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        except OSError as exc:
            logger.warning("ScopeSentry 配置读取失败 path=%s: %s", self.path, exc)
            return {}
        try:
            data = json.loads(raw)
        except ValueError as exc:
            logger.warning("ScopeSentry 配置不是合法 JSON path=%s: %s", self.path, exc)
            return {}
        if not isinstance(data, Mapping):
            logger.warning("ScopeSentry 配置不是对象 path=%s", self.path)
            return {}
        return dict(data)

    def save(self, config: Mapping[str, Any]) -> dict[str, Any]:
        normalized = _normalize_config(config)
        payload = json.dumps(normalized, ensure_ascii=False, indent=2, sort_keys=True)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".scopesentry.", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, self.path)
        finally:
            if os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
        return normalized


def default_config_path() -> Path:
    """默认配置路径：``AIAS_SCOPESENTRY_CONFIG`` 优先，否则 ``data/scopesentry.json``。"""
    override = os.getenv(ENV_CONFIG_PATH, "").strip()
    if override:
        return Path(override).expanduser()
    return Path(DEFAULT_CONFIG_PATH)


def build_default_store(path: str | os.PathLike[str] | None = None) -> DataSourceStore:
    """默认存储：坏 env / 坏路径都不在这里崩，读侧兜底。"""
    try:
        return JsonDataSourceStore(path if path is not None else default_config_path())
    except (OSError, ValueError) as exc:  # pragma: no cover - 极端路径才触发
        logger.warning("ScopeSentry 配置存储不可用，退化为内存: %s", exc)
        return MemoryDataSourceStore()


# --------------------------------------------------------------------------- 资产落库


class AssetServiceSink:
    """默认资产落库：走 ``app.runtime.asset_service`` 的进程级资产图。

    ``upsert_asset`` / ``upsert_company`` 都真写图（相同键合并且返回 asset_id），
    不是"登记一下"。
    """

    def __init__(self, *, graph: Any = None, service: Any = None) -> None:
        self._graph = graph
        self._service = service

    def _module(self) -> Any:
        if self._service is not None:
            return self._service
        from app.runtime import asset_service  # 延迟导入：路由导入不该拖着资产图
        return asset_service

    def graph(self) -> Any:
        if self._graph is not None:
            return self._graph
        return self._module().get_asset_graph()

    def upsert_asset(self, **kwargs: Any) -> Any:
        return self._module().upsert_asset(self.graph(), **kwargs)

    def upsert_company(self, name: str, *, domains: Sequence[str] = (),
                       task_id: int | None = None) -> Any:
        return self.graph().upsert_company(str(name or ""), domains=list(domains or ()),
                                           task_id=task_id)


# --------------------------------------------------------------------------- 同步请求


@dataclass(frozen=True)
class SyncRequest:
    """``ssSyncReq`` 的 Python 形态（字段名与 ARTEX JSON 一致）。"""

    dimension: str = "project"
    targets: Sequence[str] = ()
    asset_types: Sequence[str] = DEFAULT_ASSET_TYPES
    create_company: bool = False
    page_size: int = 0

    @classmethod
    def from_mapping(cls, payload: Mapping[str, Any] | None) -> "SyncRequest":
        data = dict(payload or {})
        dimension = str(data.get("dimension") or "project").strip().lower()
        targets = tuple(_as_str_list(data.get("targets")))
        raw_types = [item.lower() for item in _as_str_list(data.get("asset_types"))]
        asset_types = tuple(raw_types) if raw_types else DEFAULT_ASSET_TYPES
        return cls(
            dimension=dimension,
            targets=targets,
            asset_types=asset_types,
            create_company=_as_bool(data.get("create_company")),
            page_size=_as_int(data.get("page_size")) or 0,
        )


# --------------------------------------------------------------------------- 服务


def _default_client_factory(config: Mapping[str, Any]) -> ScopeSentryClient:
    return ScopeSentryClient(str(config.get("url") or ""), str(config.get("api_key") or ""))


class ScopeSentryService:
    """ScopeSentry 同步服务：状态 / 数据源 / 项目 / 任务 / 同步。

    四个依赖都可注入：

    * ``store`` —— :class:`DataSourceStore`，默认 JSON 文件；
    * ``client_factory`` —— ``(config) -> client``，默认 :class:`ScopeSentryClient`；
    * ``asset_sink`` —— 有 ``upsert_asset(**kwargs)`` 的对象，默认 :class:`AssetServiceSink`；
    * ``company_sink`` —— 有 ``upsert_company(name, domains=...)`` 的对象，默认同上。
    """

    def __init__(
        self,
        *,
        store: DataSourceStore | None = None,
        client_factory: Callable[[Mapping[str, Any]], Any] | None = None,
        asset_sink: Any = None,
        company_sink: Any = None,
        page_size: int = DEFAULT_PAGE_SIZE,
        max_per_type: int | None = None,
    ) -> None:
        self._store = store if store is not None else build_default_store()
        self._client_factory = client_factory or _default_client_factory
        self._asset_sink = asset_sink
        self._company_sink = company_sink
        self._page_size = int(page_size or DEFAULT_PAGE_SIZE)
        self._max_per_type = int(max_per_type) if max_per_type else None

    # -- 配置读写 -------------------------------------------------------
    def store(self) -> DataSourceStore:
        return self._store

    def _load_config(self) -> dict[str, Any]:
        try:
            config = self._store.load()
        except Exception as exc:  # noqa: BLE001 - 存储坏了也必须能出 status
            logger.warning("ScopeSentry 配置读取异常: %s", exc)
            return {}
        if not isinstance(config, Mapping):
            return {}
        return dict(config)

    def _save_config(self, config: Mapping[str, Any]) -> dict[str, Any]:
        # 写盘失败是服务端问题（磁盘/权限），不是调用方传参问题 → 502 那一档。
        try:
            return dict(self._store.save(config) or {})
        except (OSError, ValueError) as exc:
            raise ScopeSentryError(f"ScopeSentry 配置保存失败: {exc}",
                                   code="datasource_store_error") from exc

    # -- 依赖 -----------------------------------------------------------
    def _sink(self) -> Any:
        if self._asset_sink is None:
            self._asset_sink = AssetServiceSink()
        return self._asset_sink

    def _company(self) -> Any:
        if self._company_sink is not None:
            return self._company_sink
        if self._asset_sink is not None:
            return self._asset_sink
        return AssetServiceSink()

    async def _open_client(self, config: Mapping[str, Any]) -> Any:
        client = self._client_factory(config)
        return await _maybe_await(client)

    async def _require_client(self) -> Any:
        config = self._load_config()
        url = str(config.get("url") or "").strip()
        if not url:
            raise ScopeSentryConfigError("数据源 ScopeSentry 未配置 URL，请先 POST /datasource")
        return await self._open_client(config)

    async def _call_json(self, tool: str, arguments: Mapping[str, Any]) -> Any:
        client = await self._require_client()
        try:
            return await _maybe_await(client.call_tool_json(tool, dict(arguments)))
        finally:
            await _close_client(client)

    # -- status ---------------------------------------------------------
    async def status(self) -> dict[str, Any]:
        """数据源状态。``api_key`` 只回"配没配"，**明文永不出现**。"""
        config = self._load_config()
        url = str(config.get("url") or "").strip()
        api_key = str(config.get("api_key") or "").strip()
        configured = bool(url) and bool(api_key)
        enabled = configured and _as_bool(config.get("enabled"))
        tools = [name for name in (config.get("tools") or []) if str(name).strip()]
        reachable = False
        warning = ""

        if configured and enabled:
            try:
                client = await self._open_client(config)
                try:
                    probed = await _maybe_await(client.list_tools())
                    if probed:
                        tools = list(probed)
                    reachable = True
                finally:
                    await _close_client(client)
            except Exception as exc:  # noqa: BLE001 - 探活失败只是 reachable=false
                warning = f"探活失败: {exc}"
                logger.info("ScopeSentry 探活失败 url=%s: %s", url, exc)

        payload: dict[str, Any] = {
            "exists": bool(config),
            "configured": configured,
            "enabled": enabled,
            "reachable": reachable,
            "tools": tools,
            "url": url,
            "api_key_set": bool(api_key),
        }
        if warning:
            payload["warning"] = warning
        if reachable and tools:
            self._remember_tools(config, tools)
        return payload

    def _remember_tools(self, config: Mapping[str, Any], tools: Sequence[str]) -> None:
        """探活成功后把工具清单缓存回配置（失败不影响 status 返回值）。"""
        merged = dict(config)
        merged["tools"] = list(tools)
        try:
            self._store.save(merged)
        except Exception as exc:  # noqa: BLE001
            logger.debug("ScopeSentry 工具缓存写入失败: %s", exc)

    # -- datasource -----------------------------------------------------
    async def configure(self, url: str = "", api_key: str = "") -> dict[str, Any]:
        """保存 url / api key（空值保留旧值），保存后立即重新探活。

        返回的形状与 :meth:`status` 相同——前端的"数据源卡片"直接复用一份。
        """
        current = self._load_config()
        new_url = str(url or "").strip()
        new_key = str(api_key or "").strip()
        if new_url:
            current["url"] = new_url
        if new_key:
            current["api_key"] = new_key
        current["name"] = str(current.get("name") or DATASOURCE_NAME)
        current["transport"] = "http"
        effective_url = str(current.get("url") or "").strip()
        effective_key = str(current.get("api_key") or "").strip()
        current["enabled"] = bool(effective_url) and bool(effective_key)
        if not current["enabled"]:
            current["tools"] = []
        saved = self._save_config(current)
        logger.info("ScopeSentry 数据源已保存 url=%s enabled=%s",
                    saved.get("url"), saved.get("enabled"))
        return await self.status()

    # -- projects / tasks ----------------------------------------------
    async def projects(self, page: int = 1, size: int = 50,
                       search: str = "") -> dict[str, Any]:
        """项目列表：``list_projects_data`` → ``{"projects": [...], "tag": {...}}``。"""
        arguments: dict[str, Any] = {
            "pageIndex": self._page_index(page),
            "pageSize": self._page_size_value(size, 50),
        }
        keyword = str(search or "").strip()
        if keyword:
            arguments["search"] = keyword
        payload = await self._call_json("list_projects_data", arguments)
        return self._parse_projects(payload)

    async def tasks(self, page: int = 1, size: int = 50,
                    search: str = "") -> dict[str, Any]:
        """任务列表：``list_tasks`` → ``{"tasks": [...]}``。"""
        arguments: dict[str, Any] = {
            "pageIndex": self._page_index(page),
            "pageSize": self._page_size_value(size, 50),
        }
        keyword = str(search or "").strip()
        if keyword:
            arguments["search"] = keyword
        payload = await self._call_json("list_tasks", arguments)
        return self._parse_tasks(payload)

    @staticmethod
    def _parse_projects(payload: Any) -> dict[str, Any]:
        if isinstance(payload, list):
            return {"projects": payload, "tag": {}}
        if not isinstance(payload, Mapping):
            return {"projects": [], "tag": {}}
        tag = payload.get("tag")
        tag = dict(tag) if isinstance(tag, Mapping) else {}
        result = payload.get("result")
        projects: list[Any] = []
        if isinstance(result, Mapping):
            all_rows = result.get("All")
            if isinstance(all_rows, list):
                projects = all_rows
            else:
                for value in result.values():
                    if isinstance(value, list):
                        projects = value
                        break
        elif isinstance(result, list):
            projects = result
        elif isinstance(payload.get("projects"), list):
            projects = payload["projects"]
        return {"projects": list(projects), "tag": tag}

    @staticmethod
    def _parse_tasks(payload: Any) -> dict[str, Any]:
        if isinstance(payload, list):
            return {"tasks": payload}
        if not isinstance(payload, Mapping):
            return {"tasks": []}
        for key in ("list", "tasks", "result"):
            rows = payload.get(key)
            if isinstance(rows, list):
                return {"tasks": list(rows)}
        return {"tasks": []}

    @staticmethod
    def _page_index(page: Any) -> int:
        value = _as_int(page) or 1
        return value if value >= 1 else 1

    @staticmethod
    def _page_size_value(size: Any, default: int) -> int:
        value = _as_int(size) or 0
        if value <= 0 or value > MAX_PAGE_SIZE:
            return default
        return value

    # -- sync -----------------------------------------------------------
    def _cap(self) -> int:
        """单类型上限：实例覆盖优先，其次模块级 ``MAX_PER_TYPE``（运行时读）。"""
        if self._max_per_type:
            return int(self._max_per_type)
        return int(MAX_PER_TYPE)

    def _resolve_page_size(self, page_size: Any) -> int:
        value = _as_int(page_size) or 0
        if value <= 0 or value > MAX_PAGE_SIZE:
            return self._page_size
        return value

    async def sync(self, request: SyncRequest | Mapping[str, Any]) -> dict[str, Any]:
        """按项目/任务维度把资产真入库。

        返回 ``{"synced": {subdomain,app,service,ip}, "companies": [...],
        "warnings": [...], "errors": [...]}``：单条资产失败只进 ``errors``，不中断
        整次同步；公司建失败进 ``warnings``，资产照进。
        """
        req = request if isinstance(request, SyncRequest) else SyncRequest.from_mapping(request)
        if req.dimension not in _DIMENSIONS:
            raise ScopeSentryRequestError("dimension 必须是 project 或 task")
        targets = [str(target).strip() for target in req.targets if str(target).strip()]
        if not targets:
            raise ScopeSentryRequestError("targets 不能为空")
        asset_types = [str(item).strip().lower() for item in req.asset_types
                       if str(item).strip()] or list(DEFAULT_ASSET_TYPES)
        page_size = self._resolve_page_size(req.page_size)
        cap = self._cap()

        synced: dict[str, int] = {key: 0 for key in SYNCED_KEYS}
        companies: list[str] = []
        warnings: list[str] = []
        errors: list[str] = []
        seen: set[tuple[str, str]] = set()

        client = await self._require_client()
        try:
            for target in targets:
                filter_args: dict[str, Any] = {req.dimension: [target]}

                if req.dimension == "project" and req.create_company:
                    try:
                        name, roots = await self._project_meta(client, target)
                    except Exception as exc:  # noqa: BLE001 - 详情失败只告警
                        warnings.append(f"项目 {target} 详情获取失败: {exc}")
                    else:
                        if name:
                            await self._create_company(name, roots, companies, warnings)

                for asset_type in asset_types:
                    ss_type = MCP_ASSET_TYPES.get(asset_type)
                    if not ss_type:
                        warnings.append(f"未知资产类型，已跳过: {asset_type}")
                        continue
                    try:
                        items, truncated = await self._page_all(
                            client, ss_type, filter_args, page_size, cap)
                    except ScopeSentryError as exc:
                        errors.append(f"{asset_type}({target}) 拉取失败: {exc}")
                        continue
                    except Exception as exc:  # noqa: BLE001 - 单类型失败不拖垮整次同步
                        errors.append(f"{asset_type}({target}) 拉取失败: {exc!r}")
                        continue
                    if truncated:
                        warnings.append(
                            f"{asset_type}({target}) 达到 {cap} 条上限，已截断")
                    for raw in items:
                        try:
                            await self._ingest(asset_type, raw, synced, seen, target)
                        except ScopeSentryError as exc:
                            errors.append(str(exc))
                        except Exception as exc:  # noqa: BLE001
                            errors.append(f"{asset_type} 入库失败: {exc!r}")
        finally:
            await _close_client(client)

        return {
            "synced": synced,
            "companies": companies,
            "warnings": warnings,
            "errors": errors,
        }

    async def _page_all(self, client: Any, ss_type: str, filter_args: Mapping[str, Any],
                        page_size: int, cap: int) -> tuple[list[Any], bool]:
        """按页拉 ``list_assets`` 直到短页/空页或触顶；返回 ``(items, truncated)``。"""
        items: list[Any] = []
        page = 1
        # 防御：服务端忽略 pageIndex 时不至于无限翻页。
        max_pages = max(1, cap // max(1, page_size) + 2)
        while page <= max_pages:
            arguments: dict[str, Any] = {
                "asset_type": ss_type,
                "pageIndex": page,
                "pageSize": page_size,
            }
            if filter_args:
                arguments["filter"] = dict(filter_args)
            payload = await _maybe_await(client.call_tool_json("list_assets", arguments))
            if isinstance(payload, Mapping):
                raw_rows = payload.get("list")
                if not isinstance(raw_rows, list):
                    raw_rows = payload.get("assets") or payload.get("items") or []
                rows = list(raw_rows) if isinstance(raw_rows, list) else []
            elif isinstance(payload, list):
                rows = list(payload)
            else:
                rows = []
            if not rows:
                break
            items.extend(rows)
            if len(items) >= cap:
                items = items[:cap]
                return items, True
            if len(rows) < page_size:
                break
            page += 1
        return items, False

    async def _project_meta(self, client: Any, target: str) -> tuple[str, list[str]]:
        """``get_project`` → ``(name, roots)``；``target`` 按行拆成根域名清单。"""
        # 不同部署的 get_project 参数名不同（``id`` / ``project``），两个都带上：
        # ScopeSentry 侧按结构体解码，多一个字段不影响。
        payload = await _maybe_await(
            client.call_tool_json("get_project", {"id": target, "project": target}))
        if not isinstance(payload, Mapping):
            raise ScopeSentryProtocolError(f"get_project 返回非对象: {_clip(payload)}")
        name = str(payload.get("name") or "").strip()
        raw_target = payload.get("target")
        if isinstance(raw_target, (list, tuple)):
            lines = [str(item) for item in raw_target]
        else:
            lines = str(raw_target or "").splitlines()
        roots: list[str] = []
        for line in lines:
            value = line.strip()
            if value and value not in roots:
                roots.append(value)
        return name, roots

    async def _create_company(self, name: str, roots: Sequence[str],
                              companies: list[str], warnings: list[str]) -> None:
        """项目维度建公司：失败只写 warning，资产入库继续。"""
        sink = self._company()
        try:
            upsert = getattr(sink, "upsert_company", None)
            if callable(upsert):
                await _maybe_await(upsert(str(name), domains=list(roots or ())))
            elif callable(sink):
                await _maybe_await(sink(str(name), roots=list(roots or ())))
            else:
                raise ScopeSentryConfigError("company sink 既没有 upsert_company 也不可调用")
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"公司 {name} 创建失败: {exc}")
            return
        companies.append(str(name))

    async def _ingest(self, asset_type: str, raw: Any, synced: dict[str, int],
                      seen: set[tuple[str, str]], target: str) -> None:
        """把一条 ScopeSentry 资产映射成资产图条目并 upsert（含同次同步去重）。"""
        if not isinstance(raw, Mapping):
            raise ScopeSentryProtocolError(f"{asset_type} 条目不是对象: {_clip(raw)}")
        src = {"tool": "scopesentry", "stage": "sync", "target": target}

        if asset_type == "subdomain":
            host = str(raw.get("host") or "").strip()
            if not host:
                return
            key = ("subdomain", host.lower())
            if key in seen:
                return
            record_type = str(raw.get("type") or "").strip()
            values = _as_str_list(raw.get("value"))
            try:
                await self._upsert(asset_type="subdomain", domain=host,
                                   record_type=record_type, record_value=values,
                                   src={**src, "kind": "subdomain"})
            except ScopeSentryError:
                raise
            except Exception as exc:  # noqa: BLE001
                raise ScopeSentryError(f"subdomain {host}: {exc}") from exc
            seen.add(key)
            synced["subdomain"] += 1
            for ip in _as_str_list(raw.get("ip")):
                ip_key = ("ip", ip.lower())
                if ip_key in seen:
                    continue
                try:
                    await self._upsert(asset_type="ip", ip=ip, bound_domains=[host],
                                       src={**src, "kind": "ip"})
                except Exception:  # noqa: BLE001 - 与 Go 一致：IP 补录失败不算错
                    logger.debug("ScopeSentry IP 补录失败 ip=%s host=%s", ip, host)
                    continue
                seen.add(ip_key)
                synced["ip"] += 1
            return

        if asset_type == "app":
            name = str(raw.get("name") or "").strip()
            if not name:
                return
            key = ("app", name.lower())
            if key in seen:
                return
            try:
                await self._upsert(
                    asset_type="app", app_name=name,
                    src={**src, "kind": "app",
                         "category": str(raw.get("category") or "").strip(),
                         "description": str(raw.get("description") or "").strip(),
                         "icp": str(raw.get("icp") or "").strip()})
            except ScopeSentryError:
                raise
            except Exception as exc:  # noqa: BLE001
                raise ScopeSentryError(f"app {name}: {exc}") from exc
            seen.add(key)
            synced["app"] += 1
            return

        if asset_type == "service":
            url = str(raw.get("url") or "").strip()
            ip = str(raw.get("ip") or "").strip()
            port = _as_int(raw.get("port"))
            service_name = str(raw.get("service") or "").strip()
            domain = str(raw.get("domain") or "").strip()
            if url:
                key = ("http_service", url)
                if key in seen:
                    return
                try:
                    await self._upsert(
                        asset_type="http_service", url=url, ip=ip,
                        technologies=_as_str_list(raw.get("products")),
                        page_title=str(raw.get("title") or "").strip(),
                        status_code=_as_int(raw.get("status")),
                        src={**src, "kind": "http_service",
                             "service": service_name,
                             "favicon_mmh3": str(raw.get("icon") or "").strip()})
                except ScopeSentryError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    raise ScopeSentryError(f"service {url}: {exc}") from exc
            else:
                if not any((domain, ip, service_name)) and port is None:
                    return
                key = ("other_service", f"{domain.lower()}|{ip.lower()}|{port or ''}|"
                                       f"{service_name.lower()}")
                if key in seen:
                    return
                try:
                    await self._upsert(asset_type="other_service", domain=domain, ip=ip,
                                       port=port, service_name=service_name,
                                       src={**src, "kind": "other_service"})
                except ScopeSentryError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    label = f"{ip or domain}:{port or ''}"
                    raise ScopeSentryError(f"service {label}: {exc}") from exc
            seen.add(key)
            synced["service"] += 1
            return

        raise ScopeSentryRequestError(f"未知资产类型: {asset_type}")

    async def _upsert(self, **kwargs: Any) -> Any:
        sink = self._sink()
        upsert = getattr(sink, "upsert_asset", None)
        if not callable(upsert):
            raise ScopeSentryConfigError("asset sink 缺少 upsert_asset")
        return await _maybe_await(upsert(**kwargs))
