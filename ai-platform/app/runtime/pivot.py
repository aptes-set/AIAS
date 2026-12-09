"""P7-2 / P7-3：内网 pivot 通道 + 内网资产图。

为什么要这一层：单站点扫描器不值钱，"从这个会话还能往里走多远"才是企业买的东西。
P7 把"已拿下的会话"变成一条**可观测、可断开、有 TTL** 的通道，并且**越界强制拒绝**。

设计口径（docs/contracts/v8/P7-CONTRACT.md §2）：

- I5：目标必须同时过 **task scope** 与 **egress** 两道检查。顺序是 egress 先、scope 后，
  这样两条拒绝理由都能被分别观测（元数据地址由 egress 拦，scope 之外的私网地址由 scope 拦），
  任一不过都返回 ``{"ok": false, "error": "out_of_scope", "reason": ...}`` 且**不发请求**。
- I6：通道绑定 task_id；用别的 task 的 channel → ``out_of_scope``。
- I3：会话必须属于当前 task（后端内部端点对跨 task 直接 404，这里再挡一层）。
- I8：所有失败都是结构化字典，不外抛异常。
- I9：只依赖 httpx + app.security.egress，不 import 旧 agents 包（旧控制面已退役）。
"""
from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlencode, urlparse, urlunparse

import httpx

from app.security.egress import EgressBlocked, check_url

logger = logging.getLogger(__name__)

BACKEND_URL = os.getenv("BACKEND_URL", "http://backend:8080").rstrip("/")
INTERNAL_API_TOKEN = os.getenv("INTERNAL_API_TOKEN", "")
HTTP_TIMEOUT = float(os.getenv("PIVOT_HTTP_TIMEOUT", "20"))

DEFAULT_TTL = 900
MIN_TTL = 30
MAX_TTL = 7200
MAX_PREVIEW = 500
# 通道能力：入口是"登录后可见的代理参数"，只支持读方法
CHANNEL_METHODS = ("GET", "HEAD")


# ---------------------------------------------------------------- 通道模型

@dataclass
class PivotChannel:
    channel_id: str
    task_id: str
    session_id: str
    entry_url: str
    param: str
    target: str
    label: str
    headers: dict[str, str] = field(default_factory=dict)
    cookies: dict[str, str] = field(default_factory=dict)
    role_tag: str = "anonymous"
    created_at: float = field(default_factory=time.time)
    expires_at: float = 0.0
    closed_at: float | None = None
    requests: int = 0
    last_host: str = ""

    def expired(self, now: float | None = None) -> bool:
        return (now or time.time()) >= self.expires_at

    def open(self) -> bool:
        return self.closed_at is None and not self.expired()

    def view(self) -> dict[str, Any]:
        return {
            "channel_id": self.channel_id,
            "task_id": self.task_id,
            "session_id": self.session_id,
            "label": self.label,
            "role_tag": self.role_tag,
            "entry_url": self.entry_url,
            "target": self.target,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "ttl_seconds": max(0, int(self.expires_at - time.time())),
            "requests": self.requests,
            "closed": self.closed_at is not None,
            "methods": list(CHANNEL_METHODS),
        }


_CHANNELS: dict[str, PivotChannel] = {}
_LOCK = threading.Lock()


def list_channels(task_id: str = "") -> list[dict[str, Any]]:
    """可观测性：通道列表（只返回本任务；不返回 cookie/header 值）。"""
    with _LOCK:
        return [ch.view() for ch in _CHANNELS.values() if not task_id or ch.task_id == task_id]


def reset_channels() -> None:
    """测试/任务结束用：清空通道表。"""
    with _LOCK:
        _CHANNELS.clear()


# ---------------------------------------------------------------- 后端调用

def _headers(user_id: int = 0) -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if INTERNAL_API_TOKEN:
        headers["X-Internal-Token"] = INTERNAL_API_TOKEN
    if user_id:
        headers["X-User-Id"] = str(user_id)
    return headers


async def fetch_task_scope(task_id: str, user_id: int = 0) -> dict[str, Any]:
    """取 task_scope（allow_hosts / deny_hosts / allow_ports）。取不到就抛，调用方 fail-closed。"""
    url = f"{BACKEND_URL}/api/internal/v1/tasks/{task_id}/scope"
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT, trust_env=False) as client:
        resp = await client.get(url, headers=_headers(user_id))
    if resp.status_code != 200:
        raise ScopeUnavailable(f"scope endpoint HTTP {resp.status_code}")
    payload = resp.json() or {}
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        raise ScopeUnavailable("scope endpoint returned no data")
    return data


