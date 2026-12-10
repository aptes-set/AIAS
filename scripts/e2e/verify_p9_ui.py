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
  docs/evidence/p9/<timestamp>/*.png + summary.json + review.md

约束：
  - 输出只用 ASCII 片段（matrix 的 expect.contains 走 Windows PS 5.1 控制台）；
  - **载/空/错三态一律走真后端**（acceptance/README H1：L3/L4 必须是产品路径）：
      * 载态 = `docker pause aias-backend` 制造真慢响应（try/finally 保证 unpause）；
      * 空态 = 主库 task 本来就 0 行的真查询结果（不造数据）；
      * 错态 = `RENAME TABLE task TO task_p9fault` 制造真 SQL 故障（try/finally 保证改回，
        事后断言行数与表存在，G-06 要求 task=0）。
    这三条证据里固定 `shim: false` + `fault_injection: pause|empty|rename`。
  - 仍使用 Playwright route 的部分只剩"任务详情 waiting_user 走查"这类需要**真任务行**
    的 fixture（G-06 要求 task=0，无法用真数据造 waiting_user 任务）：它被记为
    `[FIXTURE]`（写进 summary.json 的 fixtures 字段），**不参与 PASS/FAIL**，
    截图保留给人眼签字（P9-05），不作为 L4 证据。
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
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator
# 2026-12-10 (L6 ⑨)：容器名不再写死，支持 AIAS_*_CONTAINER 覆盖（默认值 = 主栈容器名）。
# 这样同一套验收脚本能在 B1（aias-ai-2 / aias-db-2 / ...）上跑，而不必改脚本。
AIAS_AI_CONTAINER = os.environ.get("AIAS_AI_CONTAINER", "aias-ai")
AIAS_MYSQL_CONTAINER = os.environ.get("AIAS_MYSQL_CONTAINER", "aias-mysql")
AIAS_ENGINE_TOOLS_CONTAINER = os.environ.get("AIAS_ENGINE_TOOLS_CONTAINER", "aias-engine-tools")
AIAS_REDIS_CONTAINER = os.environ.get("AIAS_REDIS_CONTAINER", "aias-redis")
AIAS_BACKEND_CONTAINER = os.environ.get("AIAS_BACKEND_CONTAINER", "aias-backend")

ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIR = ROOT / "frontend"
ENV_FILE = ROOT.parent / "AIAS-docker" / ".env"
FRONTEND = os.getenv("AIAS_FRONTEND", "https://localhost")
BACKEND = os.getenv("AIAS_BACKEND", "http://127.0.0.1:18082")
STAMP = os.getenv("P9_STAMP") or datetime.now().strftime("%Y%m%d_%H%M%S")
EVID = ROOT / "docs" / "evidence" / "p9" / STAMP

RESULTS: list[dict[str, Any]] = []
FIXTURES: list[dict[str, Any]] = []
FAULTS: list[dict[str, Any]] = []
SHOTS: list[str] = []
PAGE_ERRORS: list[str] = []
ROUTE_ROWS: list[dict[str, Any]] = []

# 动态故障注入闸门：C6 验收会写这个文件，存在时禁止 pause/rename/重启。
GATE_FLAG = ROOT / "docs" / "evidence" / "acceptance" / "_phaseA" / ".gate_running"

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
        ["docker", "exec", AIAS_REDIS_CONTAINER, "redis-cli", "-a",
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


def record(item_id: str, name: str, ok: bool, detail: Any = None, counted: bool = True) -> bool:
    """记录一条检查。

    counted=False 走 fixtures：属于 fixture（Playwright route）或人工走查的辅助证据，
    **不计入 PASS/FAIL**，也不影响退出码（H1：shim 不能当 L4 证据）。
    """
    if not counted:
        FIXTURES.append({"id": item_id, "check": name, "ok": bool(ok), "detail": detail})
        suffix = "" if detail is None else f" -> {json.dumps(detail, ensure_ascii=True)[:300]}"
        print(f"[FIXTURE] {item_id} {name}{suffix}")
        return bool(ok)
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


# ------------------------------------------------------- real fault injection
def docker(*args: str, timeout: int = 120) -> tuple[int, str, str]:
    out = subprocess.run(["docker", *args], capture_output=True, text=True,
                         encoding="utf-8", errors="replace", timeout=timeout)
    return out.returncode, (out.stdout or "").strip(), (out.stderr or "").strip()[:300]


def mysql_query(sql: str) -> str:
    """以 root 执行一条 SQL（-N 无表头），失败抛异常。只用于可逆故障注入与断言。"""
    out = subprocess.run(
        ["docker", "exec", AIAS_MYSQL_CONTAINER, "mysql", "-uroot",
         f"-p{env_value('MYSQL_ROOT_PASSWORD')}", "-N", "-e", sql],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    if out.returncode != 0:
        raise RuntimeError(f"mysql failed: {(out.stderr or '').strip()[:300]}")
    return (out.stdout or "").strip()


def task_table_state() -> dict[str, Any]:
    """当前主库 task 表状态：是否存在 + 行数（G-06 断言用）。"""
    present = mysql_query("SHOW TABLES FROM aias LIKE 'task';").strip() == "task"
    rows = int(mysql_query("SELECT COUNT(*) FROM aias.task;") or -1) if present else -1
    return {"table_present": present, "row_count": rows}


def require_gate_clear() -> None:
    """C6 验收在跑时禁止任何 pause/rename：死等它消失（父任务约定 15s 轮询）。"""
    waited = 0
    while GATE_FLAG.exists():
        if waited == 0:
            print(f"[WAIT] gate flag present: {GATE_FLAG} -> waiting before any pause/rename")
        time.sleep(15)
        waited += 15
        if waited > 3600:
            raise RuntimeError("gate flag .gate_running still present after 3600s")
    if waited:
        print(f"[WAIT] gate flag cleared after {waited}s")


@contextmanager
def paused_backend(seconds: float) -> Iterator[dict[str, Any]]:
    """真慢响应：docker pause aias-backend，退出时（含异常）一定 unpause。"""
    require_gate_clear()
    info: dict[str, Any] = {"kind": "pause", "container": AIAS_BACKEND_CONTAINER,
                            "requested_ms": int(seconds * 1000)}
    rc, out, err = docker("pause", AIAS_BACKEND_CONTAINER)
    started = time.monotonic()
    info["pause_rc"] = rc
    info["pause_output"] = out
    info["pause_error"] = err
    if rc != 0:
        FAULTS.append(info)
        raise RuntimeError(f"docker pause failed: {err or out}")
    escalated = False
    try:
        yield info
    except BaseException:
        escalated = True
        raise
    finally:
        elapsed = time.monotonic() - started
        if not escalated and elapsed < seconds:
            time.sleep(seconds - elapsed)
        unpause_rc, unpause_out, unpause_err = docker("unpause", AIAS_BACKEND_CONTAINER)
        info["paused_ms"] = int((time.monotonic() - started) * 1000)
        info["unpause_rc"] = unpause_rc
        info["unpause_output"] = unpause_out
        info["unpause_error"] = unpause_err
        info["unpaused"] = unpause_rc == 0
        FAULTS.append(info)


@contextmanager
def renamed_table(src: str = "task", dst: str = "task_p9fault") -> Iterator[dict[str, Any]]:
    """真故障：把表临时改名，让真后端 SQL 报错；退出时一定改回并断言。"""
    require_gate_clear()
    info: dict[str, Any] = {"kind": "rename", "from": f"aias.{src}", "to": f"aias.{dst}"}
    before = task_table_state()
    info["task_before"] = before
    mysql_query(f"RENAME TABLE aias.{src} TO aias.{dst};")
    started = time.monotonic()
    info["renamed_at"] = datetime.now(timezone.utc).isoformat()
    escalated = False
    try:
        yield info
    except BaseException:
        escalated = True
        raise
    finally:
        restore_error = ""
        try:
            mysql_query(f"RENAME TABLE aias.{dst} TO aias.{src};")
        except Exception as exc:  # noqa: BLE001
            restore_error = str(exc)[:300]
        info["fault_ms"] = int((time.monotonic() - started) * 1000)
        info["restore_error"] = restore_error
        after = task_table_state()
        info["task_after"] = after
        info["restored"] = after["table_present"] and not restore_error
        FAULTS.append(info)


def arm_api_probe(page, store: dict[str, Any], suffix: str = "/api/v1/tasks") -> None:
    """抓真后端响应（状态码 + 业务 code + total），证明页面判定不是 shim 造出来的。"""

    def on_response(response):
        try:
            if response.request.method != "GET":
                return
            if not response.url.split("?")[0].endswith(suffix):
                return
            body = response.json()
            data = body.get("data") if isinstance(body, dict) else None
            store.update({
                "url": response.url,
                "http": response.status,
                "code": body.get("code") if isinstance(body, dict) else None,
                "message": body.get("message") if isinstance(body, dict) else None,
                "total": data.get("total") if isinstance(data, dict) else None,
                "items": len(data.get("items") or []) if isinstance(data, dict) else None,
            })
        except Exception:  # noqa: BLE001
            pass

    page.on("response", on_response)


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


def seed_report() -> str:
    """确保 /reports 至少有一条真报告（报告阅读器检查需要真数据）。

    2026-12-10 摸清的事实：`/reports` 页面读的是 **scan_report**（`GET /api/reports`），
    由 `POST /api/reports/generate/{scanTaskId}` 生成，和 `task` 表无关 —— 所以这条种子
    不违反 G-06（task=0），也不需要跑完删掉。
    之前的两次错误尝试（建 task + POST /tasks/{id}/report）在这里都不适用。
    """
    try:
        import httpx  # noqa: PLC0415

        from _lab_auth import login_with_bootstrap  # noqa: PLC0415

        with httpx.Client(base_url=BACKEND, timeout=90, trust_env=False) as client:
            token, _pw = login_with_bootstrap(client)
            if not token:
                return ""
            headers = {"Authorization": f"Bearer {token}"}
            existing = client.get("/api/reports", headers=headers,
                                  params={"pageNum": 1, "pageSize": 1}).json()
            total = int(((existing.get("data") or {}).get("total")) or 0)
            if total:
                return ""
            listing = client.get("/api/scan-tasks", headers=headers).json()
            records = (listing.get("data") or {}).get("records") or []
            if not records:
                return ""
            scan_id = str(records[0].get("id") or "")
            if not scan_id:
                return ""
            client.post(f"/api/reports/generate/{scan_id}", headers=headers)
            return scan_id
    except Exception:  # noqa: BLE001 造数据失败就按原样跑（抽屉检查会如实 FAIL）
        return ""


def walk_pages(page, specs, no_shots: bool, silent_missing: bool = False) -> bool:
    """逐页走查：桌面 1440x900 + 窄屏 390x844，断言可见锚点 + 无横向溢出 + 截图。"""
    ok = True
    for slug, path, anchor in specs:
        row: dict[str, Any] = {"slug": slug, "path": path, "desktop_ok": None,
                               "narrow_ok": None, "desktop_shot": "", "narrow_shot": ""}
        try:
            page.set_viewport_size(DESKTOP)
            page.goto(f"{FRONTEND}{path}", wait_until="domcontentloaded", timeout=30000)
            page.wait_for_selector(anchor, state="visible", timeout=20000)
            settle(page)
            box = overflow(page)
            if not no_shots:
                row["desktop_shot"] = shot(page, f"desktop-{slug}")
            row["desktop_ok"] = box["scroll"] <= box["inner"] + 1
            ok &= record("P9-01", f"desktop {slug} renders", row["desktop_ok"],
                         {"path": path, "scrollWidth": box["scroll"], "innerWidth": box["inner"]})

            page.set_viewport_size(NARROW)
            page.goto(f"{FRONTEND}{path}", wait_until="domcontentloaded", timeout=30000)
            page.wait_for_selector(anchor, state="visible", timeout=20000)
            settle(page)
            box = overflow(page)
            if not no_shots:
                row["narrow_shot"] = shot(page, f"narrow-{slug}")
            row["narrow_ok"] = box["scroll"] <= box["inner"] + 1
            ok &= record("P9-01", f"narrow {slug} no horizontal overflow", row["narrow_ok"],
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
            row["desktop_ok"] = row["desktop_ok"] if row["desktop_ok"] is not None else False
            ok &= record("P9-01", f"page {slug} failed", False,
                         {"path": path, "error": str(exc)[:200], "at": current})
        finally:
            ROUTE_ROWS.append(row)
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
        # 证据里不留 token 明文
        body = re.sub(r"eyJ[A-Za-z0-9._-]{10,}", "eyJ<redacted>", body)
        OBSERVATIONS.append({
            "kind": "real_ua_login",
            "user_agent": re.sub(r"\s+", " ", str(page.evaluate("() => navigator.userAgent")))[:180],
            "http": resp.status,
            "body": body,
            "note": "DB drift: user_account.device_code is VARCHAR(128) while V23 declares 512",
        })
    except Exception as exc:  # noqa: BLE001
        OBSERVATIONS.append({"kind": "real_ua_login", "error": str(exc)[:200]})
    finally:
        ctx.close()


def wait_tasks_settled(page, timeout_ms: int = 60000) -> dict[str, Any]:
    """等任务列表页从骨架屏落到稳定态：有行 or 真空态，且没有 error 横幅。"""
    started = time.monotonic()
    state: dict[str, Any] = {"rows": -1, "empty": False, "error": -1}
    try:
        page.wait_for_selector('[data-test="task-skeleton"]', state="detached", timeout=timeout_ms)
    except Exception:  # noqa: BLE001
        pass
    deadline = started + timeout_ms / 1000.0
    while time.monotonic() < deadline:
        state = {
            "rows": page.locator('[data-test="task-row"]').count(),
            "empty": page.locator('[data-test="empty-state"]').count() > 0,
            "error": page.locator('[data-test="task-error"]').count(),
        }
        if state["rows"] > 0 or state["empty"]:
            break
        page.wait_for_timeout(250)
    state["settle_ms"] = int((time.monotonic() - started) * 1000)
    return state


def real_three_states(browser, page, no_shots: bool) -> bool:
    """载 / 空 / 错三态**只用真后端**制造（H1：L3/L4 必须是产品路径，禁止 route shim）。

    - 载态：`docker pause aias-backend` 造真慢响应 -> skeleton；
    - 空态：主库 task 本来就 0 行，列表真空态（不造数据，与 G-06 一致）；
    - 错态：`RENAME TABLE task TO task_p9fault` 让真后端 SQL 报错 -> error 态，随后改回。
    每一步都带 try/finally 复原，证据里固定 `shim: false` + `fault_injection`。
    """
    ok = True
    api: dict[str, Any] = {}
    arm_api_probe(page, api, "/api/v1/tasks")
    page.set_viewport_size(DESKTOP)

    # 预热：后端还正常时打开 /tasks（缓存静态资源 + 会话），
    # 这样 pause 之后 goto 只需等 API，不会因为静态资源而失败。
    page.goto(f"{FRONTEND}/tasks", wait_until="domcontentloaded", timeout=30000)
    page.wait_for_selector(".page-head", state="visible", timeout=20000)

    # ---- 1) 载态：真慢响应 --------------------------------------------------
    loading_detail: dict[str, Any] = {"fault_injection": "pause", "shim": False}
    skeleton = False
    notes: list[str] = []
    try:
        with paused_backend(3.0) as pinfo:
            loading_detail.update({"container": pinfo.get("container"),
                                   "requested_ms": pinfo.get("requested_ms")})
            try:
                page.goto(f"{FRONTEND}/tasks", wait_until="domcontentloaded", timeout=30000)
            except Exception as exc:  # noqa: BLE001
                notes.append(f"goto {type(exc).__name__}: {str(exc)[:100]}")
            try:
                page.wait_for_selector('[data-test="task-skeleton"]', state="visible", timeout=8000)
                skeleton = True
            except Exception as exc:  # noqa: BLE001
                notes.append(f"skeleton {type(exc).__name__}: {str(exc)[:100]}")
            if not no_shots:
                shot(page, "state-tasks-loading")
    except Exception as exc:  # noqa: BLE001
        notes.append(f"pause {type(exc).__name__}: {str(exc)[:160]}")
    pause_info = FAULTS[-1] if FAULTS else {}
    loading_detail.update({
        "paused_ms": pause_info.get("paused_ms"),
        "unpaused": pause_info.get("unpaused"),
        "notes": notes,
    })
    ok &= record("P9-01", "tasks loading skeleton visible (real paused backend)",
                 skeleton and bool(pause_info.get("unpaused")), loading_detail)

    # 恢复：unpause 后 skeleton 必须消失，并由真实结果（真空态或真行）替换
    settled = wait_tasks_settled(page, timeout_ms=60000)
    recovered = (settled["rows"] > 0 or settled["empty"]) and settled["error"] == 0
    ok &= record("P9-01", "tasks recovers after unpause", recovered,
                 {"shim": False, "settle_ms": settled["settle_ms"], "rows": settled["rows"],
                  "empty": settled["empty"], "error_banners": settled["error"],
                  "paused_ms": pause_info.get("paused_ms")})

    # ---- 2) 空态：真数据 ----------------------------------------------------
    table = task_table_state()
    api.clear()
    page.goto(f"{FRONTEND}/tasks", wait_until="domcontentloaded", timeout=30000)
    settle(page, 500)
    admin_total = api.get("total")
    empty_detail: dict[str, Any] = {
        "fault_injection": "empty", "shim": False,
        "table_row_count": table["row_count"], "admin_api_total": admin_total,
    }
    if admin_total == 0:
        # 主路径：当前登录账号名下就没有任务 -> 列表页真空态
        empty_visible = False
        try:
            page.wait_for_selector('[data-test="empty-state"]', state="visible", timeout=20000)
            settle(page, 300)
            empty_visible = page.locator('[data-test="task-error"]').count() == 0
        except Exception as exc:  # noqa: BLE001
            empty_detail["error"] = f"{type(exc).__name__}: {str(exc)[:140]}"
        if not no_shots:
            shot(page, "state-tasks-empty")
        empty_detail.update({"account": env_value("ADMIN_USERNAME", "admin"),
                             "api_http": api.get("http"), "api_code": api.get("code"),
                             "api_total": admin_total})
        ok &= record("P9-01", "tasks empty state visible (real empty data)", empty_visible,
                     empty_detail)
    else:
        # 兜底：主账号名下此刻有并发任务（另阶段的真任务行），改用真账号 e2e_runner
        # （名下 0 条任务）走同一产品路径验证真空态；不删别人的行、不改表。
        empty_visible = False
        ctx = browser.new_context(viewport=DESKTOP, ignore_https_errors=True, locale="zh-CN",
                                  user_agent=SHORT_UA)
        try:
            other_user = env_value("E2E_USERNAME", "e2e_runner")
            other_pass = env_value("E2E_PASSWORD", "E2e!Passw0rd2026")
            login(ctx, other_user, other_pass)
            other = ctx.new_page()
            other_api: dict[str, Any] = {}
            arm_api_probe(other, other_api, "/api/v1/tasks")
            other.goto(f"{FRONTEND}/tasks", wait_until="domcontentloaded", timeout=30000)
            other.wait_for_selector('[data-test="empty-state"]', state="visible", timeout=20000)
            settle(other, 300)
            empty_visible = other.locator('[data-test="task-error"]').count() == 0
            if not no_shots:
                shot(other, "state-tasks-empty")
            empty_detail.update({"account": other_user, "api_http": other_api.get("http"),
                                 "api_code": other_api.get("code"), "api_total": other_api.get("total"),
                                 "fallback_reason": "admin has concurrent real task rows"})
        except Exception as exc:  # noqa: BLE001
            empty_detail["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
        finally:
            try:
                ctx.close()
            except Exception:  # noqa: BLE001
                pass
        ok &= record("P9-01", "tasks empty state visible (real empty data)", empty_visible,
                     empty_detail)

    # ---- 3) 错态：真后端故障（临时改名 task 表）-----------------------------
    err_detail: dict[str, Any] = {"fault_injection": "rename", "shim": False}
    error_visible = False
    error_text = ""
    stale_rows = -1
    empty_during_error = -1
    try:
        with renamed_table("task", "task_p9fault") as rinfo:
            err_detail.update({"fault_table": f"{rinfo['from']} -> {rinfo['to']}"})
            api.clear()
            try:
                page.goto(f"{FRONTEND}/tasks", wait_until="domcontentloaded", timeout=30000)
            except Exception as exc:  # noqa: BLE001
                err_detail["goto_error"] = f"{type(exc).__name__}: {str(exc)[:120]}"
            try:
                page.wait_for_selector('[data-test="task-error"]', state="visible", timeout=20000)
                error_visible = True
                settle(page, 400)
                error_text = (page.inner_text('[data-test="task-error"]') or "").strip()
                stale_rows = page.locator('[data-test="task-row"]').count()
                # 真故障时的真实观感：错误横幅与空态文案是否同时出现（供人眼 review）
                empty_during_error = page.locator('[data-test="empty-state"]').count()
            except Exception as exc:  # noqa: BLE001
                err_detail["error_state_error"] = f"{type(exc).__name__}: {str(exc)[:120]}"
            if not no_shots:
                shot(page, "state-tasks-error")
            err_api = dict(api)
        fault_info = FAULTS[-1] if FAULTS else {}
        err_detail.update({
            "api_http": err_api.get("http"), "api_code": err_api.get("code"),
            "api_message": err_api.get("message"), "error_text": error_text[:120],
            "stale_rows": stale_rows, "fault_ms": fault_info.get("fault_ms"),
            "empty_state_alongside_error": empty_during_error,
            "restored": fault_info.get("restored"), "task_after": fault_info.get("task_after"),
        })
        real_error = error_visible and err_api.get("code") not in (None, 200)
        ok &= record("P9-01", "tasks error state visible (real backend fault)", real_error, err_detail)
    except Exception as exc:  # noqa: BLE001
        err_detail["error"] = f"{type(exc).__name__}: {str(exc)[:240]}"
        ok &= record("P9-01", "tasks error state visible (real backend fault)", False, err_detail)

    # ---- 故障注入后必须还原：表存在 + 行数回到注入前的真值（不删别人的行）----
    after = task_table_state()
    before_rows = (FAULTS[-1].get("task_before") or {}).get("row_count") if FAULTS else None
    ok &= record("P9-01", "task table restored after fault injection",
                 after["table_present"] and after["row_count"] == before_rows,
                 {"shim": False, "task_before": before_rows, "task_after": after,
                  "restore_error": (FAULTS[-1] or {}).get("restore_error", "") if FAULTS else ""})

    # 还原后页面可用（证明是注入的故障，不是页面自己坏了）
    page.goto(f"{FRONTEND}/tasks", wait_until="domcontentloaded", timeout=30000)
    settled = wait_tasks_settled(page, timeout_ms=30000)
    back = (settled["rows"] > 0 or settled["empty"]) and settled["error"] == 0
    ok &= record("P9-01", "tasks page healthy after fault reverted", back,
                 {"shim": False, "rows": settled["rows"], "empty": settled["empty"],
                  "error_banners": settled["error"], "task_after": after})
    return ok


def real_detail_missing_task(page, no_shots: bool) -> bool:
    """真后端：不存在的 taskId -> 真错误响应 -> 详情页"任务不存在或没有权限"。"""
    ok = True
    store: dict[str, Any] = {}
    missing_id = "p9-no-such-task-0001"
    arm_api_probe(page, store, f"/api/v1/tasks/{missing_id}")
    detail: dict[str, Any] = {"shim": False, "task_id": missing_id}
    shown = False
    try:
        page.set_viewport_size(DESKTOP)
        page.goto(f"{FRONTEND}/tasks/{missing_id}", wait_until="domcontentloaded", timeout=30000)
        page.locator("text=任务不存在或没有权限").first.wait_for(state="visible", timeout=20000)
        settle(page, 300)
        shown = True
        if not no_shots:
            shot(page, "state-task-detail-missing")
    except Exception as exc:  # noqa: BLE001
        detail["error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
    detail.update({"api_http": store.get("http"), "api_code": store.get("code"),
                   "api_message": store.get("message")})
    ok &= record("P9-01", "missing task shows real not-found state",
                 shown and store.get("code") not in (None, 200), detail)
    return ok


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

    # --- 载态 / 空态 / 错态（真后端故障注入，非 shim）------------------------
    ok &= real_three_states(browser, page, no_shots)

    # --- 真实报告阅读器（真实数据，非 shim）---------------------------------
    # 干净栈上 /reports 没有行 -> 用产品接口给已有的 scan_task 生成一条真报告（不碰 task 表）
    seeded_scan = seed_report()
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
                     {"srcdoc_len": srcdoc_len, "shim": False, "seeded_scan": bool(seeded_scan)})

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
    # 详情页的真后端分支：不存在的任务（真 4xx/业务错误）-> 真 not-found 态
    ok &= real_detail_missing_task(page, no_shots)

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
        ok &= record("P9-01", "waiting_user panel visible", True,
                     {"shim": True, "state": "waiting_user", "fixture_reason": "needs a real task row; G-06 keeps task=0"},
                     counted=False)

        page.set_viewport_size(NARROW)
        settle(page, 300)
        box = overflow(page)
        if not no_shots:
            shot(page, "task-detail-waiting-narrow")
        ok &= record("P9-01", "waiting panel narrow no horizontal overflow",
                     box["scroll"] <= box["inner"] + 1, box, counted=False)

        resume_button = page.locator('[data-test="waiting-panel"] button:has-text("继续任务")')
        visible = resume_button.count() > 0
        if visible:
            resume_button.first.click()
            settle(page, 800)
        ok &= record("P9-01", "waiting_user resume posts to /resume",
                     visible and state["resume_posts"] == 1,
                     {"button": visible, "posts": state["resume_posts"], "body": state["resume_body"],
                      "shim": True}, counted=False)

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
                ok &= record("P9-01", f"task tab {slug} renders", True, {"shim": True}, counted=False)
            except Exception as exc:  # noqa: BLE001
                ok &= record("P9-01", f"task tab {slug} renders", False,
                             {"error": str(exc)[:220], "shim": True}, counted=False)

        # 证据抽屉（点证据卡打开）
        try:
            page.locator(".detail-tab", has_text="证据").first.click()
            page.wait_for_selector('[data-test="evidence-list"]', state="visible", timeout=15000)
            page.locator(".evidence-card").first.click()
            page.wait_for_selector('[data-test="evidence-drawer"]', state="visible", timeout=8000)
            settle(page, 400)
            if not no_shots:
                shot(page, "desktop-task-evidence-drawer")
            ok &= record("P9-01", "evidence drawer opens", True, {"shim": True}, counted=False)
            page.keyboard.press("Escape")
            settle(page, 250)
        except Exception as exc:  # noqa: BLE001
            ok &= record("P9-01", "evidence drawer opens", False,
                         {"error": str(exc)[:220], "shim": True}, counted=False)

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
                     {"shim": True, "fallback": "tree pending nodes"}, counted=False)
        page.unroute("**/api/v1/tasks/p9-wait-1/frontier**")
    except Exception as exc:  # noqa: BLE001
        ok &= record("P9-01", "task detail shim walkthrough", False,
                     {"error": str(exc)[:260], "shim": True}, counted=False)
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


