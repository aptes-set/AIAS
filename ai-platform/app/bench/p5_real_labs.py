"""P5 本地真实网络 lab（Cloud/Container/Network，OFFLINE）。

用本机 HTTP/TCP 服务验证工具真实发请求/探测的能力，而不是只测纯函数：
- Cloud/Container：S3 ListBucket、K8s 匿名 API、Registry /v2/；
- Network：端口 open/closed、DNS localhost。
只监听 127.0.0.1 随机端口，测试结束即关闭。
"""
from __future__ import annotations

import asyncio
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from app.bench.runner import BenchmarkCase, BenchmarkReport, run_suite


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # noqa: A003
        return

    def do_GET(self):  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path == "/s3":
            body = b"<ListBucketResult><Contents><Key>a.txt</Key></Contents></ListBucketResult>"
            self.send_response(200)
        elif path == "/version":
            body = b'{"gitVersion":"v1.30.0"}'
            self.send_response(200)
        elif path == "/api/v1/namespaces":
            body = b'{"items":[{"metadata":{"name":"default"}}]}'
            self.send_response(200)
        elif path == "/api/v1/pods":
            body = b"forbidden"
            self.send_response(403)
        elif path == "/v2/":
            body = b"{}"
            self.send_response(200)
        else:
            body = b"not found"
            self.send_response(404)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class _Server:
    def __enter__(self):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.httpd.server_port}"
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)


def cloud_cases(base: str) -> list[BenchmarkCase]:
    def case(id_, desc, fn):
        async def _run(fn=fn):
            return {"value": await fn()}

        def _score(result):
            return 1.0 if result["value"].get("ok") else 0.0

        return BenchmarkCase(id_, desc, _run, _score)

    async def s3_public():
        from app.agent.cloud_tools import s3_bucket_check

        out = await s3_bucket_check({"url": base + "/s3"})
        return {**out, "ok": out.get("public_list") is True}

    async def s3_missing():
        from app.agent.cloud_tools import s3_bucket_check

        out = await s3_bucket_check({"url": base + "/missing"})
        return {**out, "ok": out.get("status") == 404}

    async def k8s_version():
        from app.agent.cloud_tools import k8s_api_check

        out = await k8s_api_check({"baseUrl": base})
        return {**out, "ok": any(f["rule"] == "k8s.version_anonymous"
                                 for f in out.get("findings") or [])}

    async def k8s_ns():
        from app.agent.cloud_tools import k8s_api_check

        out = await k8s_api_check({"baseUrl": base})
        return {**out, "ok": any(f["rule"] == "k8s.namespaces_anonymous"
                                 for f in out.get("findings") or [])}

    async def registry():
        from app.agent.cloud_tools import registry_check

        out = await registry_check({"baseUrl": base})
        return {**out, "ok": out.get("anonymous") is True}

    return [
        case("cloud-s3-list", "S3 公开列表", s3_public),
        case("cloud-s3-404", "S3 不存在桶", s3_missing),
        case("cloud-k8s-version", "K8s 匿名 version", k8s_version),
        case("cloud-k8s-ns", "K8s 匿名 namespaces", k8s_ns),
        case("container-registry", "Registry 匿名 catalog", registry),
    ]


async def network_cases() -> list[BenchmarkCase]:
    from app.agent.network_tools import dns_lookup, port_scan

    async def _open_server():
        server = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        return server, port

    server, open_port = await _open_server()

    async def open_port_case():
        out = await port_scan({"host": "127.0.0.1", "ports": [open_port], "timeout": 1})
        return {**out, "ok": open_port in out.get("open", [])}

    async def closed_port_case():
        out = await port_scan({"host": "127.0.0.1", "ports": [1], "timeout": 0.3})
        return {**out, "ok": 1 not in out.get("open", [])}

    async def dns_case():
        out = await dns_lookup({"host": "localhost"})
        return {**out, "ok": bool(out.get("addresses"))}

    async def dns_ipv4_case():
        out = await dns_lookup({"host": "127.0.0.1"})
        return {**out, "ok": "127.0.0.1" in (out.get("ipv4") or [])}

    async def dns_ipv6_case():
        out = await dns_lookup({"host": "::1"})
        return {**out, "ok": "::1" in (out.get("ipv6") or [])}

    def case(id_, desc, fn):
        async def _run(fn=fn):
            return {"value": await fn()}

        def _score(result):
            return 1.0 if result["value"].get("ok") else 0.0

        return BenchmarkCase(id_, desc, _run, _score)

    cases = [
        case("net-port-open", "本地开放端口", open_port_case),
        case("net-port-closed", "本地关闭端口", closed_port_case),
        case("net-dns-localhost", "DNS localhost", dns_case),
        case("net-dns-ipv4", "DNS IPv4 字面量", dns_ipv4_case),
        case("net-dns-ipv6", "DNS IPv6 字面量", dns_ipv6_case),
    ]
    # server 由调用方在 suite 结束后关闭；通过属性挂到 case 上不优雅，返回关闭函数
    return cases, server.close


async def run_cloud_lab() -> BenchmarkReport:
    old = os.environ.get("ALLOW_INTERNAL_TARGETS")
    os.environ["ALLOW_INTERNAL_TARGETS"] = "1"
    try:
        with _Server() as srv:
            return await run_suite("P5-Cloud", cloud_cases(srv.base), timeout_s=30)
    finally:
        if old is None:
            os.environ.pop("ALLOW_INTERNAL_TARGETS", None)
        else:
            os.environ["ALLOW_INTERNAL_TARGETS"] = old


async def run_network_lab() -> BenchmarkReport:
    old = os.environ.get("ALLOW_INTERNAL_TARGETS")
    os.environ["ALLOW_INTERNAL_TARGETS"] = "1"
    cases, close = await network_cases()
    try:
        return await run_suite("P5-Network", cases, timeout_s=30)
    finally:
        close()
        if old is None:
            os.environ.pop("ALLOW_INTERNAL_TARGETS", None)
        else:
            os.environ["ALLOW_INTERNAL_TARGETS"] = old
