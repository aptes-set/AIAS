#!/usr/bin/env python3
"""Private-lab HTTP fixture for FULL-REPAIR acceptance (no external deps)."""
from __future__ import annotations

import argparse
import json
import secrets
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=18999)
    ap.add_argument("--log", default="")
    ap.add_argument("--nonce", default="")
    args = ap.parse_args()
    nonce = args.nonce or secrets.token_hex(16)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *a):
            pass

        def _send(self, status: int, body: bytes, ctype: str = "text/plain; charset=utf-8"):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            parsed = urlparse(self.path)
            q = parse_qs(parsed.query)
            rec = {
                "ts": time.time(), "method": self.command, "path": self.path,
                "client": self.client_address[0], "headers": dict(self.headers),
            }
            if args.log:
                try:
                    with open(args.log, "a", encoding="utf-8") as fh:
                        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                except OSError:
                    pass
            if parsed.path.startswith("/delay"):
                try:
                    time.sleep(max(0.0, min(float((q.get("ms") or ["1000"])[0]) / 1000.0, 30.0)))
                except ValueError:
                    pass
                ident = (q.get("id") or ["delay"])[0]
                self._send(200, f"delayed:{ident}:{nonce}".encode())
                return
            if parsed.path.startswith("/status/"):
                try:
                    code = int(parsed.path.rsplit("/", 1)[1])
                except ValueError:
                    code = 400
                self._send(code, f"status:{code}:{nonce}".encode())
                return
            if parsed.path in ("/nonce", "/") or parsed.path.startswith("/nonce/"):
                ident = parsed.path[len("/nonce/"):] if parsed.path.startswith("/nonce/") else "root"
                self._send(200, f"{ident}:{nonce}:{time.time()}".encode())
                return
            self._send(404, f"not-found:{nonce}".encode())

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(json.dumps({"ok": True, "host": args.host, "port": args.port, "nonce": nonce}), flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
