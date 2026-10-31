"""P5/P7 CTF 真实本地平台 lab：本地 HTTP 平台 + 内核 ctf_* 工具 + CTFWorkflow。

平台只在本机随机端口，提供 login/list/attachment/submit；验证 P7 的登录、选题、
附件下载、提交 flag 全链路（不是 mock tool）。
"""
from __future__ import annotations

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from app.bench.runner import BenchmarkCase, run_suite

FLAG = "flag{local-ctf-lab}"


class _Platform(BaseHTTPRequestHandler):
    def log_message(self, *args):  # noqa: A003
        return

    def _json(self, code, obj, headers=None):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):  # noqa: N802
        n = int(self.headers.get("content-length") or 0)
        raw = self.rfile.read(n)
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            from urllib.parse import parse_qs
            body = {k: v[0] for k, v in parse_qs(raw.decode(errors="replace")).items()}
        if self.path == "/login":
            if body.get("username") == "alice" and body.get("password") == "pw":
                self._json(200, {"ok": True}, {"Set-Cookie": "sid=lab; Path=/"})
            else:
                self._json(401, {"ok": False})
            return
        if self.path == "/api/submit":
            if body.get("flag") == FLAG:
                self._json(200, {"correct": True})
            else:
                self._json(400, {"correct": False})
            return
        self._json(404, {"error": "not found"})

    def do_GET(self):  # noqa: N802
        if self.path == "/api/challenges":
            self._json(200, {"items": [
                {"id": "1", "title": "web", "files": ["/files/a.txt"]},
                {"id": "2", "title": "pwn", "files": []},
            ]})
            return
        if self.path == "/files/a.txt":
            body = b"lab attachment\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self._json(404, {"error": "not found"})


class _Server:
    def __enter__(self):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Platform)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.httpd.server_port}"
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)


def _case(id_, desc, fn):
    async def _run(fn=fn):
        return {"value": await fn()}

    def _score(result):
        return 1.0 if result["value"].get("ok") else 0.0

    return BenchmarkCase(id_, desc, _run, _score)


async def run_ctf_real_lab():
    from app.agent.executor import execute_tool
    from app.ctf.workflow import CTFWorkflow

    old = os.environ.get("ALLOW_INTERNAL_TARGETS")
    os.environ["ALLOW_INTERNAL_TARGETS"] = "1"
    try:
        with _Server() as srv:
            async def _run(flag=FLAG):
                async def solve(_challenge, _attachments):
                    return flag

                return await CTFWorkflow(
                    execute_tool, solve_fn=solve, user_id=1, task_id="ctf-lab",
                ).run(base_url=srv.base, username="alice", password="pw",
                      challenge_id="1", submit_path="/api/submit", login_path="/login",
                      list_path="/api/challenges")

            async def login_ok():
                run = await _run()
                return {"ok": run.status == "submitted", "run": run.as_dict()}

            async def selected_web():
                run = await _run()
                return {"ok": run.challenge.get("id") == "1"}

            async def attachment():
                run = await _run()
                return {"ok": any(a.get("ok") for a in run.attachments)}

            async def submitted():
                run = await _run()
                return {"ok": run.status == "submitted" and bool(run.submit)}

            async def wrong_password():
                run = await CTFWorkflow(execute_tool, solve_fn=lambda c, a: _noop(),
                                        user_id=1, task_id="ctf-lab").run(
                    base_url=srv.base, username="alice", password="bad",
                    login_path="/login", list_path="/api/challenges")
                return {"ok": run.status == "login_failed"}

            cases = [
                _case("ctfr-01", "登录+提交全链路", login_ok),
                _case("ctfr-02", "选题 web", selected_web),
                _case("ctfr-03", "附件下载", attachment),
                _case("ctfr-04", "提交 flag", submitted),
                _case("ctfr-05", "错误口令", wrong_password),
            ]
            return await run_suite("P5-CTF-Real", cases, timeout_s=30)
    finally:
        if old is None:
            os.environ.pop("ALLOW_INTERNAL_TARGETS", None)
        else:
            os.environ["ALLOW_INTERNAL_TARGETS"] = old


async def _noop():
    return ""