async def fetch_auth_session(task_id: str, session_id: str, user_id: int = 0) -> dict[str, Any]:
    """取本任务的会话明文（后端解密后返回）。跨 task / 过期 → 后端 404 → 这里抛。"""
    url = f"{BACKEND_URL}/api/internal/v1/tasks/{task_id}/sessions/{session_id}"
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT, trust_env=False) as client:
        resp = await client.get(url, headers=_headers(user_id))
    if resp.status_code == 404:
        raise SessionUnavailable("session not found for this task (cross-task or expired)")
    if resp.status_code != 200:
        raise SessionUnavailable(f"session endpoint HTTP {resp.status_code}")
    payload = resp.json() or {}
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        raise SessionUnavailable("session endpoint returned no data")
    return data


async def write_asset_node(task_id: str, node: dict[str, Any], user_id: int = 0) -> dict[str, Any]:
    """把内网主机/服务写进 task_tree 的 asset_graph 段（P7-3）。"""
    url = f"{BACKEND_URL}/api/internal/v1/tasks/{task_id}/asset-graph"
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT, trust_env=False) as client:
        resp = await client.post(url, headers=_headers(user_id), json=node)
    if resp.status_code != 200:
        raise AssetGraphError(f"asset-graph write HTTP {resp.status_code}")
    return (resp.json() or {}).get("data") or {}


async def read_asset_graph(task_id: str, user_id: int = 0) -> dict[str, Any]:
    url = f"{BACKEND_URL}/api/internal/v1/tasks/{task_id}/asset-graph"
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT, trust_env=False) as client:
        resp = await client.get(url, headers=_headers(user_id))
    if resp.status_code != 200:
        raise AssetGraphError(f"asset-graph read HTTP {resp.status_code}")
    return (resp.json() or {}).get("data") or {}


class ScopeUnavailable(RuntimeError):
    """拿不到 task_scope：按拒绝处理（fail-closed）。"""


class SessionUnavailable(RuntimeError):
    """会话不可用（不存在 / 跨 task / 过期）。"""


class AssetGraphError(RuntimeError):
    """资产图读写失败。"""


# ---------------------------------------------------------------- 目标判定

def split_url(url: str) -> tuple[str, str, int, str]:
    """返回 (scheme, host, port, path)，缺 scheme 时按 http 处理。"""
    raw = (url or "").strip()
    if not raw:
        return "", "", 0, ""
    if "://" not in raw:
        raw = "http://" + raw
    parsed = urlparse(raw)
    scheme = (parsed.scheme or "http").lower()
    host = (parsed.hostname or "").lower().rstrip(".")
    try:
        port = parsed.port or (443 if scheme == "https" else 80)
    except ValueError:
        port = 0
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"
    return scheme, host, port, path


def _as_list(value: Any) -> list[str]:
    if isinstance(value, str):
        parts = value.replace(",", " ").split()
    elif isinstance(value, (list, tuple, set)):
        parts = [str(item) for item in value]
    elif value is None:
        parts = []
    else:
        parts = [str(value)]
    return [part.strip().lower() for part in parts if str(part).strip()]


def _host_matches(pattern: str, host: str) -> bool:
    pat = pattern.strip().lower()
    if not pat:
        return False
    if pat.startswith("*."):
        suffix = pat[1:]  # ".example.com"
        return host.endswith(suffix) or host == pat[2:]
    if pat.startswith("."):
        return host.endswith(pat)
    return pat == host


def scope_decision(scope: dict[str, Any] | None, host: str, port: int) -> tuple[bool, str]:
    """纯函数：task scope 是否允许这个 host/port。返回 (允许, 理由)。"""
    data = scope or {}
    allow = _as_list(data.get("allow_hosts"))
    deny = _as_list(data.get("deny_hosts"))
    allow_ports = _as_list(data.get("allow_ports"))

    if not host:
        return False, "empty host"
    for bad in deny:
        if _host_matches(bad, host):
            return False, f"host {host} is in deny_hosts"
    if not allow:
        # 缺 key ≠ 无限制：没有 allow_hosts 就是没有授权任何内网目标
        return False, "task scope has no allow_hosts (deny by default)"
    if not any(_host_matches(item, host) for item in allow):
        return False, f"host {host} is not in task scope allow_hosts"
    if allow_ports:
        ports = set()
        for item in allow_ports:
            try:
                ports.add(int(item))
            except (TypeError, ValueError):
                continue
        if ports and port not in ports:
            return False, f"port {port} is not in task scope allow_ports"
    return True, ""


