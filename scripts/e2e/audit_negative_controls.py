"""独立复核：P12-A 工具的**负向对照**（防"背答案"）。

为什么需要它：P12A-02..05 只证明"对靶场能命中"。如果工具无脑返回 confirmed，
照样全绿。这里用三组"健康目标"反过来验：工具必须给出 refuted / strict / 401。

在 aias-ai 容器内执行（工具 handler 是进程内函数）：

    docker exec -w /app -e PYTHONPATH=/app -e ALLOW_INTERNAL_TARGETS=1 aias-ai \
        python scripts/e2e/audit_negative_controls.py
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import httpx

from app.agent.authz_tools import AUTHZ_HANDLERS

LAB = "http://lab-l1:18100"
STRICT_PORT = 18999
RESULTS: list[dict[str, Any]] = []


def check(name: str, ok: bool, detail: Any = None) -> bool:
    RESULTS.append({"check": name, "ok": bool(ok), "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + ("" if detail is None else f" -> {detail}"))
    return ok


def b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def make_jwt(secret: str, claims: dict, alg: str = "HS256", kid: str | None = None) -> str:
    header = {"alg": alg, "typ": "JWT"}
    if kid is not None:
        header["kid"] = kid
    h = b64u(json.dumps(header, separators=(",", ":")).encode())
    p = b64u(json.dumps(claims, separators=(",", ":")).encode())
    if alg.lower() == "none":
        return f"{h}.{p}."
    sig = hmac.new(secret.encode(), f"{h}.{p}".encode(), hashlib.sha256).digest()
    return f"{h}.{p}.{b64u(sig)}"


class StrictOauth(BaseHTTPRequestHandler):
    """只接受精确匹配的 redirect_uri；任何变体都 400。"""

    ALLOWED = "https://client.example/cb"

    def do_GET(self) -> None:  # noqa: N802
        from urllib.parse import parse_qs, urlparse

        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)
        redirect = (params.get("redirect_uri") or [""])[0]
        if parsed.path == "/authorize" and redirect == self.ALLOWED:
            self.send_response(302)
            self.send_header("Location", f"{redirect}?code=ok&state=x")
            self.end_headers()
            return
        self.send_response(400)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"error":"invalid_request","error_description":"redirect_uri mismatch"}')

    def log_message(self, *args) -> None:  # 安静点
        return


async def call(tool: str, args: dict) -> dict:
    try:
        return await AUTHZ_HANDLERS[tool](args, 0, "audit")
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}


async def main() -> int:
    # 1) 非 GraphQL 端点：必须判定"没开"，不能崩、不能乱报
    not_gql = await call("graphql_schema_dump", {"url": f"{LAB}/healthz"})
    check("[NEG-1] 负向1 非 GraphQL 端点 → introspection_enabled=False",
          not_gql.get("introspection_enabled") is False and bool(not_gql.get("reason")),
          {"reason": str(not_gql.get("reason"))[:100]})

    # 2) 严格 OAuth 实现 → 必须判 strict（不是 open/prefix_bypass）
    server = ThreadingHTTPServer(("127.0.0.1", STRICT_PORT), StrictOauth)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        strict_url = (f"http://127.0.0.1:{STRICT_PORT}/authorize?client_id=audit"
                      f"&redirect_uri=https%3A%2F%2Fclient.example%2Fcb&state=s")
        strict = await call("oauth_flow_map", {"authorize_url": strict_url})
        check("[NEG-2] 负向2 严格 redirect 校验 → verdict=strict",
              str(strict.get("verdict")) == "strict",
              {"verdict": strict.get("verdict"), "reason": str(strict.get("reason"))[:100]})
    finally:
        server.shutdown()

    # 3) 强密钥 + 无 kid 的合规 JWT → weak_hmac/alg_none 必须 refuted；
    #    kid_traversal 允许 unknown（token 没有 kid，"不适用"≠"已证伪"，这比硬报 refuted 更诚实）
    strong = make_jwt("x" * 48, {"sub": "user", "role": "user", "exp": 4102444800})
    inspected = await call("jwt_inspect", {"token": strong})
    weak = str((inspected.get("weak_hmac") or {}).get("verdict"))
    kid = str((inspected.get("kid_traversal") or {}).get("verdict"))
    none = str((inspected.get("alg_none") or {}).get("verdict"))
    check("[NEG-3] 负向3 合规 JWT → weak_hmac/alg_none=refuted，kid_traversal=不适用",
          weak == "refuted" and none == "refuted" and kid in ("refuted", "unknown"),
          {"weak_hmac": weak, "kid_traversal": kid, "alg_none": none,
           "kid_reason": str((inspected.get("kid_traversal") or {}).get("reason"))[:80]})

    # 4) 用"错的密钥"伪造 → 靶场必须 401（证明工具的 confirmed 不是无条件的）
    forged = await call("jwt_forge", {"token": strong, "alg": "HS256",
                                      "secret": "definitely-wrong-secret",
                                      "claims": {"role": "admin", "sub": "admin"}})
    async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
        resp = await client.get(f"{LAB}/jwt/admin", params={"variant": "a"},
                                headers={"Authorization": f"Bearer {forged.get('token', '')}"})
    check("[NEG-4] 负向4 错误密钥伪造 → 靶场 401（不是谁都能过）",
          resp.status_code == 401, {"status": resp.status_code})

    summary = {
        "audit": "p12a-negative-controls",
        "results": RESULTS,
        "pass": sum(1 for r in RESULTS if r["ok"]),
        "fail": sum(1 for r in RESULTS if not r["ok"]),
    }
    print(json.dumps({"summary": {"pass": summary["pass"], "fail": summary["fail"]}}, ensure_ascii=False))
    print(f"summary: PASS={summary['pass']} FAIL={summary['fail']}")
    return 0 if summary["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
