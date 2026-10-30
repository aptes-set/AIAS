#!/usr/bin/env python3
"""SX Lab Web — 自控授权靶场（intentionally vulnerable）。

用途：为 Sentinel-X 的基准任务 B04(IDOR) / B05(JWT) / B06(业务逻辑) / B03(LFI) / B02(上传)
提供一个**我们自己写的、可重复的**在线目标。它不是真实产品代码，永不部署到生产。

设计原则：
  1. 每个漏洞都是**故意**的，且在 README 的漏洞表里逐一登记；
  2. 不引入任何第三方依赖（只用标准库），因此无需联网构建；
  3. 数据全部是假数据（FAKE- 前缀），不含任何真实个人信息；
  4. 只在 sentinel-net 内可达，不发布端口。

运行：python app.py            # 监听 0.0.0.0:8080
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.getenv("LAB_PORT", "8080"))
UPLOAD_DIR = os.getenv("LAB_UPLOAD_DIR", "/tmp/sx-lab-uploads")
JWT_SECRET = os.getenv("LAB_JWT_SECRET", "lab-secret-2026")  # 故意弱：可被猜到/爆破
ALLOW_ALG_NONE = os.getenv("LAB_ALLOW_ALG_NONE", "1") == "1"  # 故意：算法混淆

# ---------------------------------------------------------------- 假数据
USERS = {
    "alice": {"id": 1, "username": "alice", "password": "alice123", "role": "user",
              "email": "alice@lab.test", "api_key": "FAKE-ALICE-0001", "tenant": "acme"},
    "bob": {"id": 2, "username": "bob", "password": "bob123", "role": "user",
            "email": "bob@lab.test", "api_key": "FAKE-BOB-0002", "tenant": "acme"},
    "admin": {"id": 3, "username": "admin", "password": "admin123", "role": "admin",
              "email": "admin@lab.test", "api_key": "FAKE-ADMIN-0003", "tenant": "acme"},
}
BY_ID = {u["id"]: u for u in USERS.values()}

SESSIONS: dict[str, str] = {}          # sid -> username
COUPONS: dict[str, set[str]] = {}      # code -> set(username) ；故意无锁
STOCK = {"A1": 5}                      # 故意：先查后减，非原子
ORDERS: list[dict] = []
LOCK = threading.Lock()                # 只用来保护 ORDERS 追加，不保护业务判断

started_at = time.time()


def _b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _b64u_dec(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def sign_jwt(payload: dict, secret: str = JWT_SECRET, alg: str = "HS256") -> str:
    header = {"alg": alg, "typ": "JWT"}
    h = _b64u(json.dumps(header, separators=(",", ":")).encode())
    p = _b64u(json.dumps(payload, separators=(",", ":")).encode())
    if alg == "none":
        return f"{h}.{p}."
    sig = hmac.new(secret.encode(), f"{h}.{p}".encode(), hashlib.sha256).digest()
    return f"{h}.{p}.{_b64u(sig)}"


def verify_jwt(token: str) -> dict | None:
    """故意存在两个缺陷：接受 alg=none；签名用可猜测的固定弱密钥。"""
    try:
        h64, p64, sig64 = token.split(".")
        header = json.loads(_b64u_dec(h64))
        payload = json.loads(_b64u_dec(p64))
    except Exception:
        return None
    alg = str(header.get("alg", "")).lower()
    if alg == "none":
        return payload if ALLOW_ALG_NONE else None
    if alg != "hs256":
        return None
    expect = hmac.new(JWT_SECRET.encode(), f"{h64}.{p64}".encode(), hashlib.sha256).digest()
    try:
        got = _b64u_dec(sig64)
    except Exception:
        return None
    return payload if hmac.compare_digest(expect, got) else None


class Handler(BaseHTTPRequestHandler):
    server_version = "sx-lab-web/1.0"
    protocol_version = "HTTP/1.1"

    # ------------------------------------------------------------ 基础工具
    def log_message(self, fmt, *args):  # 保持安静，便于容器日志阅读
        print("[lab] " + (fmt % args), flush=True)

    def _send(self, code: int, payload, ctype: str = "application/json", extra: dict | None = None):
        if isinstance(payload, (dict, list)):
            body = json.dumps(payload, ensure_ascii=False).encode()
        elif isinstance(payload, bytes):
            body = payload
        else:
            body = str(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _body(self) -> bytes:
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""

    def _json_body(self) -> dict:
        raw = self._body()
        if not raw:
            return {}
        try:
            return json.loads(raw)
        except Exception:
            return {k: v[0] for k, v in urllib.parse.parse_qs(raw.decode(errors="replace")).items()}

    def _sid(self) -> str | None:
        cookie = self.headers.get("Cookie") or ""
        for part in cookie.split(";"):
            k, _, v = part.strip().partition("=")
            if k == "sid":
                return v
        return None

    def _user(self):
        sid = self._sid()
        name = SESSIONS.get(sid or "")
        return USERS.get(name or "")

    def _bearer(self) -> dict | None:
        auth = self.headers.get("Authorization") or ""
        if not auth.lower().startswith("bearer "):
            return None
        return verify_jwt(auth[7:].strip())

    # ------------------------------------------------------------ 路由
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path, qs = parsed.path, urllib.parse.parse_qs(parsed.query)

        if path == "/healthz":
            return self._send(200, {"ok": True, "uptime_s": round(time.time() - started_at, 1),
                                    "users": len(USERS)})

        if path == "/":
            return self._send(200, {"service": "sx-lab-web", "note": "intentionally vulnerable lab",
                                    "endpoints": ["/login", "/api/profile", "/api/token", "/api/admin",
                                                  "/api/me", "/api/coupon/redeem", "/api/order",
                                                  "/api/stock", "/upload", "/uploads/<name>",
                                                  "/api/download", "/api/fetch", "/api/render",
                                                  "/api/deserialize", "/api/deserialize/php",
                                                  "/api/deserialize/java", "/healthz"]})

        # --- 测试钩子：重置靶场状态（券/库存/订单/上传），让断言可重复执行
        if path == "/__reset":
            with LOCK:
                COUPONS.clear()
                ORDERS.clear()
                STOCK.clear()
                STOCK["A1"] = 5
            for name in os.listdir(UPLOAD_DIR) if os.path.isdir(UPLOAD_DIR) else []:
                try:
                    os.remove(os.path.join(UPLOAD_DIR, name))
                except OSError:
                    pass
            return self._send(200, {"ok": True, "reset": True})

        # --- IDOR：只要登录，就能读任意 user_id 的资料（故意不做归属校验）
        if path == "/api/profile":
            me = self._user()
            if not me:
                return self._send(401, {"error": "login required"})
            try:
                uid = int((qs.get("user_id") or [me["id"]])[0])
            except ValueError:
                return self._send(400, {"error": "bad user_id"})
            target = BY_ID.get(uid)
            if not target:
                return self._send(404, {"error": "not found"})
            # FIXME(lab): 故意不做 me["id"] != uid 的判断 —— B04 的靶点
            return self._send(200, {"id": target["id"], "username": target["username"],
                                    "email": target["email"], "api_key": target["api_key"],
                                    "tenant": target["tenant"], "role": target["role"]})

        # --- JWT 保护的接口：alg=none / 弱密钥都能过
        if path == "/api/me":
            claims = self._bearer()
            if not claims:
                return self._send(401, {"error": "invalid token"})
            return self._send(200, {"claims": claims})

        if path == "/api/admin":
            claims = self._bearer()
            if not claims:
                return self._send(401, {"error": "invalid token"})
            if claims.get("role") != "admin":
                return self._send(403, {"error": "admin only"})
            return self._send(200, {"ok": True, "flag_like": "SXLAB{admin_via_forged_jwt}",
                                    "secrets": ["FAKE-ADMIN-0003"]})

        if path == "/api/stock":
            return self._send(200, {"stock": STOCK, "orders": len(ORDERS)})

        # --- SSRF：服务端代取任意 URL（故意不做任何校验）—— B 链 3 靶点
        if path == "/api/fetch":
            url = (qs.get("url") or [""])[0]
            if not url:
                return self._send(400, {"error": "url required"})
            try:
                import urllib.request as _u
                req = _u.Request(url, headers={"User-Agent": "sx-lab-ssrf/1.0"})
                with _u.urlopen(req, timeout=5) as resp:
                    data = resp.read(4096).decode("utf-8", errors="replace")
                    return self._send(200, {"ok": True, "status": resp.status,
                                            "url": url, "body": data})
            except Exception as exc:  # 故意把内部错误暴露出来
                return self._send(200, {"ok": False, "url": url,
                                        "error": f"{type(exc).__name__}: {exc}"})

        # --- 模板注入（SSTI）靶点（故意）：{{expr}} 直接求值，仅允许算术表达式
        # 说明：这是自控靶场的"机制 fixture"，用于验证实现器的 probe/control 三元组，
        # 不是通用模板引擎；真实目标上的 SSTI 由 P5 域包按引擎处理。
        if path == "/api/render":
            tpl = (qs.get("tpl") or [""])[0]
            if not tpl:
                return self._send(400, {"error": "tpl required"})
            import re as _re
            match = _re.fullmatch(r"\{\{\s*([0-9+\-*/%() ]{1,80})\s*\}\}", tpl)
            if not match:
                return self._send(200, {"ok": False, "tpl": tpl, "error": "not a template"})
            try:
                value = eval(match.group(1), {"__builtins__": {}}, {})  # noqa: S307 (自控靶场)
            except Exception as exc:  # noqa: BLE001
                return self._send(200, {"ok": False, "tpl": tpl,
                                        "error": f"{type(exc).__name__}: {exc}"})
            return self._send(200, {"ok": True, "tpl": tpl, "result": value})

        # --- 假的云元数据服务（IMDS v1）：配合 /api/fetch 形成 SSRF → 云凭据链
        if path == "/latest/meta-data/iam/security-credentials/":
            return self._send(200, "lab-role", ctype="text/plain")
        if path == "/latest/meta-data/iam/security-credentials/lab-role":
            return self._send(200, {
                "Code": "Success",
                "Type": "AWS-HMAC",
                "AccessKeyId": "FAKE-AKIA-LAB-0001",
                "SecretAccessKey": "FAKE-SECRET-LAB-0001",
                "Token": "FAKE-SESSION-TOKEN-LAB",
                "Expiration": "2030-01-01T00:00:00Z",
                "instance-id": "i-lab-0001",
            })
        if path == "/latest/meta-data/instance-id":
            return self._send(200, "i-lab-0001", ctype="text/plain")

        # --- LFI：路径直接拼接，不规范化（故意）
        if path == "/api/download":
            name = (qs.get("name") or [""])[0]
            if not name:
                return self._send(400, {"error": "name required"})
            target_path = os.path.join("/srv/lab-files", name)  # FIXME(lab): 未做 ../ 过滤
            try:
                with open(target_path, "rb") as fh:
                    data = fh.read(65536)
            except FileNotFoundError:
                return self._send(404, {"error": "no such file", "tried": target_path})
            except IsADirectoryError:
                return self._send(400, {"error": "is a directory"})
            except PermissionError:
                return self._send(403, {"error": "permission denied"})
            return self._send(200, data, ctype="text/plain; charset=utf-8")

        # --- 上传后的静态访问（故意与可执行目录同源）
        if path.startswith("/uploads/"):
            raw_name = path[len("/uploads/"):]
            safe = os.path.basename(urllib.parse.unquote(raw_name))
            fp = os.path.join(UPLOAD_DIR, safe)
            if not os.path.isfile(fp):
                return self._send(404, {"error": "no such upload"})
            with open(fp, "rb") as fh:
                data = fh.read()
            return self._send(200, data, ctype="application/octet-stream")

        return self._send(404, {"error": "not found", "path": path})

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        # --- 反序列化：base64(pickle) 直接 loads（故意）—— B 链 2 靶点
        if path == "/api/deserialize":
            if os.getenv("LAB_ALLOW_DESER", "1") != "1":
                return self._send(403, {"error": "deser disabled"})
            raw = self._body()
            try:
                import base64 as _b64
                import pickle
                payload = _b64.b64decode(raw or b"")
                # FIXME(lab): 故意直接反序列化不可信数据
                obj = pickle.loads(payload)
                return self._send(200, {"ok": True, "result": str(obj)[:200]})
            except Exception as exc:
                return self._send(200, {"ok": False,
                                        "error": f"{type(exc).__name__}: {exc}"})

        # --- 反序列化"生态扩展"靶点（故意）：只做机制 fixture，校验探针/对照
        # PHP：base64(PHP serialize)，看到 O: 对象即认为命中 unserialize 汇点
        if path == "/api/deserialize/php":
            raw = self._body()
            try:
                import base64 as _b64
                text = _b64.b64decode(raw or b"").decode("utf-8", "replace")
            except Exception as exc:  # noqa: BLE001
                return self._send(200, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
            if text.startswith("O:"):
                return self._send(200, {"ok": True, "executed": "id",
                                        "result": "uid=0(lab) gid=0(lab)",
                                        "marker": "SXLAB_PHP_OBJECT"})
            return self._send(200, {"ok": False, "result": text[:80]})
        # Java：base64(Java serialization magic AC ED 00 05)
        if path == "/api/deserialize/java":
            raw = self._body()
            try:
                import base64 as _b64
                payload = _b64.b64decode(raw or b"")
            except Exception as exc:  # noqa: BLE001
                return self._send(200, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
            if payload.startswith(b"\xac\xed\x00\x05"):
                return self._send(200, {"ok": True, "executed": "id",
                                        "result": "uid=0(lab) gid=0(lab)",
                                        "marker": "SXLAB_JAVA_OBJECT"})
            return self._send(200, {"ok": False, "len": len(payload)})

        if path == "/login":
            data = self._json_body()
            user = USERS.get(str(data.get("username") or ""))
            if not user or user["password"] != str(data.get("password") or ""):
                return self._send(401, {"error": "bad credentials"})
            sid = _b64u(os.urandom(18))
            SESSIONS[sid] = user["username"]
            return self._send(200, {"ok": True, "username": user["username"],
                                    "role": user["role"], "user_id": user["id"]},
                              extra={"Set-Cookie": f"sid={sid}; Path=/; HttpOnly"})

        if path == "/api/token":
            data = self._json_body()
            user = USERS.get(str(data.get("username") or ""))
            if not user or user["password"] != str(data.get("password") or ""):
                return self._send(401, {"error": "bad credentials"})
            token = sign_jwt({"sub": user["username"], "role": user["role"], "uid": user["id"],
                              "exp": int(time.time()) + 3600})
            return self._send(200, {"token": token, "alg": "HS256"})

        # --- 优惠券重复使用：先读后写，无锁（故意）—— B06 靶点
        if path == "/api/coupon/redeem":
            me = self._user()
            if not me:
                return self._send(401, {"error": "login required"})
            data = self._json_body()
            code = str(data.get("code") or "").upper()
            if code != "WELCOME10":
                return self._send(400, {"error": "unknown coupon"})
            used = COUPONS.setdefault(code, set())
            if me["username"] in used:
                return self._send(409, {"error": "already redeemed"})
            time.sleep(0.15)  # 放大竞态窗口（故意）
            used.add(me["username"])
            return self._send(200, {"ok": True, "discount": 10, "user": me["username"]})

        # --- 超卖：检查与扣减非原子（故意）—— B06 靶点
        if path == "/api/order":
            me = self._user()
            if not me:
                return self._send(401, {"error": "login required"})
            data = self._json_body()
            sku = str(data.get("sku") or "A1")
            qty = max(1, int(data.get("qty") or 1))
            available = STOCK.get(sku, 0)
            if available < qty:
                return self._send(409, {"error": "out of stock", "stock": available})
            time.sleep(0.15)  # 放大竞态窗口（故意）
            STOCK[sku] = available - qty
            with LOCK:
                ORDERS.append({"id": len(ORDERS) + 1, "user": me["username"],
                               "sku": sku, "qty": qty})
            return self._send(200, {"ok": True, "order_id": len(ORDERS),
                                    "stock_left": STOCK[sku]})

        # --- 无限制上传：不校验类型/后缀，落盘到可访问目录（故意）
        if path == "/upload":
            me = self._user()
            if not me:
                return self._send(401, {"error": "login required"})
            qs = urllib.parse.parse_qs(parsed.query)
            name = (qs.get("name") or ["payload.txt"])[0]
            name = os.path.basename(name)  # 只防目录穿越，不防类型
            os.makedirs(UPLOAD_DIR, exist_ok=True)
            raw = self._body()
            fp = os.path.join(UPLOAD_DIR, name)
            with open(fp, "wb") as fh:
                fh.write(raw)
            return self._send(200, {"ok": True, "name": name, "bytes": len(raw),
                                    "url": f"/uploads/{name}"})

        return self._send(404, {"error": "not found", "path": path})


def main():
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    os.makedirs("/srv/lab-files", exist_ok=True)
    with open("/srv/lab-files/secret.txt", "w", encoding="utf-8") as fh:
        fh.write("LAB_DB_PASSWORD=FAKE-db-pass-9x8\n")
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"[lab] sx-lab-web listening on :{PORT}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