def check_target(url: str, scope: dict[str, Any] | None) -> tuple[bool, str, str]:
    """三重检查：ROE（授权）→ egress（元数据永远拦）→ task scope。返回 (允许, 理由, 层)。

    C6（P13-CONTRACT I2）：ROE 必须**先**判。scope 只回答"任务允许打哪里"，
    engagement/ROE 回答"这次授权还在不在、目标在不在授权范围内"。两者都过才放行；
    ROE 不满足时连 DNS 都不做（和 scope 拒绝一样，一个字节都不发出去）。
    """
    scheme, host, port, _ = split_url(url)
    if scheme and scheme not in ("http", "https"):
        return False, f"scheme not allowed: {scheme}", "egress"
    if not host:
        return False, "empty target", "parse"
    roe_allowed, roe_reason = roe_decision(scope, host)
    if not roe_allowed:
        # 缺 roe 字段 = 后端还是旧版（没有 ROE 闸门）→ fail-closed，不当"没限制"
        return False, roe_reason, "roe"
    try:
        check_url(url if "://" in url else f"http://{url}")
    except EgressBlocked as exc:
        return False, f"egress blocked: {exc}", "egress"
    allowed, reason = scope_decision(scope, host, port)
    if not allowed:
        return False, reason, "scope"
    return True, "", ""


def roe_decision(scope: dict[str, Any] | None, host: str = "") -> tuple[bool, str]:
    """ROE 判定（纯函数）：后端 `/scope` 返回的 `roe` 块 → (允许, 理由)。

    语义（fail-closed，任一不满足即拒）：
      * 没有 `roe` 块（旧后端 / 被裁剪的响应）→ 拒绝（不能把"不知道"当"没限制"）
      * `roe.active` 不是 True → 拒绝，理由取 `roe.reason` / `roe.code`
      * 给了 host 且 `roe.target_checked` 为 False 而 `roe.target` 存在 → 用后端下发的
        目标判定结果（后端已按 engagement.targets 判过）；未下发时只信任 active。
    """
    if not isinstance(scope, dict):
        return False, "task scope unavailable (fail-closed)"
    roe = scope.get("roe")
    if not isinstance(roe, dict):
        return False, "ROE missing in scope response (fail-closed: 无授权不得动作)"
    if roe.get("active") is not True:
        code = str(roe.get("code") or "roe_inactive")
        reason = str(roe.get("reason") or "engagement is not active")
        return False, f"ROE denied [{code}]: {reason}"
    target = roe.get("target")
    if host and target and str(roe.get("active")) == "True" and roe.get("target_checked") is False:
        return False, f"ROE denied: target {host} not verified against engagement"
    return True, ""


# ---------------------------------------------------------------- 通道操作

def _ttl(value: Any) -> int:
    try:
        ttl = int(value)
    except (TypeError, ValueError):
        ttl = DEFAULT_TTL
    if ttl <= 0:
        ttl = DEFAULT_TTL
    return max(MIN_TTL, min(MAX_TTL, ttl))


def _join_target(target: str, path: str) -> str:
    base = (target or "").rstrip("/")
    extra = (path or "").strip()
    if not extra:
        return base
    if "://" in extra:
        return extra
    if not extra.startswith("/"):
        extra = "/" + extra
    return base + extra


