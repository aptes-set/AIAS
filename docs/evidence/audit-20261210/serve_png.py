"""最小复现服务器：给 auth-browser-helper 的 img-fetch 分支喂一个真实 PNG。

背景：tools/auth-browser-helper.py::_grab 三个形态里，第 2 形态（<img src="http...">）
的返回值引用了未定义变量 b64（第 681 行），只要站点把验证码当 image/* 直接吐出来，
helper 就 500。auth-lab 的 /auth-lab/captcha 返回的是 JSON（api-json 形态），所以掩盖了这个 bug。

用法：
    python docs/evidence/audit-20261210/serve_png.py 18899
    # 然后
    curl -s -X POST localhost:18800/probe   -d '{"url":"http://host.docker.internal:18899/page.html","task_id":"t"}'
    curl -s -X POST localhost:18800/captcha/grab -d '{"session_id":"...","task_id":"t","selector":"#cap"}'
预期（修前）：HTTP 500 {"ok": false, "error": "name 'b64' is not defined"}
预期（修后）：HTTP 200 source=img-fetch, image 为 data:image/png;base64,...
"""
from __future__ import annotations

import base64
import json
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

# 一张真实的 80x28 PNG（白底黑框，够 element/浏览器当图片处理）
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAFAAAAAcCAIAAAB0t+3qAAAAWklEQVR4nO3NMQEAAAgDoC251a3gLzSg"
    "XTdJkiRJkiRJkiRJkiRJkiRJkiRJkiRJkiRJkiRJkiRJkiRJkiRJkiRJkiRJkiRJkiRJkiRJkiRJ"
    "kiRJkiRJkqRPC7Z0AAHkbF9QAAAAAElFTkSuQmCC"
)

PAGE = """<!doctype html><html><head><title>登录 Login</title></head><body>
<form method="post" action="/login">
  <input id="user" name="username" placeholder="账号">
  <input id="pass" name="password" type="password" placeholder="密码">
  <img id="cap" alt="captcha" src="/captcha.png">
  <input id="code" name="captcha" placeholder="验证码">
  <button type="submit">登录</button>
</form></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print("REQ", self.path, flush=True)

    def do_GET(self):
        if self.path.startswith("/page"):
            raw = PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        elif self.path.startswith("/captcha"):
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(PNG)))
            self.end_headers()
            self.wfile.write(PNG)
        else:
            self.send_response(404)
            self.end_headers()
            self.wfile.write(json.dumps({"error": "not found"}).encode())


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 18899
    print(f"serving http://0.0.0.0:{port}/page.html", flush=True)
    HTTPServer(("0.0.0.0", port), Handler).serve_forever()
