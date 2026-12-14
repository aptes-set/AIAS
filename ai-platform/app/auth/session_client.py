"""auth_session 内部端点的 HTTP 客户端（ai-platform → backend）。

**为什么要单独一层**：``app/agent/executor.py`` 里已经有三处手写
``httpx.AsyncClient(...) + f"{BACKEND_URL}/api/internal/v1/tasks/{tid}/sessions"``
的调用，每次都自己拼 URL、自己挑 header、自己判 ``status_code``。同一个协议
散在三个地方，改一处（比如新增 revoke-by-label）就得翻全仓。这里把它收口成
六个函数，行为约定只有一条：

    **失败不外抛，返回 ``{"ok": False, "error": ...}``。**

理由：会话落库/吊销是"尽力而为"的旁路——backend 挂了不该让 ai-platform 的
agent 循环崩掉，更不能让它误以为"会话已经撤了"。调用方拿 ``ok`` 分支：
``True`` 用 ``data``，``False`` 把 ``error`` 记进事件/日志（``session_create``
的 ``auth_session_error`` 就是这个约定）。

密钥卫生：这里**只搬运密文与元信息**，不参与加解密；``X-Internal-Token``
从 ``INTERNAL_API_TOKEN`` 读，与 ``app/internal_auth.py``（服务端校验方）和
executor 的 ``_INTERNAL_HEADERS`` 是同一个变量、同一个头名。

base_url 解析顺序：``AIAS_BACKEND_URL`` → ``BACKEND_URL``（executor 用的旧名）
→ ``http://backend:8080``。两个名字都认，是为了不动既有部署的 .env。
"""

from __future__ import annotations

import logging
import os
from typing import Any, Mapping
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)

__all__ = [
    "DEFAULT_BACKEND_URL",
    "ENV_BACKEND_URL",
    "ENV_INTERNAL_TOKEN",
    "backend_url",
    "create_remote",
    "get_remote",
    "internal_headers",
    "list_remote",
    "purge_remote",
    "revoke_by_label_remote",
    "revoke_remote",
]

#: 首选的环境变量名（B1 命名统一走 AIAS_ 前缀）。
ENV_BACKEND_URL = "AIAS_BACKEND_URL"
#: 兼容旧名：executor / pivot 一直用 ``BACKEND_URL``。
ENV_LEGACY_BACKEND_URL = "BACKEND_URL"
#: 容器内默认地址（compose 服务名）。
DEFAULT_BACKEND_URL = "http://backend:8080"
#: 内部 token 变量：与 ``app/internal_auth.py`` 校验的是同一个。
ENV_INTERNAL_TOKEN = "INTERNAL_API_TOKEN"

#: 单次调用超时（秒）。会话读写在 agent 主链路上，不能等太久。
DEFAULT_TIMEOUT = 30.0

#: backend 内部端点前缀（注意是 ``/api/internal/v1``，与 ai-platform 自己的
#: ``/api/v1/internal`` 方向相反——两边各自的历史约定，别混）。
_INTERNAL_PREFIX = "/api/internal/v1"


# --------------------------------------------------------------------- 环境


def backend_url(base_url: str | None = None) -> str:
    """解析 backend 根地址（去尾部斜杠，允许调用方显式覆盖）。"""
    raw = (
        base_url
        or os.getenv(ENV_BACKEND_URL)
        or os.getenv(ENV_LEGACY_BACKEND_URL)
        or DEFAULT_BACKEND_URL
    )
    return str(raw).strip().rstrip("/")


def internal_headers(user_id: int = 0, *, token: str | None = None) -> dict[str, str]:
    """内部调用头：``X-Internal-Token`` + 可选的 ``X-User-Id``。

    ``user_id`` 只有 > 0 才带：backend 的 N-23 校验把"不传"当作"用 task 真实
    归属"，传 0 反而会被当成非法声明。
    """
    expected = os.getenv(ENV_INTERNAL_TOKEN, "") if token is None else token
    headers: dict[str, str] = {}
    if expected:
        headers["X-Internal-Token"] = expected
    if user_id and int(user_id) > 0:
        headers["X-User-Id"] = str(int(user_id))
    return headers


def _fail(error: str, **extra: Any) -> dict[str, Any]:
    """统一的失败结果（不外抛，字段固定 ``ok``/``error``）。"""
    result: dict[str, Any] = {"ok": False, "error": error}
    result.update(extra)
    return result


