"""P5 Social 真实本地 HTTP lab：本地情报页 + http_request/ioc_extract。"""
from __future__ import annotations

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from app.bench.runner import BenchmarkCase, run_suite

PAGE = b"target 1.2.3.4 https://evil.test/x contact a@corp.test"


class _H(BaseHTTPRequestHandler):
    def log_message(self, *args):  # noqa: A003
        return

    def do_GET(self):  # noqa: N802
        body = PAGE if self.path == "/page" else b"clean"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class _Server:
    def __enter__(self):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _H)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.httpd.server_port}"
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)


async def _fetch(url):
    from app.agent.executor import execute_tool

    return await execute_tool("http_request", {"method": "GET", "url": url},
                              user_id=1, task_id="social-lab")


def _case(id_, desc, fn):
    async def _run(fn=fn):
        return {"value": await fn()}

    def _score(result):
        return 1.0 if result["value"].get("ok") else 0.0

    return BenchmarkCase(id_, desc, _run, _score)


async def run_social_real_lab():
    from app.agent.executor import execute_tool

    old = os.environ.get("ALLOW_INTERNAL_TARGETS")
    os.environ["ALLOW_INTERNAL_TARGETS"] = "1"
    try:
        with _Server() as srv:
            async def body():
                out = await _fetch(srv.base + "/page")
                return {"ok": out.get("status") == 200, "text": out.get("body") or ""}

            async def iocs():
                text = (await body())["text"]
                out = await execute_tool("ioc_extract", {"text": text}, user_id=1, task_id="social-lab")
                return {"ok": "1.2.3.4" in (out.get("ips") or []), "out": out}

            async def urls():
                text = (await body())["text"]
                out = await execute_tool("extract_urls", {"text": text}, user_id=1, task_id="social-lab")
                return {"ok": "https://evil.test/x" in (out.get("urls") or [])}

            async def domains():
                text = (await body())["text"]
                out = await execute_tool("ioc_extract", {"text": text}, user_id=1, task_id="social-lab")
                return {"ok": "corp.test" in (out.get("domains") or [])}

            async def clean():
                out = await _fetch(srv.base + "/clean")
                return {"ok": out.get("status") == 200 and "1.2.3.4" not in (out.get("body") or "")}

            cases = [
                _case("socr-01", "抓取情报页", body),
                _case("socr-02", "IOC IP", iocs),
                _case("socr-03", "URL 提取", urls),
                _case("socr-04", "域名", domains),
                _case("socr-05", "clean 页", clean),
            ]
            return await run_suite("P5-Social-Real", cases, timeout_s=20)
    finally:
        if old is None:
            os.environ.pop("ALLOW_INTERNAL_TARGETS", None)
        else:
            os.environ["ALLOW_INTERNAL_TARGETS"] = old
