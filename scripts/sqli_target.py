"""CP-2 1.12 端到端靶场：极简 SQLi 演示目标（仅本地测试用，勿部署公网）。

行为：
  GET /product?id=1        -> 200 "Widget A, price 9.99"
  GET /product?id=1'       -> 500 "You have an error in your SQL syntax near ''' at line 1"
  GET /product?id=1 AND 1=2 -> 200 空列表
  GET /health              -> 200 ok
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse


class Handler(BaseHTTPRequestHandler):
    server_version = "DemoShop/1.0"

    def _send(self, code: int, body: str) -> None:
        data = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):  # noqa: N802
        u = urlparse(self.path)
        if u.path == "/health":
            return self._send(200, "ok")
        if u.path == "/product":
            pid = (parse_qs(u.query).get("id") or [""])[0]
            low = pid.replace("%20", " ")
            # 布尔盲注语义：真条件返回正常行，假条件返回空列表
            norm = low.replace(" ", "")
            true_pat = ("1=1" in norm) or ("1'='1" in norm)
            false_pat = ("1=2" in norm) or ("1'='2" in norm)
            baseline = "<ul><li>" + ("A" * 40) + " Widget 1, price 9.99</li></ul>"
            if true_pat and not false_pat:
                return self._send(200, baseline)
            if false_pat:
                return self._send(200, "<ul></ul>")
            if pid.isdigit():
                filler = "A" * (int(pid) * 40)
                return self._send(200, f"<ul><li>{filler} Widget {pid}, price 9.99</li></ul>")
            if "'" in pid or '"' in pid:
                return self._send(
                    500,
                    "You have an error in your SQL syntax near ''' at line 1",
                )
            return self._send(200, baseline)
        return self._send(404, "not found")

    def log_message(self, fmt, *args):  # 静默
        return


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
