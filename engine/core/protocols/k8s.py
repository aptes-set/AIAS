"""Kubernetes 攻击面只读探测（CP-7.5）。

只做**只读**探测，不创建/修改任何资源：
- API Server(6443)：``/version``、``/api``、``/healthz``、匿名访问 ``/api/v1/namespaces``
- Kubelet(10250)：匿名 ``/pods``、``/healthz``
- etcd(2379/2381)：``/health``、``/version``

判定口径：
- 匿名能读命名空间/ Pod 列表 → ``vulnerable=True``（未授权访问，detect 级）
- 仅能读 ``/version`` / ``/healthz`` → 可识别但需认证，不判漏洞
- 无真实集群时本模块只保证协议行为正确，真实环境结论标「待验证」
"""
from __future__ import annotations

import asyncio
import json
import ssl
from typing import Any

from .base import ProbeResult, make_result

MAX_BODY = 256 * 1024


async def _http_get(host: str, port: int, path: str, timeout: float = 4.0,
                    use_tls: bool = True) -> dict[str, Any]:
    """极简 HTTP/1.1 GET，返回 {status, headers, body}；失败抛异常由上层处理。"""
    ctx = None
    if use_tls:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(host, port, ssl=ctx),
        timeout=timeout,
    )
    try:
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            "User-Agent: sentinel-x/probe\r\n"
            "Accept: application/json\r\n"
            "Connection: close\r\n\r\n"
        )
        writer.write(req.encode("utf-8"))
        await writer.drain()
        buf = b""
        while len(buf) < MAX_BODY:
            chunk = await asyncio.wait_for(reader.read(8192), timeout=timeout)
            if not chunk:
                break
            buf += chunk
        head, _, body = buf.partition(b"\r\n\r\n")
        lines = head.decode("iso-8859-1", "replace").splitlines()
        status_line = lines[0] if lines else ""
        status = 0
        parts = status_line.split(" ")
        if len(parts) >= 2 and parts[1].isdigit():
            status = int(parts[1])
        return {
            "status": status,
            "body": body[:MAX_BODY].decode("utf-8", errors="replace"),
            "status_line": status_line,
        }
    finally:
        try:
            writer.close()
        except Exception:  # noqa: BLE001
            pass


def evaluate_api(
    version: dict[str, Any] | None,
    namespaces: dict[str, Any] | None,
    healthz: dict[str, Any] | None,
) -> tuple[bool, dict[str, Any]]:
    """纯函数：根据若干响应判定 API Server 是否未授权可读。"""
    evidence: dict[str, Any] = {}
    vulnerable = False
    if version and version.get("status"):
        evidence["version_status"] = version["status"]
        try:
            data = json.loads(version.get("body") or "{}")
            if data.get("gitVersion"):
                evidence["git_version"] = data["gitVersion"]
        except (ValueError, TypeError):
            pass
    if namespaces is not None:
        status = namespaces.get("status") or 0
        evidence["namespaces_status"] = status
        if status == 200:
            vulnerable = True
            evidence["anonymous_namespace_read"] = True
            try:
                data = json.loads(namespaces.get("body") or "{}")
                items = data.get("items")
                if isinstance(items, list):
                    evidence["namespace_count"] = len(items)
            except (ValueError, TypeError):
                pass
        elif status in (401, 403):
            evidence["anonymous_namespace_read"] = False
            evidence["auth_required"] = True
    if healthz and healthz.get("status"):
        evidence["healthz_status"] = healthz["status"]
    return vulnerable, evidence


async def _try(path: str, host: str, port: int, timeout: float, use_tls: bool = True):
    try:
        return await _http_get(host, port, path, timeout=timeout, use_tls=use_tls)
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}", "status": 0}


async def probe(host: str, port: int = 6443, timeout: float = 5.0) -> ProbeResult:
    res = make_result("k8s", host, port)
    version = await _try("/version", host, port, timeout)
    if version.get("error"):
        # 6443 不通时给一次 8080（kubectl proxy / insecure port）机会
        version = await _try("/version", host, 8080, timeout, use_tls=False)
    if version.get("error"):
        res.error = version["error"]
        return res

    res.reachable = True
    namespaces = await _try("/api/v1/namespaces?limit=1", host, port, timeout)
    healthz = await _try("/healthz", host, port, timeout)

    vulnerable, evidence = evaluate_api(version, namespaces, healthz)

    # kubelet / etcd 只做附加探测（失败不影响主结论）
    kubelet = await _try("/pods?limit=1", host, 10250, timeout, use_tls=False)
    if not kubelet.get("error"):
        evidence["kubelet_status"] = kubelet.get("status")
        if kubelet.get("status") == 200:
            vulnerable = True
            evidence["anonymous_kubelet_pods"] = True

    etcd = await _try("/health", host, 2379, timeout, use_tls=False)
    if not etcd.get("error"):
        evidence["etcd_status"] = etcd.get("status")
        if etcd.get("status") == 200:
            evidence["etcd_anonymous_health"] = True

    res.vulnerable = vulnerable
    res.capability = "detect" if vulnerable else "detect_only"
    res.evidence = evidence
    return res
