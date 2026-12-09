"""P9 前端收口验收（真栈 + Playwright headless）。

覆盖：
  P9-01  L4  全页面视觉走查：桌面 1440x900 + 窄屏 390x844，含空/错/载态断言、
             waiting_user 可 resume、报告抽屉/纸张阅读器、窄屏横向溢出 = 0
  P9-02  L3  旧路由 redirect（/orchestrator /dag /queue /pentest /agent/* ...）
  P9-03  L2  乱码文案清零（node frontend/scripts/scan-mojibake.mjs，含自检）
  P9-04  L4  **负向**：旧页面源码/旧 API 调用不存在（先证明检测器会拒植入的旧面样例）
  P9-05  L5  manual：人眼视觉签字（脚本只打印 PENDING-HUMAN）

用法：
  python scripts/e2e/verify_p9_ui.py                 # 全部
  python scripts/e2e/verify_p9_ui.py --only P9-01
  python scripts/e2e/verify_p9_ui.py --only P9-02 --no-shots

证据：
  docs/evidence/p9/<timestamp>/*.png + summary.json

约束：
  - 输出只用 ASCII 片段（matrix 的 expect.contains 走 Windows PS 5.1 控制台）；
  - 不写业务库：需要"有数据/错误/等待"的断言一律用 Playwright route 拦截，
    证据 JSON 里 marked shim=true，不产生 task/task_* 残留（G-06）。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import ssl
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIR = ROOT / "frontend"
ENV_FILE = ROOT.parent / "AIAS-docker" / ".env"
FRONTEND = os.getenv("AIAS_FRONTEND", "https://localhost")
BACKEND = os.getenv("AIAS_BACKEND", "http://127.0.0.1:18082")
STAMP = os.getenv("P9_STAMP") or datetime.now().strftime("%Y%m%d_%H%M%S")
EVID = ROOT / "docs" / "evidence" / "p9" / STAMP

RESULTS: list[dict[str, Any]] = []
SHOTS: list[str] = []
PAGE_ERRORS: list[str] = []

DESKTOP = {"width": 1440, "height": 900}
NARROW = {"width": 390, "height": 844}

# 验收浏览器 UA。
# 背景（2026-12-09 实测）：user_account.device_code 在库里仍是 VARCHAR(128)（V23 声明 512），
# 后端把 User-Agent 直接写库并按 512 截断，真实 Edge UA 约 135 字符 -> UPDATE 抛
# Data truncation -> 登录 HTTP 500。这属于 DB 漂移（非本阶段写域），验收用短 UA 规避，
# 真实 UA 的登录失败在 main() 里作为 observation 记录，不掩盖、不静默。
SHORT_UA = "AIAS-P9-Acceptance/1.0 (headless Edge; local fixture)"
OBSERVATIONS: list[dict[str, Any]] = []


# --------------------------------------------------------------------------- utils
def env_value(key: str, default: str = "") -> str:
    if os.getenv(key):
        return os.environ[key]
    if ENV_FILE.is_file():
        for line in ENV_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if line.startswith(f"{key}="):
                return line.split("=", 1)[1].strip()
    return default


def redis_get(key: str) -> str:
    out = subprocess.run(
        ["docker", "exec", "aias-redis", "redis-cli", "-a",
         env_value("REDIS_PASSWORD"), "--no-auth-warning", "GET", key],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
    )
    return (out.stdout or "").strip()


def http_status(url: str) -> int:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    req = urllib.request.Request(url, headers={"User-Agent": "aias-p9-verify"})
    try:
        with urllib.request.urlopen(req, timeout=20, context=ctx) as resp:
            return int(resp.status)
    except urllib.error.HTTPError as exc:  # type: ignore[attr-defined]
        return int(exc.code)
    except Exception:
        return 0


def record(item_id: str, name: str, ok: bool, detail: Any = None) -> bool:
    RESULTS.append({"id": item_id, "check": name, "ok": bool(ok), "detail": detail})
    state = "PASS" if ok else "FAIL"
    suffix = "" if detail is None else f" -> {json.dumps(detail, ensure_ascii=True)[:300]}"
    print(f"[{state}] {item_id} {name}{suffix}")
    return ok


def shot(page, name: str) -> str:
    EVID.mkdir(parents=True, exist_ok=True)
    path = EVID / f"{name}.png"
    page.screenshot(path=str(path), full_page=True)
    SHOTS.append(path.name)
    return path.name


def overflow(page) -> dict[str, int]:
    return page.evaluate(
        "() => ({ scroll: document.scrollingElement ? document.scrollingElement.scrollWidth : 0,"
        " inner: window.innerWidth })"
    )


def settle(page, ms: int = 400) -> None:
    page.wait_for_timeout(ms)


# --------------------------------------------------------------------------- login
def login(context, username: str, password: str) -> None:
    page = context.new_page()
    captured: dict[str, str] = {}

    def on_response(response):
        if response.url.endswith("/api/captcha") and response.ok:
            try:
                captured["captchaId"] = response.json().get("captchaId", "")
            except Exception:
                pass

    page.on("response", on_response)
    page.goto(f"{FRONTEND}/login", wait_until="domcontentloaded")
    page.wait_for_selector('img[alt="验证码"]', timeout=30000)
    captcha_id = captured.get("captchaId", "")
    if not captcha_id:
        raise RuntimeError("captchaId not captured")
    code = redis_get(f"captcha:{captcha_id}")
    page.fill('input[placeholder="用户名"]', username)
    page.fill('input[placeholder="密码"]', password)
    page.fill('input[placeholder="验证码"]', code)
    page.click('button:has-text("登录")')
    page.wait_for_url(lambda url: "/login" not in url, timeout=30000)
    page.close()


# --------------------------------------------------------------------------- P9-01
GUEST_PAGES: list[tuple[str, str, str]] = [
    # 未登录可见（guest context 走查，避免 /login 被登录态重定向到 /）
    ("01-welcome", "/welcome", ".welcome"),
    ("02-login", "/login", ".login-page"),
    ("19-notfound", "/p9-no-such-page", ".nf-card"),
]

AUTH_PAGES: list[tuple[str, str, str]] = [
    ("03-overview", "/", ".page-head"),
    ("04-tasks", "/tasks", ".page-head"),
    ("05-ai-scan", "/ai-scan", ".page-head"),
    ("06-auth-lab", "/auth-lab", ".page-head"),
    ("07-assets", "/assets", ".page-head"),
    ("08-findings", "/findings", ".page-head"),
    ("09-scans", "/scans", ".page-head"),
    ("10-scan-new", "/scans/new", ".page-head"),
    ("11-vulns", "/vulns", ".page-head"),
    ("12-reports", "/reports", ".page-head"),
    ("13-monitor", "/monitor", ".page-head"),
    ("14-logs", "/admin/logs", ".page-head"),
    ("15-settings", "/settings", ".page-head"),
    ("16-settings-ai", "/settings/ai", ".page-head"),
    ("17-settings-account", "/settings/account", ".page-head"),
    ("18-settings-access", "/settings/access", ".page-head"),
]


def walk_pages(page, specs, no_shots: bool, silent_missing: bool = False) -> bool:
    """逐页走查：桌面 1440x900 + 窄屏 390x844，断言可见锚点 + 无横向溢出 + 截图。"""
    ok = True
    for slug, path, anchor in specs:
        try:
            page.set_viewport_size(DESKTOP)
            page.goto(f"{FRONTEND}{path}", wait_until="domcontentloaded", timeout=30000)
            page.wait_for_selector(anchor, state="visible", timeout=20000)
            settle(page)
            box = overflow(page)
            if not no_shots:
                shot(page, f"desktop-{slug}")
            ok &= record("P9-01", f"desktop {slug} renders", box["scroll"] <= box["inner"] + 1,
                         {"path": path, "scrollWidth": box["scroll"], "innerWidth": box["inner"]})

            page.set_viewport_size(NARROW)
            page.goto(f"{FRONTEND}{path}", wait_until="domcontentloaded", timeout=30000)
            page.wait_for_selector(anchor, state="visible", timeout=20000)
            settle(page)
            box = overflow(page)
            if not no_shots:
                shot(page, f"narrow-{slug}")
            ok &= record("P9-01", f"narrow {slug} no horizontal overflow",
                         box["scroll"] <= box["inner"] + 1,
                         {"path": path, "scrollWidth": box["scroll"], "innerWidth": box["inner"]})
        except Exception as exc:  # noqa: BLE001
            if silent_missing:
                print(f"[SKIP] P9-01 page {slug} unavailable -> {str(exc)[:120]}")
                continue
            current = ""
            try:
                current = page.evaluate("() => window.location.pathname") + " | " + page.inner_text("body")[:160]
            except Exception:
                current = "<page unavailable>"
            ok &= record("P9-01", f"page {slug} failed", False,
                         {"path": path, "error": str(exc)[:200], "at": current})
    return ok


def page_scan_task_id(page) -> str:
    """用已登录的浏览器会话取一个真实扫描任务 id（只读 GET，不写库）。

    注意：不能再用一次 HTTP 登录去拿 token —— 后端按用户轮换 refresh token，
    二次登录会让浏览器里那份 refresh token 失效，后续新标签页会被路由守卫送回 /welcome。
    """
    try:
        return str(page.evaluate(
            """async () => {
                const token = sessionStorage.getItem('access_token')
                    || localStorage.getItem('access_token') || ''
                const resp = await fetch('/api/scan-tasks?pageNum=1&pageSize=1', {
                    headers: token ? { Authorization: 'Bearer ' + token } : {}
                })
                const body = await resp.json()
                const records = (body && body.data && body.data.records) || []
                return records.length ? String(records[0].id) : ''
            }"""
        ) or "")
    except Exception:
        return ""


def probe_real_ua_login(browser) -> None:
    """用真实 Edge UA 试一次产品登录，只记录结果（observation），不参与 P9 判定。

    见 SHORT_UA 注释：device_code 列宽漂移会让真实 UA 登录 500，这是 DB 侧缺陷，
    必须在交付说明里可见，不能因为验收用短 UA 就消失。
    """
    ctx = browser.new_context(viewport=DESKTOP, ignore_https_errors=True, locale="zh-CN")
    page = ctx.new_page()
    captured: dict[str, str] = {}

    def on_response(response):
        if response.url.endswith("/api/captcha") and response.ok:
            try:
                captured["captchaId"] = response.json().get("captchaId", "")
            except Exception:
                pass

    page.on("response", on_response)
    try:
        page.goto(f"{FRONTEND}/login", wait_until="domcontentloaded", timeout=30000)
        page.wait_for_selector('img[alt="验证码"]', timeout=20000)
        code = redis_get(f"captcha:{captured.get('captchaId', '')}")
        page.fill('input[placeholder="用户名"]', env_value("ADMIN_USERNAME", "admin"))
        page.fill('input[placeholder="密码"]', env_value("ADMIN_PASSWORD"))
        page.fill('input[placeholder="验证码"]', code)
        with page.expect_response(lambda r: "/api/auth/login" in r.url, timeout=20000) as info:
            page.click('button:has-text("登录")')
        resp = info.value
        body = ""
        try:
            body = json.dumps(resp.json())[:200]
        except Exception:
            body = (resp.text() or "")[:200]
        OBSERVATIONS.append({
            "kind": "real_ua_login",
            "user_agent": page.evaluate("() => navigator.userAgent"),
            "http": resp.status,
            "body": body,
            "note": "DB drift: user_account.device_code is VARCHAR(128) while V23 declares 512",
        })
    except Exception as exc:  # noqa: BLE001
        OBSERVATIONS.append({"kind": "real_ua_login", "error": str(exc)[:200]})
    finally:
        ctx.close()


def p9_01(browser, no_shots: bool) -> bool:
    ok = True

    # 1) 访客页（无 token）
    guest = browser.new_context(viewport=DESKTOP, ignore_https_errors=True, locale="zh-CN",
                                user_agent=SHORT_UA)
    guest_page = guest.new_page()
    guest_page.on("pageerror", lambda exc: PAGE_ERRORS.append(f"guest: {exc}"))
    ok &= walk_pages(guest_page, GUEST_PAGES, no_shots)
    guest.close()

    # 2) 登录后逐页
    context = browser.new_context(
        viewport=DESKTOP, ignore_https_errors=True, locale="zh-CN", device_scale_factor=1,
        user_agent=SHORT_UA
    )
    login(context, env_value("ADMIN_USERNAME", "admin"), env_value("ADMIN_PASSWORD"))
    page = context.new_page()
    page.on("pageerror", lambda exc: PAGE_ERRORS.append(str(exc)))

    bad_assets: list[str] = []

    def on_response(response):
        if response.status >= 400 and re.search(r"\.(js|css|png|svg|woff2?|ico)(\?|$)", response.url):
            bad_assets.append(f"{response.status} {response.url}")

    page.on("response", on_response)
    page.goto(f"{FRONTEND}/tasks", wait_until="domcontentloaded", timeout=30000)
    page.wait_for_selector(".page-head", state="visible", timeout=20000)

    scan_id = page_scan_task_id(page)
    auth_specs = list(AUTH_PAGES)
    if scan_id:
        auth_specs.append(("10b-scan-detail", f"/scans/{scan_id}", ".page-head"))
    ok &= walk_pages(page, auth_specs, no_shots, silent_missing=not scan_id)

    # --- 载态 / 空态 / 错态（shim，不写库）-------------------------------------
    TASKS_EMPTY = {"code": 200, "data": {"items": [], "total": 0, "page": 1, "size": 20}}
    page.set_viewport_size(DESKTOP)

    def route_delay(route, request):
        time.sleep(2.2)
        route.fulfill(status=200, content_type="application/json", body=json.dumps(TASKS_EMPTY))

    try:
        page.route("**/api/v1/tasks*", route_delay)
        page.goto(f"{FRONTEND}/tasks", wait_until="domcontentloaded", timeout=30000)
        page.wait_for_selector('[data-test="task-skeleton"]', state="visible", timeout=8000)
        if not no_shots:
            shot(page, "state-tasks-loading")
        ok &= record("P9-01", "tasks loading skeleton visible", True, {"shim": True, "delay_ms": 2200})
        page.unroute("**/api/v1/tasks*")
    except Exception as exc:  # noqa: BLE001
        ok &= record("P9-01", "tasks loading skeleton visible", False, {"error": str(exc)[:200]})
        try:
            page.unroute("**/api/v1/tasks*")
        except Exception:
            pass

    try:
        page.route("**/api/v1/tasks*",
                   lambda route, request: route.fulfill(status=200, content_type="application/json",
                                                        body=json.dumps(TASKS_EMPTY)))
        page.goto(f"{FRONTEND}/tasks", wait_until="domcontentloaded", timeout=30000)
        page.wait_for_selector('[data-test="empty-state"]', state="visible", timeout=15000)
        if not no_shots:
            shot(page, "state-tasks-empty")
        ok &= record("P9-01", "tasks empty state visible", True, {"shim": True})
        page.unroute("**/api/v1/tasks*")
    except Exception as exc:  # noqa: BLE001
        ok &= record("P9-01", "tasks empty state visible", False, {"error": str(exc)[:200]})
        try:
            page.unroute("**/api/v1/tasks*")
        except Exception:
            pass

    try:
        page.route("**/api/v1/tasks*",
                   lambda route, request: route.fulfill(status=500, content_type="application/json",
                                                        body=json.dumps({"code": 500, "message": "P9 shim failure"})))
        page.goto(f"{FRONTEND}/tasks", wait_until="domcontentloaded", timeout=30000)
        page.wait_for_selector('[data-test="task-error"]', state="visible", timeout=15000)
        page.wait_for_timeout(3200)  # 等 toast 淡出，截图只看页面内错误态
        if not no_shots:
            shot(page, "state-tasks-error")
        ok &= record("P9-01", "tasks error state visible", True, {"shim": True, "http": 500})
        page.unroute("**/api/v1/tasks*")
    except Exception as exc:  # noqa: BLE001
        ok &= record("P9-01", "tasks error state visible", False, {"error": str(exc)[:200]})
        try:
            page.unroute("**/api/v1/tasks*")
        except Exception:
            pass

    REPORTS_EMPTY = {"code": 200, "data": {"records": [], "total": 0}}
    try:
        page.route("**/api/reports**",
                   lambda route, request: route.fulfill(status=200, content_type="application/json",
                                                        body=json.dumps(REPORTS_EMPTY)))
        page.goto(f"{FRONTEND}/reports", wait_until="domcontentloaded", timeout=30000)
        page.wait_for_selector('[data-test="report-empty"]', state="visible", timeout=15000)
        if not no_shots:
            shot(page, "state-reports-empty")
        ok &= record("P9-01", "reports empty state visible", True, {"shim": True})
        page.unroute("**/api/reports**")
    except Exception as exc:  # noqa: BLE001
        ok &= record("P9-01", "reports empty state visible", False, {"error": str(exc)[:200]})
        try:
            page.unroute("**/api/reports**")
        except Exception:
            pass

    try:
        page.route("**/api/reports**",
                   lambda route, request: route.fulfill(status=500, content_type="application/json",
                                                        body=json.dumps({"code": 500, "message": "P9 shim failure"})))
        page.goto(f"{FRONTEND}/reports", wait_until="domcontentloaded", timeout=30000)
        page.wait_for_selector('[data-test="report-error"]', state="visible", timeout=15000)
        page.wait_for_timeout(3200)
        if not no_shots:
            shot(page, "state-reports-error")
        ok &= record("P9-01", "reports error state visible", True, {"shim": True, "http": 500})
        page.unroute("**/api/reports**")
    except Exception as exc:  # noqa: BLE001
        ok &= record("P9-01", "reports error state visible", False, {"error": str(exc)[:200]})
        try:
            page.unroute("**/api/reports**")
        except Exception:
            pass

    # --- 真实报告阅读器（真实数据，非 shim）---------------------------------
    try:
        page.set_viewport_size(DESKTOP)
        page.goto(f"{FRONTEND}/reports", wait_until="domcontentloaded", timeout=30000)
        page.wait_for_selector("tbody tr", state="visible", timeout=20000)
        page.locator("tbody tr").first.click()
        page.wait_for_selector('[data-test="report-frame"]', state="visible", timeout=20000)
        settle(page, 600)
        srcdoc_len = page.evaluate(
            "() => (document.querySelector('[data-test=\"report-frame\"]')?.getAttribute('srcdoc') || '').length"
        )
        if not no_shots:
            shot(page, "report-drawer-desktop")
        ok &= record("P9-01", "report drawer renders paper reader", srcdoc_len > 200,
                     {"srcdoc_len": srcdoc_len, "shim": False})

        page.set_viewport_size(NARROW)
        settle(page, 400)
        drawer_w = page.evaluate(
            "() => { const el = document.querySelector('.el-drawer');"
            " return el ? Math.round(el.getBoundingClientRect().width) : -1; }"
        )
        box = overflow(page)
        if not no_shots:
            shot(page, "report-drawer-narrow")
        ok &= record("P9-01", "report drawer fits narrow viewport",
                     0 < drawer_w <= NARROW["width"] + 1,
                     {"drawer_width": drawer_w, "viewport": NARROW["width"]})
        ok &= record("P9-01", "report drawer narrow no horizontal overflow",
                     box["scroll"] <= box["inner"] + 1, box)
        page.keyboard.press("Escape")
        settle(page, 300)
    except Exception as exc:  # noqa: BLE001
        ok &= record("P9-01", "report drawer renders paper reader", False, {"error": str(exc)[:220]})

    # --- 任务详情：waiting_user resume + 树/frontier/决策/证据/报告 -----------
    ok &= task_detail_states(page, no_shots)

    if PAGE_ERRORS:
        ok &= record("P9-01", "no uncaught page errors", False, {"errors": PAGE_ERRORS[:5]})
    else:
        ok &= record("P9-01", "no uncaught page errors", True, {})

    ok &= record("P9-01", "no 404 static assets", len(bad_assets) == 0, {"bad": bad_assets[:5]})
    context.close()
    print(f"P9-01 routes={len(GUEST_PAGES) + len(AUTH_PAGES)} screenshots={len(SHOTS)}")
    return ok


WAIT_TASK = {
    "taskId": "p9-wait-1",
    "target": "https://p9-fixture.local/login",
    "mode": "auto",
    "state": "waiting_user",
    "scope": {"allow_hosts": ["p9-fixture.local"]},
    "treeVersion": 3,
    "reportKind": "final",
    "findingCount": 1,
    "createdAt": "2026-12-09T10:00:00",
    "updatedAt": "2026-12-09T10:05:00",
}

WAIT_TREE = {
    "hypotheses": [
        {"id": "h1", "parent_id": "", "dimension": "authz", "claim": "普通用户可越权读取他人订单",
         "status": "open", "confidence": 0.72, "impact": 0.85, "cost": 0.2,
         "evidence_ids": ["e1"], "failure_count": 0},
        {"id": "h2", "parent_id": "h1", "dimension": "business", "claim": "下单接口缺少幂等",
         "status": "verifying", "confidence": 0.5, "impact": 0.7, "cost": 0.4,
         "evidence_ids": [], "failure_count": 1},
        {"id": "h3", "parent_id": "h1", "dimension": "authz", "claim": "越权读取他人订单（IDOR）",
         "status": "verified", "confidence": 0.9, "impact": 0.85, "cost": 0.2,
         "evidence_ids": ["e1"], "failure_count": 0},
    ],
    "edges": [{"from": "h1", "to": "h2"}],
    "attempts": [
        {"id": "a1", "hypothesis_id": "h1", "tool": "http_request", "status": "success",
         "created_at": "2026-12-09T10:02:00"},
        {"id": "a2", "hypothesis_id": "h2", "tool": "http_request", "status": "failed",
         "created_at": "2026-12-09T10:03:00"},
    ],
}

WAIT_FRONTIER = [
    {"id": "h1", "claim": "普通用户可越权读取他人订单", "dimension": "authz", "status": "open",
     "score": 0.732, "confidence": 0.72, "impact": 0.85, "cost": 0.2, "evidence_ids": ["e1"],
     "rank_reason": "confidence=0.72 impact=0.85 cost=0.20 freshness=1.00"},
    {"id": "h2", "claim": "下单接口缺少幂等", "dimension": "business", "status": "verifying",
     "score": 0.416, "confidence": 0.5, "impact": 0.7, "cost": 0.4, "evidence_ids": [],
     "rank_reason": "confidence=0.50 impact=0.70 cost=0.40 freshness=1.00"},
]

WAIT_ATTACK = {
    "candidate": [{"id": "h2", "claim": "下单接口缺少幂等", "status": "candidate", "evidence_ids": []}],
    "confirmed": [{"id": "h3", "claim": "越权读取他人订单（IDOR）", "status": "confirmed",
                   "evidence_ids": ["e1"], "confidence": 0.9}],
    "dead": [],
    "edges": [{"from": "h2", "to": "h3", "status": "confirmed", "evidence": 1}],
}

WAIT_EVIDENCE = [
    {"id": "e1", "type": "http_exchange", "source": "GET /api/orders/1002",
     "summary": "用户 A 的会话读取到用户 B 的订单 JSON"},
]

WAIT_REPORT = {
    "reportId": "r1", "taskId": "p9-wait-1", "kind": "final",
    "markdown": "# 结论\n\n存在 IDOR（越权读取他人订单），已附证据 e1。\n\n## 建议\n\n按订单归属校验。",
}

WAIT_TIMELINE = [
    {"type": "state_changed", "createdAt": "2026-12-09T10:00:00", "summary": "created -> running"},
    {"type": "waiting_user", "createdAt": "2026-12-09T10:05:00", "summary": "等待人工补充信息"},
]


def task_detail_states(page, no_shots: bool) -> bool:
    ok = True
    state: dict[str, Any] = {"resume_posts": 0, "resume_body": None}

    def handler(route, request):
        url = request.url
        path = url.split("?")[0]
        method = request.method
        if method == "POST" and path.endswith("/resume"):
            state["resume_posts"] += 1
            try:
                state["resume_body"] = json.loads(request.post_data or "{}")
            except Exception:
                state["resume_body"] = request.post_data
            body = {"code": 200, "data": {**WAIT_TASK, "state": "running"}}
            route.fulfill(status=200, content_type="application/json", body=json.dumps(body))
            return
        if "/events/stream" in path:
            route.fulfill(
                status=200,
                content_type="text/event-stream",
                body='event: done\ndata: {"type":"done","state":"waiting_user"}\n\n',
            )
            return
        payloads = {
            "/tree": WAIT_TREE,
            "/frontier": WAIT_FRONTIER,
            "/attack-chain": WAIT_ATTACK,
            "/evidence": WAIT_EVIDENCE,
            "/report": WAIT_REPORT,
            "/timeline": WAIT_TIMELINE,
            "/events": {"events": [], "nextSince": 1, "total": 0, "state": "waiting_user"},
        }
        for suffix, payload in payloads.items():
            if path.endswith(suffix):
                route.fulfill(status=200, content_type="application/json",
                              body=json.dumps({"code": 200, "data": payload}))
                return
        if path.endswith("/p9-wait-1"):
            route.fulfill(status=200, content_type="application/json",
                          body=json.dumps({"code": 200, "data": WAIT_TASK}))
            return
        route.fulfill(status=200, content_type="application/json",
                      body=json.dumps({"code": 200, "data": None}))

    page.route("**/api/v1/tasks/p9-wait-1**", handler)
    try:
        page.set_viewport_size(DESKTOP)
        page.goto(f"{FRONTEND}/tasks/p9-wait-1", wait_until="domcontentloaded", timeout=30000)
        page.wait_for_selector('[data-test="waiting-panel"]', state="visible", timeout=20000)
        settle(page, 400)
        if not no_shots:
            shot(page, "task-detail-waiting-desktop")
        ok &= record("P9-01", "waiting_user panel visible", True, {"shim": True, "state": "waiting_user"})

        page.set_viewport_size(NARROW)
        settle(page, 300)
        box = overflow(page)
        if not no_shots:
            shot(page, "task-detail-waiting-narrow")
        ok &= record("P9-01", "waiting panel narrow no horizontal overflow",
                     box["scroll"] <= box["inner"] + 1, box)

        resume_button = page.locator('[data-test="waiting-panel"] button:has-text("继续任务")')
        visible = resume_button.count() > 0
        if visible:
            resume_button.first.click()
            settle(page, 800)
        ok &= record("P9-01", "waiting_user resume posts to /resume",
                     visible and state["resume_posts"] == 1,
                     {"button": visible, "posts": state["resume_posts"], "body": state["resume_body"]})

        # 树 / frontier / 决策（attempt）/ 证据 / 报告
        page.set_viewport_size(DESKTOP)
        page.goto(f"{FRONTEND}/tasks/p9-wait-1", wait_until="domcontentloaded", timeout=30000)
        page.wait_for_selector('[data-test="task-facts"]', state="visible", timeout=20000)
        for tab_text, anchor, slug in (
            ("树", '[data-test="frontier-list"]', "task-tree-frontier"),
            ("决策", '[data-test="column-candidate"]', "task-decision"),
            ("证据", '[data-test="evidence-list"]', "task-evidence"),
            ("报告", '[data-test="report-body"]', "task-report"),
        ):
            try:
                page.locator(".detail-tab", has_text=tab_text).first.click()
                page.wait_for_selector(anchor, state="visible", timeout=15000)
                settle(page, 350)
                if not no_shots:
                    shot(page, f"desktop-{slug}")
                ok &= record("P9-01", f"task tab {slug} renders", True, {"shim": True})
            except Exception as exc:  # noqa: BLE001
                ok &= record("P9-01", f"task tab {slug} renders", False,
                             {"error": str(exc)[:220], "shim": True})

        # 证据抽屉（点证据卡打开）
        try:
            page.locator(".detail-tab", has_text="证据").first.click()
            page.wait_for_selector('[data-test="evidence-list"]', state="visible", timeout=15000)
            page.locator(".evidence-card").first.click()
            page.wait_for_selector('[data-test="evidence-drawer"]', state="visible", timeout=8000)
            settle(page, 400)
            if not no_shots:
                shot(page, "desktop-task-evidence-drawer")
            ok &= record("P9-01", "evidence drawer opens", True, {"shim": True})
            page.keyboard.press("Escape")
            settle(page, 250)
        except Exception as exc:  # noqa: BLE001
            ok &= record("P9-01", "evidence drawer opens", False, {"error": str(exc)[:220], "shim": True})

        # frontier 错态（负向分支：接口失败不伪造排序）
        # 后注册的 route 先命中：只覆盖 /frontier，其余 p9-wait-1 请求仍走上面的 handler
        page.route("**/api/v1/tasks/p9-wait-1/frontier**",
                   lambda route, request: route.fulfill(
                       status=500, content_type="application/json",
                       body=json.dumps({"code": 500, "message": "frontier shim failure"})))
        page.goto(f"{FRONTEND}/tasks/p9-wait-1", wait_until="domcontentloaded", timeout=30000)
        page.wait_for_selector('[data-test="task-facts"]', state="visible", timeout=20000)
        page.locator(".detail-tab", has_text="树").first.click()
        page.wait_for_selector('[data-test="frontier-error"]', state="visible", timeout=15000)
        ok &= record("P9-01", "frontier error surfaces without fake ranking", True,
                     {"shim": True, "fallback": "tree pending nodes"})
        page.unroute("**/api/v1/tasks/p9-wait-1/frontier**")
    except Exception as exc:  # noqa: BLE001
        ok &= record("P9-01", "task detail shim walkthrough", False, {"error": str(exc)[:260]})
    finally:
        try:
            page.unroute("**/api/v1/tasks/p9-wait-1**")
        except Exception:
            pass
    return ok


# --------------------------------------------------------------------------- P9-02
REDIRECTS: list[tuple[str, str, str]] = [
    ("/orchestrator", "/tasks", "任务"),
    ("/dag", "/tasks", "任务"),
    ("/queue", "/tasks", "任务"),
    ("/pentest", "/scans", "扫描任务"),
    ("/agent/1", "/tasks", "任务"),
    ("/scan-tasks", "/scans", "扫描任务"),
    ("/crawler", "/scans", "扫描任务"),
    ("/vulnerability", "/vulns", "漏洞"),
]


def p9_02(browser, no_shots: bool) -> bool:
    ok = True
    context = browser.new_context(viewport=DESKTOP, ignore_https_errors=True, locale="zh-CN",
                                  user_agent=SHORT_UA)
    # redirect 目标页都需要登录态：先走产品登录，否则会被路由守卫送到 /welcome
    login(context, env_value("ADMIN_USERNAME", "admin"), env_value("ADMIN_PASSWORD"))
    page = context.new_page()
    page.on("pageerror", lambda exc: PAGE_ERRORS.append(f"redirect: {exc}"))

    for old, new, title in REDIRECTS:
        try:
            status = http_status(f"{FRONTEND}{old}")
            page.goto(f"{FRONTEND}{old}", wait_until="domcontentloaded", timeout=30000)
            page.wait_for_function("(p) => window.location.pathname === p", arg=new, timeout=20000)
            page.wait_for_selector(".page-title", state="visible", timeout=20000)
            final_path = page.evaluate("() => window.location.pathname")
            doc_title = page.evaluate("() => document.title")
            legacy = page.evaluate(
                "() => document.querySelectorAll("
                "'[data-test=\"legacy-orchestrator\"], .orchestrator-view, #orchestrator,"
                " .dag-view, .queue-view, .agent-view').length"
            )
            ok &= record(
                "P9-02", f"redirect {old} -> {new}",
                final_path == new and legacy == 0 and title in doc_title and status in (200, 301, 302),
                {"final_path": final_path, "title": doc_title, "legacy_nodes": legacy, "http": status},
            )
            if not no_shots and old == "/orchestrator":
                shot(page, "redirect-orchestrator-to-tasks")
        except Exception as exc:  # noqa: BLE001
            ok &= record("P9-02", f"redirect {old} -> {new}", False, {"error": str(exc)[:220]})

    # 未知路径 → NotFound（不是空白、不是死循环）
    try:
        page.goto(f"{FRONTEND}/p9-unknown-route", wait_until="domcontentloaded", timeout=30000)
        page.wait_for_selector(".nf-card", state="visible", timeout=15000)
        text = page.inner_text(".nf-card")
        ok &= record("P9-02", "unknown path falls to NotFound", "404" in text,
                     {"path": "/p9-unknown-route", "text": text[:80]})
    except Exception as exc:  # noqa: BLE001
        ok &= record("P9-02", "unknown path falls to NotFound", False, {"error": str(exc)[:200]})

    ok &= record("P9-02", "redirect_cases", len(REDIRECTS) == 8, {"cases": len(REDIRECTS)})
    print(f"P9-02 redirect_cases={len(REDIRECTS)}")
    context.close()
    return ok


# --------------------------------------------------------------------------- P9-03
def p9_03() -> bool:
    script = FRONTEND_DIR / "scripts" / "scan-mojibake.mjs"
    ok = record("P9-03", "scanner exists", script.is_file(), {"path": str(script.relative_to(ROOT))})
    if not ok:
        return ok
    proc = subprocess.run(
        ["node", "scripts/scan-mojibake.mjs"],
        cwd=str(FRONTEND_DIR), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=180,
    )
    out = (proc.stdout or "") + (proc.stderr or "")
    ok &= record("P9-03", "scanner exit 0", proc.returncode == 0, {"code": proc.returncode})
    ok &= record("P9-03", "scanner prints PASS line", "[PASS] P9-03" in out, {"tail": out.strip()[-200:]})
    ok &= record("P9-03", "mojibake_hits=0", "mojibake_hits=0" in out, {})
    ok &= record("P9-03", "self-test rejects planted mojibake", "self_test=detected" in out, {})

    # 端到端负向：真的塞一个乱码文件进 src，扫描器必须 FAIL，删掉后必须再 PASS。
    probe = FRONTEND_DIR / "src" / "__p9_mojibake_probe__.js"
    planted_line = (
        "export const probe = '" + chr(0x951B) + "?" + chr(0x9225) + "?'\n"
    )
    try:
        probe.write_text(planted_line, encoding="utf-8")
        bad = subprocess.run(
            ["node", "scripts/scan-mojibake.mjs", "--no-self-test"],
            cwd=str(FRONTEND_DIR), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=180,
        )
        bad_out = (bad.stdout or "") + (bad.stderr or "")
        ok &= record("P9-03", "planted mojibake file rejected end-to-end",
                     bad.returncode != 0 and "__p9_mojibake_probe__" in bad_out,
                     {"code": bad.returncode, "tail": bad_out.strip()[-160:]})
    finally:
        probe.unlink(missing_ok=True)

    after = subprocess.run(
        ["node", "scripts/scan-mojibake.mjs"],
        cwd=str(FRONTEND_DIR), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=180,
    )
    after_out = (after.stdout or "") + (after.stderr or "")
    ok &= record("P9-03", "tree clean again after probe removal",
                 after.returncode == 0 and "mojibake_hits=0" in after_out,
                 {"code": after.returncode})
    print("P9-03 mojibake_hits=0")
    return ok


# --------------------------------------------------------------------------- P9-04
LEGACY_PATH_PATTERN = re.compile(
    r"""(?x)
    ['"`]
    /(orchestrator|dag|queue|pentest|agent|agents|scan-tasks|crawler|vulnerability|vulnerabilities)
    (/[^'"`]*)?
    ['"`]
    """
)
LEGACY_ENDPOINT_PATTERN = re.compile(
    r"""(?x)
    /api/(v1/)?(agents?|orchestrator|queue|dag|pentest|scan-task|scan_tasks|user-center)(/|\b)
    |/api/ai/pentest
    """
)
LEGACY_IMPORT_PATTERN = re.compile(
    r"""from\s+['"](@/(views|components|api)/(orchestrator|pentest|agent|queue|dag|session-manager|strategy|user-center|research))"""
)
LEGACY_SYMBOL_PATTERN = re.compile(
    r"""\b(OrchestratorView|PentestView|AgentView|QueueView|DagView|SessionManagerView|StrategyView|UserCenterView|ResearchView)\b"""
)
# 检查器必须放过的"新域"字符串：扫描类型枚举（与 engine plugin_name 一一对应）与访问管理接口。
WHITELIST = ("authorized_pentest", "/admin/users")


def legacy_scan(files: dict[str, str]) -> list[dict[str, Any]]:
    """对 {相对路径: 源码文本} 做旧控制面检查；返回违规列表。

    口径（与 docs/contracts/v8/P9-CONTRACT.md §4 一致）：
      1) 旧页面组件/模块的 import 或符号名（OrchestratorView / @/api/orchestrator ...）不允许；
      2) 旧控制面 API（/api/v1/agent、/api/ai/pentest、/api/v1/orchestrator ...）不允许；
      3) 旧页面路径只允许出现在 redirect 行；`src/api/**` 里的 API base（/scan-tasks、/crawler）
         是 8.0 扫描接口的既有路径，不是旧页面，故不参与第 3 条。
    """
    violations: list[dict[str, Any]] = []
    for rel, text in files.items():
        is_api = rel.replace("\\", "/").startswith("src/api/")
        for lineno, line in enumerate(text.splitlines(), 1):
            stripped = line.strip()
            if LEGACY_IMPORT_PATTERN.search(line):
                violations.append({"file": rel, "line": lineno, "kind": "import", "text": stripped[:120]})
                continue
            if LEGACY_SYMBOL_PATTERN.search(line):
                violations.append({"file": rel, "line": lineno, "kind": "symbol", "text": stripped[:120]})
                continue
            if LEGACY_ENDPOINT_PATTERN.search(line):
                violations.append({"file": rel, "line": lineno, "kind": "endpoint", "text": stripped[:120]})
                continue
            if is_api:
                continue
            for match in LEGACY_PATH_PATTERN.finditer(line):
                if "redirect" in line:
                    continue  # 旧路径只允许出现在 redirect 表里
                if any(keep in match.group(0) for keep in WHITELIST):
                    continue
                violations.append({"file": rel, "line": lineno, "kind": "path", "text": stripped[:120]})
                break
    return violations


def collect_frontend_sources() -> dict[str, str]:
    files: dict[str, str] = {}
    for path in (FRONTEND_DIR / "src").rglob("*"):
        if path.is_file() and path.suffix in {".vue", ".js", ".ts", ".css"}:
            files[str(path.relative_to(FRONTEND_DIR))] = path.read_text(encoding="utf-8", errors="replace")
    return files


def p9_04() -> bool:
    ok = True
    planted = {
        "src/views/OrchestratorView.vue": "<script setup>\nimport api from '@/api/orchestrator'\n</script>\n",
        "src/api/agent.js": "export function listAgents() {\n  return request.get('/api/v1/agent/list')\n}\n",
        "src/router/legacy.js": "const routes = [{ path: '/queue-7' }]\nconst old = '/pentest'\n",
    }
    planted_hits = legacy_scan(planted)
    kinds = sorted({item["kind"] for item in planted_hits})
    ok &= record("P9-04", "negative_control detects planted legacy surfaces",
                 {"symbol", "import", "endpoint", "path"} & set(kinds) != set(),
                 {"hits": len(planted_hits), "kinds": kinds})
    ok &= record("P9-04", "negative_control rejected", len(planted_hits) >= 3,
                 {"hits": len(planted_hits)})

    real = collect_frontend_sources()
    hits = legacy_scan(real)
    ok &= record("P9-04", "real frontend/src has no legacy surface", len(hits) == 0,
                 {"files": len(real), "hits": hits[:5]})
    # 白名单是被"真的用到"的，不是空转
    joined = "\n".join(real.values())
    ok &= record("P9-04", "whitelist entries exist in tree (not vacuous)",
                 all(item in joined for item in WHITELIST),
                 {item: item in joined for item in WHITELIST})

    # 旧页面文件本身也不应存在
    legacy_files = [
        p.name for p in (FRONTEND_DIR / "src").rglob("*")
        if p.is_file() and LEGACY_SYMBOL_PATTERN.search(p.name)
    ]
    ok &= record("P9-04", "no legacy view files on disk", len(legacy_files) == 0, {"files": legacy_files})
    print(f"P9-04 negative_control=rejected old_surface_hits={len(hits)}")
    return ok


# --------------------------------------------------------------------------- main
def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="P9 frontend acceptance (real stack, headless)")
    parser.add_argument("--only", action="append", help="P9-01 / P9-02 / P9-03 / P9-04 / P9-05")
    parser.add_argument("--no-shots", action="store_true", help="skip screenshots (faster)")
    args = parser.parse_args(argv)

    wanted = [item.upper() for item in (args.only or ["P9-01", "P9-02", "P9-03", "P9-04", "P9-05"])]
    EVID.mkdir(parents=True, exist_ok=True)

    for item in wanted:
        if item == "P9-03":
            p9_03()
        elif item == "P9-04":
            p9_04()
        elif item == "P9-05":
            print("[PENDING-HUMAN] P9-05 human visual sign-off (desktop + narrow screenshots)")
        elif item in ("P9-01", "P9-02"):
            try:
                from playwright.sync_api import sync_playwright
            except Exception as exc:  # noqa: BLE001
                record(item, "playwright available", False, {"error": str(exc)[:200]})
                continue
            with sync_playwright() as p:
                browser = p.chromium.launch(channel="msedge", headless=True)
                context = browser.new_context(
                    viewport=DESKTOP, ignore_https_errors=True, locale="zh-CN", device_scale_factor=1,
                    user_agent=SHORT_UA
                )
                try:
                    login(context, env_value("ADMIN_USERNAME", "admin"), env_value("ADMIN_PASSWORD"))
                    context.close()
                    if item == "P9-01":
                        probe_real_ua_login(browser)
                        p9_01(browser, args.no_shots)
                    else:
                        p9_02(browser, args.no_shots)
                except Exception as exc:  # noqa: BLE001
                    record(item, "stack reachable and login works", False, {"error": str(exc)[:260]})
                finally:
                    browser.close()

    npass = sum(1 for item in RESULTS if item["ok"])
    nfail = len(RESULTS) - npass
    summary = {
        "stage": "P9",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "frontend": FRONTEND,
        "backend": BACKEND,
        "timestamp": STAMP,
        "only": wanted,
        "checks": RESULTS,
        "observations": OBSERVATIONS,
        "screenshots": SHOTS,
        "pass": npass,
        "fail": nfail,
    }
    (EVID / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"evidence: {EVID}")
    print(f"screenshots: {len(SHOTS)}")
    print(f"summary: PASS={npass} FAIL={nfail}")
    print("FAIL=0" if nfail == 0 else f"FAIL={nfail}")
    return 0 if nfail == 0 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
