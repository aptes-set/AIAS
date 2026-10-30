"""CP-9 · 9.5 浏览器端到端（Playwright + Chromium，容器内运行）。

覆盖：
1) 登录页 → 真实登录（验证码从 Redis 读取真实值，不绕过校验）；
2) AI 渗透工作台三栏（队列 / 事件流 / Finding）；
3) 「分支图」tab（CP-9 · 9.2）与「分支规划」预览（CP-4 API 端到端，无需靶机）。

运行（在 sentinel-ai 容器内，镜像自带 Playwright 1.64 / Chromium / redis-py）：

    docker cp scripts/e2e_frontend.py sentinel-ai:/app/scripts/e2e_frontend.py
    docker exec -w /app -e E2E_PASSWORD='***' sentinel-ai python scripts/e2e_frontend.py

环境变量：
    E2E_BASE_URL  默认 https://frontend（容器网络内的 Nginx）
    E2E_USER      默认 admin
    E2E_PASSWORD  必填（不落库、不写日志）
    E2E_REGISTER  设为 1 时，登录前先尝试注册该账号（验证码同样取 Redis 真值）
    E2E_OUT_DIR   截图目录，默认 /app/data

退出码：0 通过；1 失败；2 环境不满足（跳过）。
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from urllib.parse import urlparse

BASE = os.getenv("E2E_BASE_URL", "https://frontend").rstrip("/")
# 后端 CORS 白名单只放行 https://localhost；浏览器必须以该 Origin 访问，
# 否则登录接口返回 403 Invalid CORS request。容器内用 --host-resolver-rules
# 把 localhost 指到真实前端容器 IP。
BROWSER_BASE = os.getenv("E2E_BROWSER_BASE_URL", "https://localhost").rstrip("/")
USER = os.getenv("E2E_USER", "admin")
PASSWORD = os.getenv("E2E_PASSWORD", "")
REDIS_URL = os.getenv("REDIS_URL", "")
OUT_DIR = os.getenv("E2E_OUT_DIR", "/app/data")

STEPS: list[dict] = []


def step(name: str, ok: bool, detail: str = "") -> None:
    STEPS.append({"step": name, "ok": bool(ok), "detail": detail})
    print(json.dumps({"step": name, "ok": bool(ok), "detail": detail}, ensure_ascii=False))


def captcha_from_redis(captcha_id: str) -> str | None:
    import redis

    parsed = urlparse(REDIS_URL)
    client = redis.Redis(
        host=parsed.hostname or "redis",
        port=parsed.port or 6379,
        password=parsed.password or None,
        db=0,  # backend 的 captcha 存在 db0；AI 中台的业务缓存是 db1
        socket_timeout=3,
    )
    raw = client.get(f"captcha:{captcha_id}")
    return raw.decode() if raw else None


def wait_captcha(page, holder: dict, timeout_s: float = 15.0) -> str | None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        cid = holder.get("captchaId")
        if cid:
            code = captcha_from_redis(cid)
            if code:
                return code
        page.wait_for_timeout(200)
    return None


def api_captcha_code() -> tuple[str, str]:
    """直接调后端 /api/captcha + Redis 取真实验证码（用于注册账号）。"""
    import httpx

    with httpx.Client(verify=False, timeout=15) as client:
        resp = client.get(f"{BASE}/api/captcha")
        resp.raise_for_status()
        data = resp.json()
    cid = data.get("captchaId") or ""
    code = captcha_from_redis(cid) or ""
    return cid, code


def register_via_api(user: str, password: str) -> tuple[bool, str]:
    import httpx

    cid, code = api_captcha_code()
    if not cid or not code:
        return False, "无法获取注册验证码"
    with httpx.Client(verify=False, timeout=20) as client:
        resp = client.post(f"{BASE}/api/auth/register", json={
            "username": user, "password": password,
            "captchaId": cid, "captchaCode": code,
        })
    try:
        body = resp.json()
    except Exception:  # noqa: BLE001
        return False, f"注册响应非 JSON: {resp.text[:120]}"
    msg = str(body.get("message") or "")
    if body.get("code") == 200 or "存在" in msg:
        return True, msg or "registered"
    return False, f"code={body.get('code')} {msg}"


def main() -> int:
    if not PASSWORD:
        step("env", False, "缺少 E2E_PASSWORD（不把密码写进仓库）")
        return 2
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:  # noqa: BLE001
        step("env", False, f"playwright 不可用: {exc}")
        return 2

    os.makedirs(OUT_DIR, exist_ok=True)
    shot = lambda name: os.path.join(OUT_DIR, f"e2e-{name}.png")  # noqa: E731

    if os.getenv("E2E_REGISTER") == "1":
        ok, detail = register_via_api(USER, PASSWORD)
        step("register", ok, detail)
        if not ok:
            return 1

    with sync_playwright() as p:
        import socket

        args = ["--no-sandbox", "--disable-dev-shm-usage"]
        try:
            frontend_ip = socket.gethostbyname("frontend")
            args.append(f"--host-resolver-rules=MAP localhost {frontend_ip}")
        except Exception:  # noqa: BLE001
            pass
        browser = p.chromium.launch(headless=True, args=args)
        context = browser.new_context(ignore_https_errors=True, viewport={"width": 1440, "height": 900})
        page = context.new_page()
        console_errors: list[str] = []
        page.on("pageerror", lambda exc: console_errors.append(str(exc)))

        holder: dict = {}
        login_holder: dict = {}

        def on_response(resp):
            if "/api/captcha" in resp.url and resp.request.method == "GET":
                try:
                    holder.update(resp.json())
                except Exception:  # noqa: BLE001
                    pass
            if "/api/auth/login" in resp.url and resp.request.method == "POST":
                try:
                    body = resp.json()
                    login_holder.update({
                        "status": resp.status,
                        "code": body.get("code"),
                        "message": body.get("message"),
                    })
                except Exception:  # noqa: BLE001
                    login_holder.update({"status": resp.status})

        page.on("response", on_response)

        try:
            # 1) 登录页
            page.goto(f"{BROWSER_BASE}/login", wait_until="domcontentloaded", timeout=30000)
            page.wait_for_selector("input[placeholder='用户名']", timeout=20000)
            step("login_page", True, page.title())

            # 2) 真实登录（验证码取真实值）
            page.fill("input[placeholder='用户名']", USER)
            page.fill("input[placeholder='密码']", PASSWORD)
            code = wait_captcha(page, holder)
            if not code:
                step("captcha", False, "无法从 Redis 读取验证码")
                page.screenshot(path=shot("login-fail"))
                return 1
            page.fill("input[placeholder='验证码']", code)
            page.click("button:has-text('登录')")
            page.wait_for_url(lambda url: "/login" not in url, timeout=25000)
            step("login", True, page.url)
            page.evaluate("localStorage.setItem('view_mode','expert')")
            page.reload(wait_until="networkidle")
            page.wait_for_timeout(800)
            for _path, _name in (("/queue", "queue"), ("/strategy", "strategy")):
                page.goto(f"{BROWSER_BASE}{_path}", wait_until="networkidle", timeout=30000)
                page.wait_for_timeout(1800)
                page.screenshot(path=f"/app/data/cp9-{_name}.png", full_page=True)

            # 3) 三栏工作台
            page.goto(f"{BROWSER_BASE}/ai-pentest", wait_until="domcontentloaded", timeout=30000)
            page.wait_for_selector("text=任务队列", timeout=20000)
            cols = {
                "queue": page.locator(".cols .queue").count(),
                "events": page.locator(".cols .events").count(),
                "findings": page.locator(".cols .findings").count(),
            }
            step("workspace_columns", all(v == 1 for v in cols.values()), json.dumps(cols))

            # 4) 分支图 tab
            page.click("button:has-text('分支图')")
            page.wait_for_timeout(600)
            active = page.locator(".tabs button.active").inner_text()
            step("dag_tab", active.strip() == "分支图", f"active={active.strip()}")
            page.screenshot(path=shot("workspace-dag"))

            # 5) 分支规划预览（无需靶机，纯本地规划 + 真实 API 链路）
            page.click("button:has-text('分支规划')")
            page.wait_for_selector(".plan-form", timeout=10000)
            page.fill(".el-dialog textarea", "GET http://t/api/orders/1001 越权读取订单")
            page.click(".plan-form button:has-text('生成')")
            page.wait_for_selector(".plan-branch", timeout=15000)
            meta = page.locator(".plan-meta").first.inner_text()
            branches = page.locator(".plan-branch").count()
            step("plan_preview", branches >= 1 and "idor" in meta.lower(), f"{meta.strip()} | branches={branches}")
            page.screenshot(path=shot("plan-preview"))

            if console_errors:
                step("console", False, "; ".join(console_errors[:3]))
            else:
                step("console", True, "无未捕获前端异常")

        except Exception as exc:  # noqa: BLE001
            step("exception", False, f"{type(exc).__name__}: {exc}")
            if login_holder and (login_holder.get("status") != 200 or login_holder.get("code") != 200):
                step("login_response", False, json.dumps(login_holder, ensure_ascii=False))
            try:
                page.screenshot(path=shot("failure"))
                step("failure_url", True, page.url)
            except Exception:  # noqa: BLE001
                pass
            return 1
        finally:
            context.close()
            browser.close()

    failed = [s for s in STEPS if not s["ok"]]
    print(json.dumps({"ok": not failed, "steps": STEPS}, ensure_ascii=False))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
