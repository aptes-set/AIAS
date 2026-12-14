"""B3-01：流量回放请求重建 + 单次重放（GAP：B3 的 replay 接口）。

从 ``HttpExchange`` 重建可重放的请求：保留 method/url/业务 headers/body，剥离 hop-by-hop
头（Connection/Proxy-Connection/Keep-Alive/Transfer-Encoding/TE/Trailer/Upgrade/Host/
Content-Length），Content-Length 由 HTTP 客户端重新计算。重放只做一次请求，不写回录制 store，
也不自动沿跳转；调用方可注入 httpx 风格 client 做离线测试。

边界：本模块不校验目标是否在 scope 内（调用方/路由层需先过既有范围策略）；不做重试、不做
并发回放、不自动把响应入图；HTTP/2 仍是代理层的独立缺口，不在这里伪称支持。
"""
from __future__ import annotations

import time
from typing import Any, Mapping

import httpx

from app.traffic.traffic_record import HttpExchange, TrafficStore, body_bytes

HOP_BY_HOP = frozenset({
    "connection", "proxy-connection", "keep-alive", "transfer-encoding", "te",
    "trailer", "upgrade", "host", "content-length",
})


def build_replay_request(exchange: HttpExchange) -> dict[str, Any]:
    """把录制交换还原成 method/url/headers/body 四元组（剥离 hop-by-hop）。"""
    if exchange is None:
        raise ValueError("exchange is required")
    url = str(exchange.url or "").strip()
    if not url:
        raise ValueError("exchange url is empty")
    method = str(exchange.method or "GET").strip().upper() or "GET"
    headers: dict[str, str] = {}
    for name, value in dict(exchange.headers or {}).items():
        key = str(name).strip()
        if not key or key.lower() in HOP_BY_HOP:
            continue
        headers[key] = str(value)
    body = body_bytes(exchange.req_body)
    return {"method": method, "url": url, "headers": headers,
            "body": body}


async def replay_exchange(exchange: HttpExchange, *, client: Any | None = None,
                          timeout: float = 15.0, max_body: int = 65536) -> dict[str, Any]:
    """重放一次交换；网络/HTTP 异常都折成 ``ok=false``，不向上抛。"""
    try:
        request = build_replay_request(exchange)
    except ValueError as exc:
        return {"ok": False, "method": str(getattr(exchange, "method", "") or ""),
                "url": str(getattr(exchange, "url", "") or ""), "status_code": 0,
                "headers": {}, "body": "", "truncated": False,
                "elapsed_ms": 0.0, "error": str(exc)}
    own_client = client is None
    if own_client:
        client = httpx.AsyncClient(timeout=timeout, follow_redirects=False)
    started = time.perf_counter()
    try:
        response = await client.request(
            request["method"], request["url"], headers=request["headers"],
            content=(request["body"] if request["body"] else None))
        elapsed = (time.perf_counter() - started) * 1000.0
        text = str(getattr(response, "text", "") or "")
        return {
            "ok": True, "method": request["method"], "url": request["url"],
            "status_code": int(getattr(response, "status_code", 0) or 0),
            "headers": {str(k).lower(): str(v)
                        for k, v in dict(getattr(response, "headers", {}) or {}).items()},
            "body": text[:max_body], "truncated": len(text) > max_body,
            "elapsed_ms": round(elapsed, 2), "error": "",
        }
    except Exception as exc:  # noqa: BLE001 - 重放失败结构化返回
        elapsed = (time.perf_counter() - started) * 1000.0
        return {
            "ok": False, "method": request["method"], "url": request["url"],
            "status_code": 0, "headers": {}, "body": "", "truncated": False,
            "elapsed_ms": round(elapsed, 2),
            "error": f"{type(exc).__name__}: {exc}"[:500],
        }
    finally:
        if own_client:
            closer = getattr(client, "aclose", None)
            if callable(closer):
                await closer()


async def replay_from_store(store: TrafficStore, task_id: int, exchange_id: int,
                            **kwargs: Any) -> dict[str, Any]:
    """按 task/exchange 取录制并重放；跨 task 访问抛 ``CrossTaskAccessError``。"""
    exchange = store.get(int(task_id), int(exchange_id))
    return await replay_exchange(exchange, **kwargs)


__all__ = ["HOP_BY_HOP", "build_replay_request", "replay_exchange", "replay_from_store"]