async def open_channel(
    *,
    task_id: str,
    session_id: str,
    entry_url: str,
    target: str,
    param: str = "url",
    ttl_seconds: Any = DEFAULT_TTL,
    label: str = "",
    user_id: int = 0,
) -> dict[str, Any]:
    """基于 auth_session 打开一条到内网目标的通道。"""
    if not task_id:
        return {"ok": False, "error": "task_id_required",
                "reason": "pivot must run inside a task"}
    if not session_id:
        return {"ok": False, "error": "session_id_required",
                "reason": "pivot_open needs an auth_session of the current task"}
    if not entry_url or not target:
        return {"ok": False, "error": "entry_and_target_required",
                "reason": "entry_url (pivot entry) and target (inner base) are both required"}

    try:
        session = await fetch_auth_session(task_id, session_id, user_id)
    except SessionUnavailable as exc:
        return {"ok": False, "error": "session_not_available", "reason": str(exc),
                "task_id": task_id, "session_id": session_id}
    except Exception as exc:  # noqa: BLE001 后端不可达也算拿不到会话
        return {"ok": False, "error": "session_not_available",
                "reason": f"{type(exc).__name__}: {exc}", "task_id": task_id}

    try:
        scope = await fetch_task_scope(task_id, user_id)
    except Exception as exc:  # noqa: BLE001 fail-closed
        return {"ok": False, "error": "out_of_scope", "layer": "scope",
                "reason": f"task scope unavailable (fail-closed): {type(exc).__name__}: {exc}"}

    for url in (entry_url, target):
        allowed, reason, layer = check_target(url, scope)
        if not allowed:
            return {"ok": False, "error": "out_of_scope", "layer": layer, "reason": reason,
                    "url": url, "task_id": task_id}

    cookies = session.get("cookies") or {}
    headers = session.get("headers") or {}
    ttl = _ttl(ttl_seconds)
    channel = PivotChannel(
        channel_id="ch-" + uuid.uuid4().hex[:16],
        task_id=task_id,
        session_id=session_id,
        entry_url=entry_url,
        param=param or "url",
        target=target,
        label=label or str(session.get("label") or ""),
        role_tag=str(session.get("role_tag") or "anonymous"),
        headers={str(k): str(v) for k, v in headers.items()},
        cookies={str(k): str(v) for k, v in cookies.items()},
        expires_at=time.time() + ttl,
    )
    with _LOCK:
        _CHANNELS[channel.channel_id] = channel
    logger.info("pivot 通道打开 channel=%s task=%s entry=%s target=%s ttl=%ss",
                channel.channel_id, task_id, entry_url, target, ttl)
    view = channel.view()
    view.update({"ok": True, "cookies_count": len(channel.cookies),
                 "headers_count": len(channel.headers)})
    return view


def _build_entry_url(channel: PivotChannel, inner_url: str) -> str:
    parsed = urlparse(channel.entry_url)
    query = dict()
    if parsed.query:
        for pair in parsed.query.split("&"):
            if "=" in pair:
                key, _, value = pair.partition("=")
                query[key] = value
    query[channel.param] = inner_url
    return urlunparse((parsed.scheme, parsed.netloc, parsed.path or "/",
                       parsed.params, urlencode(query), parsed.fragment))


