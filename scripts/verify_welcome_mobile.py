"""验证移动菜单不透明 + 锚点偏移 + 360px 窄屏。"""
import json
import os
import socket

from playwright.sync_api import sync_playwright

BASE = os.getenv("E2E_BASE_URL", "https://frontend")
OUT = "/app/data"


def run(p, width, height, name):
    ip = socket.gethostbyname("frontend")
    b = p.chromium.launch(headless=True, args=[f"--host-resolver-rules=MAP localhost {ip}"])
    ctx = b.new_context(ignore_https_errors=True, viewport={"width": width, "height": height},
                        device_scale_factor=2, is_mobile=True, has_touch=True)
    page = ctx.new_page()
    page.goto(f"{BASE}/welcome", wait_until="networkidle", timeout=40000)
    res = {"width": width, "scrollWidth": page.evaluate("document.documentElement.scrollWidth")}

    # 菜单
    page.click("button.lp-menu-btn")
    page.wait_for_timeout(700)
    page.screenshot(path=f"{OUT}/{name}-menu.png")
    res["menuBg"] = page.evaluate("getComputedStyle(document.querySelector('#lp-mobile-menu')).backgroundColor")

    # 点「架构」锚点
    page.click("#lp-mobile-menu a[href='#architecture']")
    page.wait_for_timeout(1200)
    rect = page.evaluate("document.querySelector('#architecture').getBoundingClientRect().toJSON()")
    nav_h = page.evaluate("document.querySelector('.lp-nav').getBoundingClientRect().height")
    res["anchorTop"] = round(rect["top"])
    res["navHeight"] = round(nav_h)
    res["anchorVisible"] = rect["top"] >= nav_h - 1
    page.screenshot(path=f"{OUT}/{name}-anchor.png")
    b.close()
    return res


def main():
    out = []
    with sync_playwright() as p:
        out.append(run(p, 390, 844, "v390"))
        out.append(run(p, 360, 740, "v360"))
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
