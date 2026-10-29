"""补截 /welcome 移动端底部（FAQ/CTA/Footer）+ 菜单展开。"""
import json
import os
import socket

from playwright.sync_api import sync_playwright

BASE = os.getenv("E2E_BASE_URL", "https://frontend")
OUT = "/app/data"
W, H = 390, 844


def main():
    ip = socket.gethostbyname("frontend")
    info = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=[f"--host-resolver-rules=MAP localhost {ip}"])
        ctx = browser.new_context(ignore_https_errors=True, viewport={"width": W, "height": H},
                                  device_scale_factor=2, is_mobile=True, has_touch=True)
        page = ctx.new_page()
        page.goto(f"{BASE}/welcome", wait_until="networkidle", timeout=40000)
        total = page.evaluate("document.body.scrollHeight")
        info["totalHeight"] = total

        # 滚动到底触发动画
        y = 0
        while y < total:
            page.evaluate(f"window.scrollTo(0,{y})")
            page.wait_for_timeout(80)
            y += 600
            total = page.evaluate("document.body.scrollHeight")

        for i, offset in enumerate((3, 2, 1)):
            page.evaluate(f"window.scrollTo(0,{max(0, total - offset * H)})")
            page.wait_for_timeout(500)
            page.screenshot(path=f"{OUT}/welcome-bottom-{i}.png")

        # 回到顶部并展开移动菜单
        page.evaluate("window.scrollTo(0,0)")
        page.wait_for_timeout(400)
        buttons = page.evaluate("""
        () => Array.from(document.querySelectorAll('header button, nav button, .lp-nav button'))
              .map(b => (b.getAttribute('aria-label') || b.textContent || '').trim().slice(0,30))
        """)
        info["navButtons"] = buttons
        opened = False
        for b in page.query_selector_all("header button, nav button, .lp-nav button"):
            label = (b.get_attribute("aria-label") or b.inner_text() or "").strip()
            if any(k in label for k in ("菜单", "menu", "Menu")) or label == "":
                try:
                    b.click()
                    opened = True
                    break
                except Exception:
                    continue
        page.wait_for_timeout(600)
        page.screenshot(path=f"{OUT}/welcome-menu.png")
        info["menuOpened"] = opened
        info["menuLinks"] = page.evaluate("""
        () => Array.from(document.querySelectorAll('a')).map(a => a.textContent.trim()).filter(t => t && t.length < 12).slice(0, 20)
        """)
        print(json.dumps(info, ensure_ascii=False)[:800])
        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