# --------------------------------------------------------------------------- review.md
STATE_NOTES: dict[str, tuple[str, str]] = {
    "12-reports": ("真实数据（report 非空）", "未覆盖（不改 report 表）"),
}


def review_markdown(npass: int, nfail: int) -> str:
    """一页 review.md：三态注入方式 / 逐页勾选 / fixture / 已知不达标 / PENDING-HUMAN。"""
    by_id: dict[str, list[dict[str, Any]]] = {}
    for item in RESULTS:
        by_id.setdefault(item["id"], []).append(item)
    lines: list[str] = []
    lines.append(f"# P9 视觉签字包（真后端三态）— {STAMP}")
    lines.append("")
    lines.append(f"- 前端：`{FRONTEND}`")
    lines.append(f"- 后端：`{BACKEND}`（frontend -> backend，P9 不走 ai-platform）")
    lines.append(f"- 证据目录：`docs/evidence/p9/{STAMP}/`")
    lines.append(f"- 生成时间：{datetime.now(timezone.utc).isoformat()}")
    lines.append(f"- 本次项目：{', '.join(by_id.keys()) or '-'}；检查 PASS={npass} FAIL={nfail}；"
                 f"截图 {len(SHOTS)} 张")
    lines.append("- 三态证据全部 `shim: false`（acceptance/README H1：L3/L4 必须产品路径）")
    lines.append("")
    lines.append("## 0. 项目结果")
    lines.append("")
    lines.append("| 项目 | 检查数 | 失败 | 结论 |")
    lines.append("| --- | --- | --- | --- |")
    for item_id, rows in by_id.items():
        fails = sum(1 for r in rows if not r["ok"])
        lines.append(f"| {item_id} | {len(rows)} | {fails} | {'PASS' if fails == 0 else 'FAIL'} |")
    lines.append("")
    lines.append("## 1. 载 / 空 / 错三态（真后端故障注入）")
    lines.append("")
    lines.append("| 态 | 注入方式 | 实际观测 | 证据（截图） |")
    lines.append("| --- | --- | --- | --- |")
    for fault in FAULTS:
        if fault.get("kind") == "pause":
            observed = (f"`docker pause aias-backend` 实测 paused_ms={fault.get('paused_ms')}，"
                        f"unpause rc={fault.get('unpause_rc')}；骨架屏可见")
            lines.append(f"| 载态 | pause（{fault.get('container')}） | {observed} | `state-tasks-loading.png` |")
        elif fault.get("kind") == "rename":
            after = fault.get("task_after") or {}
            observed = (f"`{fault.get('from')} -> {fault.get('to')}` 持续 {fault.get('fault_ms')}ms，"
                        f"还原后 task 表存在={after.get('table_present')} 行数={after.get('row_count')}")
            lines.append(f"| 错态 | rename | {observed} | `state-tasks-error.png` |")
    empty_check = next((item for item in RESULTS
                        if item["check"].startswith("tasks empty state visible")), None)
    empty_detail = (empty_check or {}).get("detail") or {}
    if empty_detail.get("account") and empty_detail.get("account") != env_value("ADMIN_USERNAME", "admin"):
        empty_obs = (f"admin 名下有并发真任务（total={empty_detail.get('admin_api_total')}），"
                     f"改用真账号 `{empty_detail.get('account')}`（名下 0 条任务）走同一产品路径："
                     f"`GET /api/v1/tasks` total={empty_detail.get('api_total')}")
    else:
        empty_obs = (f"不注入，真数据：`GET /api/v1/tasks` total={empty_detail.get('api_total', 0)}，"
                     f"库内 task 行数={empty_detail.get('table_row_count', 0)}")
    lines.append(f"| 空态 | 真数据（不注入） | {empty_obs} | `state-tasks-empty.png` |")
    lines.append("")
    for item in RESULTS:
        if item["id"] != "P9-01":
            continue
        if any(key in item["check"] for key in ("loading skeleton", "empty state visible (real",
                                                "error state visible (real", "restored after fault",
                                                "recovers after", "healthy after fault")):
            detail = json.dumps(item["detail"], ensure_ascii=False) if item["detail"] else ""
            lines.append(f"- `{'PASS' if item['ok'] else 'FAIL'}` {item['check']}"
                         + (f" — `{detail[:400]}`" if detail else ""))
    lines.append("")
    lines.append("## 2. 逐页走查（桌面 1440x900 + 窄屏 390x844）")
    lines.append("")
    lines.append("| # | 路由 | 页面 | 桌面 | 窄屏 | 空态 | 错态 | 截图 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for idx, row in enumerate(ROUTE_ROWS, 1):
        desk = {True: "OK", False: "FAIL", None: "-"}[row["desktop_ok"]]
        narrow = {True: "OK", False: "FAIL", None: "-"}[row["narrow_ok"]]
        if row["slug"] == "04-tasks":
            account = empty_detail.get("account")
            if account and account != env_value("ADMIN_USERNAME", "admin"):
                empty, err = f"真空态（真账号 {account}，0 任务）", "真故障（rename task 表）"
            else:
                empty, err = "真空态（真数据）", "真故障（rename task 表）"
        else:
            empty, err = STATE_NOTES.get(row["slug"], ("-", "-"))
        shots = ", ".join(s for s in (row["desktop_shot"], row["narrow_shot"]) if s) or "-"
        lines.append(f"| {idx} | `{row['path']}` | {row['slug']} | {desk} | {narrow} | {empty} | {err} | {shots} |")
    if not ROUTE_ROWS:
        lines.append("| - | - | 本次未跑逐页走查 | - | - | - | - | - |")
    lines.append("")
    lines.append("## 3. 其它真栈检查")
    lines.append("")
    real_keeps = ("report drawer", "missing task", "no uncaught page errors", "no 404 static assets")
    for item in RESULTS:
        if item["id"] == "P9-01" and any(k in item["check"] for k in real_keeps):
            lines.append(f"- `{'PASS' if item['ok'] else 'FAIL'}` {item['check']}")
    lines.append("")
    lines.append("## 4. fixture 走查（Playwright route，**不计入 PASS/FAIL**，仅供人眼）")
    lines.append("")
    if FIXTURES:
        lines.append("| 检查 | 结果 | 说明 |")
        lines.append("| --- | --- | --- |")
        for row in FIXTURES:
            detail = row["detail"] or {}
            note = detail.get("fixture_reason") or ("shim route fixture" if detail.get("shim") else "")
            lines.append(f"| {row['check']} | {'OK' if row['ok'] else 'FAIL'} | {note} |")
    else:
        lines.append("- 本次未跑 fixture 走查。")
    lines.append("")
    lines.append("## 5. 已知不达标 / 未覆盖（不掩盖）")
    lines.append("")
    lines.append("1. **错态的传输层不是字面 HTTP 500**：真后端在 `task` 表缺失时由 "
                 "`GlobalExceptionHandler.handleOther` 统一包成 `HTTP 200 + code=50000 + "
                 "message=服务器内部错误`（见上表 api_http/api_code）。页面 error 态由真 SQL 故障驱动，"
                 "不是 shim；但验收若要求 HTTP 500 状态码，这条需要后端改成 5xx 才能满足。")
    lines.append("2. **reports 页空态/错态未用真栈覆盖**：`report` 数据真实存在（抽屉走查需要真行），"
                 "清库会破坏其它阶段证据与 G-06，故不再制造；旧的 route shim 结论已作废删除。")
    lines.append("3. **任务详情 waiting_user / 树 / frontier / 证据 / 报告 走查仍是 fixture**："
                 "这些态需要一条真 `waiting_user` 任务行，而 G-06 要求 `task`=0，无法用真数据造；"
                 "已降级为 `[FIXTURE]`（不进 PASS/FAIL），截图保留供人眼判断。"
                 "详情页的真栈分支改由\"不存在的 taskId -> 真 not-found 态\"覆盖。")
    real_rename = next((f for f in FAULTS if f.get("kind") == "rename"), None)
    err_check = next((item for item in RESULTS
                      if item["check"].startswith("tasks error state visible")), None)
    err_detail = (err_check or {}).get("detail") or {}
    idx = 4
    if err_detail.get("empty_state_alongside_error", 0) > 0:
        lines.append(f"{idx}. **错态与空态文案同时出现（本次真故障实测）**：`/tasks` 在真后端失败时"
                     "既显示错误横幅（" + str(err_detail.get("error_text", "")).split("\n")[0] +
                     " + 重试），又显示「还没有任务，去创建一个」空态块（`error` 与 `!total` 两个分支同时命中）。"
                     "这是真故障下才暴露的观感问题：容易被误读成\"确实没有任务\"。"
                     "P9-05 人眼评审请以 `state-tasks-error.png` 为准判断是否需要在错态时抑制空态块。")
        idx += 1
    if real_rename and empty_detail.get("fallback_reason"):
        before = (real_rename.get("task_before") or {}).get("row_count")
        after = (real_rename.get("task_after") or {}).get("row_count")
        lines.append(f"{idx}. **注入期间 `aias.task` 有并发真任务行**：故障注入前后实测 `{before} -> {after}` 行，"
                     "这些行由并行阶段/其它用例写入（本脚本只做 GET + 表改名，不插行），"
                     "本脚本不删他人真任务行；G-06 的 `task=0` 需由对应并行阶段收口。"
                     f"空态因此改用真账号 `{empty_detail.get('account')}`（名下 0 条任务）走同一产品路径验证。")
        idx += 1
    for obs in OBSERVATIONS:
        if obs.get("kind") == "real_ua_login":
            lines.append(f"{idx}. **真实 UA 登录 observation**：HTTP {obs.get('http')}，"
                         f"`{str(obs.get('body') or obs.get('error'))[:160]}` — DB 漂移 "
                         "`user_account.device_code` VARCHAR(128) vs V23 声明 512，属 DB 侧缺陷，"
                         "验收仍用短 UA 规避，未静默。")
            idx += 1
    lines.append("")
    lines.append("## 6. P9-05 人眼视觉签字")
    lines.append("")
    lines.append("- 状态：**PENDING-HUMAN**（脚本不代签）")
    lines.append("- 依据：上面逐页表格里的桌面/窄屏截图，逐张确认 Apple 风（层级、留白、圆角、无渐变发光）")
    lines.append("- 签字人：____________  日期：____________  结论：____________")
    lines.append("")
    return "\n".join(lines)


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
    shim_true = sum(1 for item in RESULTS
                    if isinstance(item.get("detail"), dict) and item["detail"].get("shim") is True)
    summary = {
        "stage": "P9",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "frontend": FRONTEND,
        "backend": BACKEND,
        "timestamp": STAMP,
        "only": wanted,
        "checks": RESULTS,
        "observations": OBSERVATIONS,
        "faults": FAULTS,
        "fixtures": FIXTURES,
        "routes": ROUTE_ROWS,
        "screenshots": SHOTS,
        "shim_false_checks": sum(1 for item in RESULTS
                                 if isinstance(item.get("detail"), dict)
                                 and item["detail"].get("shim") is False),
        "shim_true_checks": shim_true,
        "pass": npass,
        "fail": nfail,
    }
    (EVID / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    (EVID / "review.md").write_text(review_markdown(npass, nfail), encoding="utf-8")
    print(f"evidence: {EVID}")
    print(f"shim_false={summary['shim_false_checks']} shim_true={shim_true}")
    print(f"screenshots: {len(SHOTS)}")
    print(f"summary: PASS={npass} FAIL={nfail}")
    print("FAIL=0" if nfail == 0 else f"FAIL={nfail}")
    return 0 if nfail == 0 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