async def exec_channel(
    *,
    task_id: str,
    channel_id: str,
    method: str = "GET",
    path: str = "",
    url: str = "",
    user_id: int = 0,
) -> dict[str, Any]:
    """通过通道发一次请求（真正落地的是入口的代理参数）。"""
    with _LOCK:
        channel = _CHANNELS.get(channel_id)
    if channel is None:
        return {"ok": False, "error": "channel_not_found", "channel_id": channel_id}
    if channel.task_id != task_id:
        # 跨 task 用别人的通道：拒绝，且不泄漏通道内容
        return {"ok": False, "error": "out_of_scope", "layer": "channel_owner",
                "reason": "channel belongs to another task", "channel_id": channel_id}
    if channel.closed_at is not None:
        return {"ok": False, "error": "channel_closed", "channel_id": channel_id}
    if channel.expired():
        return {"ok": False, "error": "channel_expired", "channel_id": channel_id,
                "reason": "channel TTL elapsed; reopen a channel"}

    verb = (method or "GET").upper()
    if verb not in CHANNEL_METHODS:
        return {"ok": False, "error": "method_not_supported_by_channel", "channel_id": channel_id,
                "reason": f"entry only proxies {list(CHANNEL_METHODS)}", "method": verb}

    inner_url = (url or "").strip() or _join_target(channel.target, path)
    if not inner_url:
        return {"ok": False, "error": "target_required", "channel_id": channel_id}

    try:
        scope = await fetch_task_scope(task_id, user_id)
    except Exception as exc:  # noqa: BLE001 fail-closed
        return {"ok": False, "error": "out_of_scope", "layer": "scope",
                "reason": f"task scope unavailable (fail-closed): {type(exc).__name__}: {exc}"}
    allowed, reason, layer = check_target(inner_url, scope)
    if not allowed:
        logger.info("pivot 越界拒绝 channel=%s url=%s layer=%s", channel_id, inner_url, layer)
        return {"ok": False, "error": "out_of_scope", "layer": layer, "reason": reason,
                "url": inner_url, "channel_id": channel_id}

    request_url = _build_entry_url(channel, inner_url)
    started = time.time()
    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT, trust_env=False,
                                     follow_redirects=False) as client:
            resp = await client.request(verb, request_url,
                                        headers=channel.headers, cookies=channel.cookies)
    except Exception as exc:  # noqa: BLE001 网络失败也是结构化结果
        return {"ok": False, "error": "channel_request_failed", "channel_id": channel_id,
                "url": inner_url, "reason": f"{type(exc).__name__}: {exc}"}
    elapsed_ms = int((time.time() - started) * 1000)

    raw_text = resp.text or ""
    upstream_status: int | None = resp.status_code
    body = raw_text
    payload: Any = None
    try:
        payload = resp.json()
    except Exception:  # noqa: BLE001 入口不一定回 JSON
        payload = None
    if isinstance(payload, dict) and payload.get("ok") is False and "body" not in payload:
        # 入口自己拒绝了（未登录 / 主机不在代理白名单 / 上游不可达）：
        # 这不是"打到了"，如实把入口的错误码回给模型，别包装成成功。
        channel.requests += 1
        return {"ok": False, "error": str(payload.get("error") or "entry_rejected"),
                "channel_id": channel_id, "url": inner_url,
                "reason": str(payload.get("reason") or ""),
                "status": resp.status_code, "elapsed_ms": elapsed_ms}
    if isinstance(payload, dict) and "body" in payload:
        # 入口信封：{ok, target, status, length, body}
        body = str(payload.get("body") or "")
        status = payload.get("status")
        upstream_status = int(status) if isinstance(status, (int, str)) and str(status).isdigit() else None

    channel.requests += 1
    _, host, port, _ = split_url(inner_url)
    channel.last_host = host
    result: dict[str, Any] = {
        "ok": True,
        "channel_id": channel_id,
        "url": inner_url,
        "status": resp.status_code,
        "upstream_status": upstream_status,
        "length": len(body),
        "body_preview": body[:MAX_PREVIEW],
        "elapsed_ms": elapsed_ms,
        "task_id": task_id,
    }

    # P7-3：成功打通一次就写内网资产图（幂等 upsert）
    try:
        graph = await write_asset_node(task_id, {
            "host": host,
            "port": port,
            "protocol": split_url(inner_url)[0] or "http",
            "status": upstream_status,
            "url": inner_url,
            "channelId": channel_id,
            "sessionId": channel.session_id,
        }, user_id=user_id)
        result["asset_graph"] = {
            "written": True,
            "host": host,
            "port": port,
            "hosts": len(graph.get("hosts") or []),
        }
    except Exception as exc:  # noqa: BLE001 资产图写失败不改变"打到了"这个事实
        logger.warning("pivot 资产图写入失败 task=%s host=%s: %s", task_id, host, exc)
        result["asset_graph"] = {"written": False, "host": host, "port": port,
                                 "reason": f"{type(exc).__name__}: {exc}"}
    return result


def close_channel(*, task_id: str, channel_id: str) -> dict[str, Any]:
    """关闭通道并记录（closed_at），之后再用一律 channel_closed。"""
    with _LOCK:
        channel = _CHANNELS.get(channel_id)
        if channel is not None and channel.task_id != task_id:
            return {"ok": False, "error": "out_of_scope", "layer": "channel_owner",
                    "reason": "channel belongs to another task", "channel_id": channel_id}
        if channel is None:
            return {"ok": False, "error": "channel_not_found", "channel_id": channel_id}
        if channel.closed_at is None:
            channel.closed_at = time.time()
    logger.info("pivot 通道关闭 channel=%s task=%s requests=%s",
                channel_id, task_id, channel.requests)
    return {
        "ok": True,
        "channel_id": channel_id,
        "closed": True,
        "closed_at": channel.closed_at,
        "requests": channel.requests,
        "last_host": channel.last_host,
    }
