"""一次性探针：backend paused 期间打开 /tasks，验证 skeleton 可见 + unpause 后恢复为真空态。"""
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(r"D:\projects\AIAS")
ENV = ROOT.parent / "AIAS-docker" / ".env"
FRONTEND = "https://localhost"
UA = "AIAS-P9-Acceptance/1.0 (headless Edge; local fixture)"
SHOT_DIR = ROOT / "docs" / "evidence" / "p9" / "_probe"


def env_value(key: str) -> str:
    for line in ENV.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if line.startswith(f"{key}="):
            return line.split("=", 1)[1].strip()
    return ""


def docker(*args, timeout=120):
    out = subprocess.run(["docker", *args], capture_output=True, text=True,
                         encoding="utf-8", errors="replace", timeout=timeout)
    return out.returncode, (out.stdout or "").strip(), (out.stderr or "").strip()[:200]


def redis_get(key: str) -> str:
    out = subprocess.run(
        ["docker", "exec", "aias-redis", "redis-cli", "-a", env_value("REDIS_PASSWORD"),
         "--no-auth-warning", "GET", key],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
    )
    return (out.stdout or "").strip()


def main():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, ignore_https_errors=True,
                                  locale="zh-CN", user_agent=UA)
        page = ctx.new_page()
        captured = {}

        def on_response(r):
            if r.url.endswith("/api/captcha") and r.ok:
                try:
                    captured["captchaId"] = r.json().get("captchaId", "")
                except Exception:
                    pass

        page.on("response", on_response)
        page.goto(f"{FRONTEND}/login", wait_until="domcontentloaded")
        page.wait_for_selector('img[alt="验证码"]', timeout=30000)
        code = redis_get(f"captcha:{captured['captchaId']}")
        page.fill('input[placeholder="用户名"]', env_value("ADMIN_USERNAME") or "admin")
        page.fill('input[placeholder="密码"]', env_value("ADMIN_PASSWORD"))
        page.fill('input[placeholder="验证码"]', code)
        page.click('button:has-text("登录")')
        page.wait_for_url(lambda u: "/login" not in u, timeout=30000)
        print("logged in:", page.url)

        # 预热：先正常打开 /tasks（缓存 bundle）
        page.goto(f"{FRONTEND}/tasks", wait_until="domcontentloaded", timeout=30000)
        page.wait_for_selector('[data-test="empty-state"]', state="visible", timeout=20000)
        print("baseline empty-state ok")

        api = {}

        def on_tasks(r):
            if r.url.split("?")[0].endswith("/api/v1/tasks") and r.request.method == "GET":
                try:
                    body = r.json()
                except Exception:
                    body = {}
                api.update({"http": r.status, "code": body.get("code"),
                            "total": (body.get("data") or {}).get("total") if isinstance(body.get("data"), dict) else None,
                            "message": body.get("message")})
        page.on("response", on_tasks)

        rc, out, err = docker("pause", "aias-backend")
        paused_at = time.monotonic()
        goto_err = ""
        skeleton = False
        try:
            t = time.monotonic()
            try:
                page.goto(f"{FRONTEND}/tasks", wait_until="domcontentloaded", timeout=30000)
            except Exception as exc:  # noqa: BLE001
                goto_err = f"{type(exc).__name__}: {str(exc)[:120]}"
                print("goto error:", goto_err, "elapsed", round(time.monotonic() - t, 2))
            try:
                page.wait_for_selector('[data-test="task-skeleton"]', state="visible", timeout=8000)
                skeleton = True
            except Exception as exc:  # noqa: BLE001
                print("skeleton wait failed:", str(exc)[:120])
            body_text = page.inner_text("body")[:200]
            print("skeleton:", skeleton, "| body:", body_text.replace("\n", " ")[:160])
            (SHOT_DIR / "probe-loading.png").parent.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(SHOT_DIR / "probe-loading.png"), full_page=True)
        finally:
            elapsed = time.monotonic() - paused_at
            if elapsed < 3.0:
                time.sleep(3.0 - elapsed)
            rc2, out2, err2 = docker("unpause", "aias-backend")
            print("unpause:", rc2, out2, err2, "paused_ms=", int((time.monotonic() - paused_at) * 1000))

        # 恢复：等 skeleton 消失 + 真空态出现
        t = time.monotonic()
        recovered = False
        try:
            page.wait_for_selector('[data-test="task-skeleton"]', state="detached", timeout=60000)
            page.wait_for_selector('[data-test="empty-state"]', state="visible", timeout=60000)
            recovered = True
        except Exception as exc:  # noqa: BLE001
            print("recovery failed:", str(exc)[:160])
        print("recovered:", recovered, "in", round(time.monotonic() - t, 1), "s | api:", api)
        page.screenshot(path=str(SHOT_DIR / "probe-after-unpause.png"), full_page=True)
        ctx.close()
        browser.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
