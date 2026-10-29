"""截图 /welcome（滚动触发入场动画后再截整页）。"""
import json
import os
import socket

from playwright.sync_api import sync_playwright

BASE = os.getenv("E2E_BASE_URL", "https://frontend")
OUT = "/app/data"


def main():
    ip = socket.gethostbyname("frontend")
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=[f"--host-resolver-rules=MAP localhost {ip}"])
        ctx = browser.new_context(ignore_https_errors=True, viewport={"width": 1440, "height": 900},
                                  reduced_motion="reduce")
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(f"{BASE}/welcome", wait_until="networkidle", timeout=40000)

        # 逐屏滚动，触发 IntersectionObserver
        height = page.evaluate("document.body.scrollHeight")
        y = 0
        while y < height:
            page.evaluate(f"window.scrollTo(0, {y})")
            page.wait_for_timeout(120)
            y += 700
            height = page.evaluate("document.body.scrollHeight")
        page.evaluate("window.scrollTo(0, 0)")
        page.wait_for_timeout(600)

        page.screenshot(path=f"{OUT}/welcome-1440.png", full_page=True)
        page.set_viewport_size({"width": 390, "height": 844})
        page.wait_for_timeout(800)
        page.screenshot(path=f"{OUT}/welcome-mobile.png", full_page=True)
        print(json.dumps({"ok": True, "errors": errors[:3]}, ensure_ascii=False))
        browser.close()
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