def _body_of(resp: httpx.Response) -> dict[str, Any]:
    """尽量把响应体读成 dict；非 JSON（网关 HTML 错误页等）就当空。"""
    try:
        parsed = resp.json()
    except Exception:  # noqa: BLE001 - 任何解析失败都只是"没有结构化响应体"
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _request(
    method: str,
    path: str,
    *,
    user_id: int = 0,
    json_body: Mapping[str, Any] | None = None,
    base_url: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """发一次内部请求并归一化结果。

    ``client`` 只给测试注入（``httpx.Client(transport=MockTransport(...))``）；
    生产走"一次性 client + ``trust_env=False``"，与 executor 的写法一致——
    不吃宿主代理环境变量，避免内部调用被 ``HTTP_PROXY`` 送去外部。
    """
    url = f"{backend_url(base_url)}{path}"
    headers = internal_headers(user_id)
    try:
        if client is not None:
            resp = client.request(
                method, url, headers=headers, json=dict(json_body) if json_body else None,
                timeout=timeout,
            )
        else:
            with httpx.Client(timeout=timeout, trust_env=False) as owned:
                resp = owned.request(
                    method, url, headers=headers,
                    json=dict(json_body) if json_body else None,
                )
    except Exception as exc:  # noqa: BLE001 - 连不上 backend 不是致命错误
        logger.warning("auth_session 内部调用失败 %s %s: %s", method, url, exc)
        return _fail(f"{type(exc).__name__}: {exc}", url=url, status=0)

    body = _body_of(resp)
    if resp.status_code != 200:
        message = str(body.get("message") or body.get("detail") or "")
        logger.warning(
            "auth_session 内部端点 HTTP %s %s %s", resp.status_code, method, url,
        )
        return _fail(
            f"HTTP {resp.status_code}: {message}".rstrip(": "),
            url=url,
            status=resp.status_code,
            body=body,
        )
    if body.get("code") not in (None, 200):
        # backend 的 Result 信封：HTTP 200 + code != 200 也是失败。
        return _fail(
            f"backend code {body.get('code')}: {body.get('message', '')}".rstrip(": "),
            url=url,
            status=resp.status_code,
            body=body,
        )
    return {
        "ok": True,
        "status": resp.status_code,
        "url": url,
        "data": body.get("data"),
        "body": body,
    }


def _session_path(task_id: str, *tail: str) -> str:
    """``/api/internal/v1/tasks/{taskId}/sessions[...]``（path 段一律转义）。"""
    parts = [_INTERNAL_PREFIX, "tasks", quote(str(task_id or ""), safe=""), "sessions"]
    parts.extend(quote(str(item or ""), safe="") for item in tail)
    return "/".join(parts)


# --------------------------------------------------------------------- 六个动作


def create_remote(
    task_id: str,
    user_id: int,
    body: Mapping[str, Any],
    *,
    base_url: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """建/换会话：``POST /api/internal/v1/tasks/{task_id}/sessions``。

    ``body`` 与 backend 的线上格式一致（camelCase：``label`` / ``roleTag`` /
    ``cookies`` / ``headers`` / ``ttlSeconds`` / ``id`` / ``sourceEvidenceId``）。
    """
    return _request(
        "POST", _session_path(task_id), user_id=user_id, json_body=body,
        base_url=base_url, timeout=timeout, client=client,
    )


def get_remote(
    task_id: str,
    session_id: str,
    user_id: int = 0,
    *,
    base_url: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """取会话明文：``GET /api/internal/v1/tasks/{task_id}/sessions/{session_id}``。

    跨 task / 已吊销 / 已过期时 backend 回 404，这里返回 ``ok=False`` +
    ``status=404``——调用方据此区分"会话没了"和"backend 挂了"。
    """
    return _request(
        "GET", _session_path(task_id, session_id), user_id=user_id,
        base_url=base_url, timeout=timeout, client=client,
    )


def list_remote(
    task_id: str,
    user_id: int = 0,
    *,
    base_url: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """列会话元信息：``GET /api/internal/v1/tasks/{task_id}/sessions``。"""
    return _request(
        "GET", _session_path(task_id), user_id=user_id,
        base_url=base_url, timeout=timeout, client=client,
    )


def revoke_remote(
    task_id: str,
    session_id: str,
    user_id: int = 0,
    *,
    base_url: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """吊销一条：``POST .../sessions/{session_id}/revoke``。"""
    return _request(
        "POST", _session_path(task_id, session_id, "revoke"), user_id=user_id,
        base_url=base_url, timeout=timeout, client=client,
    )


def revoke_by_label_remote(
    task_id: str,
    label: str,
    user_id: int = 0,
    *,
    base_url: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """按 label 批量吊销：``POST .../sessions/revoke-by-label``。"""
    return _request(
        "POST", _session_path(task_id, "revoke-by-label"), user_id=user_id,
        json_body={"label": label}, base_url=base_url, timeout=timeout, client=client,
    )


def purge_remote(
    *,
    grace_hours: float | None = None,
    user_id: int = 0,
    base_url: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """清过期/已吊销记录：``POST /api/internal/v1/auth-sessions/purge``。

    ``grace_hours`` 只在显式给了才发（backend 侧不读这个字段也不报错，
    缺省用服务自己的宽限期）。
    """
    path = f"{_INTERNAL_PREFIX}/auth-sessions/purge"
    body = None if grace_hours is None else {"graceHours": grace_hours}
    return _request(
        "POST", path, user_id=user_id, json_body=body,
        base_url=base_url, timeout=timeout, client=client,
    )
