"""Live verification that authorization inputs exist in the deployed UI."""
from __future__ import annotations

import asyncio
import json
import os
import socket
from pathlib import Path

from playwright.async_api import async_playwright

BASE = os.getenv("AIAS_LIVE_BASE", "https://localhost")
TOKEN = os.getenv("AIAS_LIVE_TOKEN", "")
REFRESH = os.getenv("AIAS_LIVE_REFRESH", "")
USER = os.getenv("AIAS_LIVE_USERNAME", "admin")
USER_TASK = "caf9e2c0-1efe-4186-8beb-1c176cd1661c"
SMOKE_TASK = "2dd780dd-3263-4693-8e54-f582308fe7d0"
OUT = Path(os.getenv("AIAS_LIVE_EVIDENCE_DIR", "/app/data/live-ai-first-auth"))


async def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    host_ip = socket.gethostbyname("host.docker.internal")
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            headless=True,
            args=["--no-sandbox", f"--host-resolver-rules=MAP localhost {host_ip}"],
        )
        context = await browser.new_context(
            ignore_https_errors=True, viewport={"width": 1554, "height": 1090},
            locale="zh-CN",
        )
        await context.add_init_script(
            "(() => {"
            f" const token = {json.dumps(TOKEN)}; const refresh = {json.dumps(REFRESH)};"
            f" const username = {json.dumps(USER)};"
            " sessionStorage.setItem('access_token', token);"
            " localStorage.setItem('sx_remember', '1');"
            " localStorage.setItem('refresh_token', refresh);"
            " sessionStorage.setItem('username', username);"
            " localStorage.setItem('username', username);"
            " })()",
        )
        page = await context.new_page()
        logs: list[str] = []
        page.on("console", lambda msg: logs.append(f"{msg.type}: {msg.text}"))

        await page.goto(f"{BASE}/tasks?new=1", wait_until="networkidle", timeout=45000)
        await page.wait_for_selector('[data-test="authorization-fields"]', timeout=15000)
        create_labels = await page.locator('.el-dialog .el-form-item__label').all_inner_texts()
        create_inputs = await page.locator('.el-dialog [data-test^="auth-"]').count()
        await page.screenshot(path=str(OUT / "authorization-create-dialog.png"))
        create_summary = {
            "labels": [text.strip() for text in create_labels],
            "authFieldCount": create_inputs,
            "hasAuthorizationRefInput": await page.locator('[data-test="auth-ref-input"]').count(),
            "hasAllowHostsInput": await page.locator('[data-test="auth-allow-hosts-input"]').count(),
            "hasEngagementInput": await page.locator('[data-test="auth-engagement-input"]').count(),
            "hasWindowStartInput": await page.locator('[data-test="auth-window-start-input"]').count(),
        }

        # Existing task: panel + supplementary edit dialog must be reachable.
        await page.goto(f"{BASE}/tasks/{USER_TASK}", wait_until="networkidle", timeout=45000)
        await page.wait_for_selector('[data-test="authorization-summary"]', timeout=15000)
        existing_summary_text = await page.locator('[data-test="authorization-summary"]').inner_text()
        await page.locator('[data-test="auth-edit-open"]').click()
        await page.wait_for_selector('[data-test="auth-ref-input"]', timeout=10000)
        await page.screenshot(path=str(OUT / "authorization-existing-task-dialog.png"))
        await page.keyboard.press("Escape")
        await page.wait_for_timeout(300)

        # Disposable smoke task: round-trip a real save through deployed backend.
        await page.goto(f"{BASE}/tasks/{SMOKE_TASK}", wait_until="networkidle", timeout=45000)
        try:
            await page.wait_for_selector('[data-test="auth-edit-open"]', timeout=15000)
        except Exception as exc:
            body = (await page.locator("body").inner_text())[:1000]
            raise RuntimeError(f"smoke page url={page.url} body={body!r}") from exc
        await page.locator('[data-test="auth-edit-open"]').click()
        await page.wait_for_selector('[data-test="auth-ref-input"]', timeout=10000)
        await page.locator('[data-test="auth-ref-input"]').fill("LOCAL-SMOKE-AUTH-UI-002")
        await page.locator('[data-test="auth-allow-hosts-input"]').fill("host.docker.internal, localhost")
        await page.locator('[data-test="auth-authorizer-input"]').fill("Local smoke owner")
        await page.locator('[data-test="auth-notes-input"]').fill("仅只读验证；禁止真实生产攻击")
        async with page.expect_response(
            lambda r: f"/tasks/{SMOKE_TASK}/authorization" in r.url and r.request.method == "PUT"
        ) as response_info:
            await page.locator('[data-test="auth-save"]').click()
        save_response = await response_info.value
        save_status = save_response.status
        await page.wait_for_timeout(1600)
        await page.wait_for_selector('[data-test="authorization-summary"]', timeout=10000)
        saved_text = await page.locator('[data-test="authorization-summary"]').inner_text()
        await page.screenshot(path=str(OUT / "authorization-saved-smoke-task.png"))
        result = {
            "ok": "LOCAL-SMOKE-AUTH-UI-002" in saved_text and "host.docker.internal" in saved_text,
            "saveResponseStatus": save_status,
            "createDialog": create_summary,
            "existingTaskSummary": existing_summary_text,
            "savedSmokeSummary": saved_text,
            "browserLogs": logs[-20:],
            "screenshots": [
                str(OUT / "authorization-create-dialog.png"),
                str(OUT / "authorization-existing-task-dialog.png"),
                str(OUT / "authorization-saved-smoke-task.png"),
            ],
        }
        (OUT / "live-auth-verify.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        await browser.close()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] and create_summary["hasAuthorizationRefInput"] and create_summary["hasAllowHostsInput"] else 2


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
