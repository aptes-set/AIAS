"""/welcome 移动端逐屏截图 + 横向溢出检测。"""
import json
import os
import socket

from playwright.sync_api import sync_playwright

BASE = os.getenv("E2E_BASE_URL", "https://frontend")
OUT = "/app/data"
W, H = 390, 844


def main():
    ip = socket.gethostbyname("frontend")
    result = {"shots": [], "overflow": [], "errors": [], "scrollWidth": None}
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=[f"--host-resolver-rules=MAP localhost {ip}"])
        ctx = browser.new_context(ignore_https_errors=True, viewport={"width": W, "height": H},
                                  device_scale_factor=2, is_mobile=True, has_touch=True)
        page = ctx.new_page()
        page.on("pageerror", lambda e: result["errors"].append(str(e)))
        page.goto(f"{BASE}/welcome", wait_until="networkidle", timeout=40000)

        # 逐屏滚动触发入场动画
        height = page.evaluate("document.body.scrollHeight")
        y = 0
        while y < height:
            page.evaluate(f"window.scrollTo(0,{y})")
            page.wait_for_timeout(120)
            y += 600
            height = page.evaluate("document.body.scrollHeight")
        page.evaluate("window.scrollTo(0,0)")
        page.wait_for_timeout(600)

        result["scrollWidth"] = page.evaluate("({sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth})")

        # 横向溢出元素（只报可见且超宽 >2px 的）
        result["overflow"] = page.evaluate("""
        () => {
          const vw = document.documentElement.clientWidth;
          const out = [];
          for (const el of document.querySelectorAll('body *')) {
            const r = el.getBoundingClientRect();
            if (r.width === 0 || r.height === 0) continue;
            if (r.right > vw + 2 || r.left < -2) {
              out.push({tag: el.tagName.toLowerCase(),
                        cls: (el.className && el.className.toString().slice(0,60)) || '',
                        left: Math.round(r.left), right: Math.round(r.right)});
              if (out.length >= 30) break;
            }
          }
          return out;
        }""")

        total = page.evaluate("document.body.scrollHeight")
        idx = 0
        y = 0
        while y < total and idx < 12:
            page.evaluate(f"window.scrollTo(0,{y})")
            page.wait_for_timeout(350)
            path = f"{OUT}/welcome-m{idx}.png"
            page.screenshot(path=path)
            result["shots"].append(f"m{idx}@y={y}")
            idx += 1
            y += H - 40
        print(json.dumps(result, ensure_ascii=False)[:1500])
        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
