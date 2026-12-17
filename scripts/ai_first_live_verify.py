"""Live-stack verification for the deployed AIAS containers (run inside ai-platform).

Authenticates to the HTTPS frontend, opens the real task detail page in
Chromium, checks that old task events render as real text, opens the task
conversation tab, and inspects live SSE headers/heartbeat.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import httpx
from playwright.async_api import async_playwright

BASE = os.getenv("AIAS_LIVE_BASE", "https://frontend")
TASK_ID = os.getenv("AIAS_LIVE_TASK", "78453fb2-4cdd-45b0-b457-b7eb70113d90")
USERNAME = os.getenv("AIAS_LIVE_USERNAME", "admin")
PASSWORD = os.getenv("ADMIN_PASSWORD", "")
EVIDENCE_DIR = Path(os.getenv("AIAS_LIVE_EVIDENCE_DIR", "/app/data/live-ai-first"))


async def main() -> int:
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    async with httpx.AsyncClient(verify=False, timeout=30.0) as client:
        token = os.getenv("AIAS_LIVE_TOKEN", "")
        refresh = os.getenv("AIAS_LIVE_REFRESH", "")
        if not token:
            login = await client.post(
                f"{BASE}/api/auth/login",
                json={"username": USERNAME, "password": PASSWORD},
            )
            login.raise_for_status()
            login_body = login.json()
            data = login_body.get("data") or {}
            token = str(data.get("accessToken") or "")
            refresh = str(data.get("refreshToken") or "")
        if not token:
            raise RuntimeError("login did not return accessToken")
        auth = {"Authorization": f"Bearer {token}"}
        task_res = await client.get(f"{BASE}/api/v1/tasks/{TASK_ID}", headers=auth)
        task_res.raise_for_status()
        task = (task_res.json().get("data") or {})
        messages_res = await client.get(
            f"{BASE}/api/v1/tasks/{TASK_ID}/messages?since=0&limit=100", headers=auth)
        messages_res.raise_for_status()
        messages_page = messages_res.json().get("data") or {}
        events_meta = await client.get(
            f"{BASE}/api/v1/tasks/{TASK_ID}/events?since=0", headers=auth)
        events_meta.raise_for_status()
        events_page = events_meta.json().get("data") or {}
        next_since = int(events_page.get("nextSince") or 0)

        # Live SSE through frontend nginx -> backend: verify headers and the
        # immediately flushed heartbeat (stream is deliberately bounded).
        sse: dict[str, object] = {}
        try:
            async with client.stream(
                "GET",
                f"{BASE}/api/v1/tasks/{TASK_ID}/events/stream?since={next_since}",
                headers={**auth, "Accept": "text/event-stream"},
                timeout=httpx.Timeout(8.0, connect=5.0),
            ) as stream:
                sse["status"] = stream.status_code
                sse["headers"] = {
                    key: value for key, value in stream.headers.items()
                    if key.lower() in ("content-type", "cache-control", "x-accel-buffering",
                                        "content-encoding", "transfer-encoding")
                }
                lines: list[str] = []
                async for line in stream.aiter_lines():
                    lines.append(line)
                    if line.startswith(":") or line.startswith("id:"):
                        break
                sse["first_lines"] = lines
        except httpx.ReadTimeout as exc:
            sse["timeout_after_heartbeat"] = str(exc)

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True, args=["--no-sandbox"])
        context = await browser.new_context(
            ignore_https_errors=True, viewport={"width": 1554, "height": 1090},
            locale="zh-CN",
        )
        await context.add_init_script(
            "(() => {"
            f" const token = {json.dumps(token)};"
            f" const refresh = {json.dumps(refresh)};"
            f" const username = {json.dumps(USERNAME)};"
            " sessionStorage.setItem('access_token', token);"
            " localStorage.setItem('sx_remember', '1');"
            " localStorage.setItem('refresh_token', refresh);"
            " sessionStorage.setItem('username', username);"
            " localStorage.setItem('username', username);"
            " })()",
        )
        page = await context.new_page()
        browser_logs: list[str] = []
        page.on("console", lambda msg: browser_logs.append(f"{msg.type}: {msg.text}"))
        await page.goto(f"{BASE}/tasks/{TASK_ID}", wait_until="networkidle", timeout=45000)
        await page.wait_for_selector(".detail-tab", timeout=15000)
        tabs = [t.strip() for t in await page.locator(".detail-tab").all_inner_texts()]
        title = await page.title()
        h1 = await page.locator(".page-title").first.inner_text()
        await page.wait_for_selector('[data-test="task-chat-window"]', timeout=15000)
        await page.get_by_role("tab", name="事件").click()
        await page.wait_for_selector(
            '[data-test="event-list"], [data-test="event-empty"]', timeout=15000)
        event_count = await page.locator('[data-test="event-list"] .event-card').count()
        event_stream_text = await page.locator(".event-stream").first.inner_text()
        dom_debug = await page.evaluate(
            """() => {
              const pick = (el) => {
                if (!el) return null;
                const s = getComputedStyle(el); const r = el.getBoundingClientRect();
                return { tag: el.tagName, cls: String(el.className || ''),
                  rect: [r.x, r.y, r.width, r.height], display: s.display,
                  height: s.height, minHeight: s.minHeight, maxHeight: s.maxHeight,
                  overflow: s.overflow, overflowY: s.overflowY, color: s.color,
                  background: s.backgroundColor, fontSize: s.fontSize,
                  lineHeight: s.lineHeight, visibility: s.visibility,
                  opacity: s.opacity, position: s.position, padding: s.padding,
                  whiteSpace: s.whiteSpace, flex: s.flex, alignItems: s.alignItems };
              };
              const list = document.querySelector('[data-test="event-list"]');
              const card = document.querySelector('[data-test="event-card"]');
              return { list: pick(list), card: pick(card),
                cardChildren: card ? Array.from(card.children).map(pick) : [],
                firstTitle: pick(card?.querySelector('.event-card__title')),
                firstSummary: pick(card?.querySelector('.event-summary')),
                cardHtml: card ? card.outerHTML.slice(0, 1800) : '',
                stylesheets: Array.from(document.styleSheets || []).length,
                rootVars: { text: getComputedStyle(document.documentElement).getPropertyValue('--text'),
                  text2: getComputedStyle(document.documentElement).getPropertyValue('--text-2'),
                  surface2: getComputedStyle(document.documentElement).getPropertyValue('--surface-2'),
                  line: getComputedStyle(document.documentElement).getPropertyValue('--line') } };
            }"""
        )
        # Open the first real event card and capture rendered text/payload.
        first_event_text = ""
        if event_count:
            first = page.locator('[data-test="event-list"] .event-card').first
            await first.locator("details").evaluate("(el) => el.open = true")
            first_event_text = (await first.inner_text())[:2500]
        await page.screenshot(
            path=str(EVIDENCE_DIR / "live-task-events.png"), full_page=False)
        layout_ok = bool(
            dom_debug.get("card")
            and dom_debug["card"].get("rect", [0, 0, 0, 0])[3] > 20
            and dom_debug.get("firstSummary")
            and dom_debug["firstSummary"].get("rect", [0, 0, 0, 0])[3] > 10
        )

        # The chat is an independent window that stays beside the task event
        # pane, not a detail tab and not mixed into the execution stream.
        chat_window = page.locator('[data-test="task-chat-window"]')
        await chat_window.locator('[data-test="task-conversation"]').wait_for(timeout=15000)
        await page.wait_for_timeout(800)
        conversation_text = await chat_window.inner_text()
        message_count = await chat_window.locator('[data-test="message-card"]').count()
        chat_trace_cards = await chat_window.locator(
            '.message-card.is-kind-tool_call, .message-card.is-kind-tool_result, '
            '.message-card.is-kind-assistant_text'
        ).count()
        chat_payload_blocks = await chat_window.locator('[data-test="message-payload"]').count()
        chat_open_with_events = await page.locator(
            '[data-test="event-list"], [data-test="event-empty"]'
        ).count() > 0 and await chat_window.count() == 1
        await chat_window.screenshot(path=str(EVIDENCE_DIR / "live-chat-window.png"))
        await page.screenshot(
            path=str(EVIDENCE_DIR / "live-task-conversation.png"), full_page=False)

        result = {
            "ok": True,
            "url": page.url,
            "title": title,
            "taskHeading": h1,
            "taskState": task.get("state"),
            "tabs": tabs,
            "chatIsIndependentWindow": True,
            "chatOpenWithTaskEvents": chat_open_with_events,
            "eventCountOnPage": event_count,
            "eventsApiTotal": events_page.get("total"),
            "eventsApiNextSince": next_since,
            "eventStreamTextChars": len(event_stream_text),
            "eventStreamContainsDashOnlyPlaceholders": event_stream_text.strip() == "—",
            "eventStreamFirstLines": event_stream_text.splitlines()[:18],
            "firstEventText": first_event_text,
            "domDebug": dom_debug,
            "eventCardLayoutOk": layout_ok,
            "conversationText": conversation_text[:1500],
            "conversationMessageCount": message_count,
            "chatTraceCards": chat_trace_cards,
            "chatPayloadBlocks": chat_payload_blocks,
            "messagesApi": messages_page,
            "sse": sse,
            "browserLogs": browser_logs[-25:],
            "screenshots": [
                str(EVIDENCE_DIR / "live-task-events.png"),
                str(EVIDENCE_DIR / "live-task-conversation.png"),
                str(EVIDENCE_DIR / "live-chat-window.png"),
            ],
        }
        (EVIDENCE_DIR / "live-verify.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        await browser.close()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if "对话" in tabs:
        return 2
    if (event_count <= 0 or event_stream_text.strip() in ("", "—") or not layout_ok
            or result["chatTraceCards"] != 0 or result["chatPayloadBlocks"] != 0
            or not result["chatOpenWithTaskEvents"]):
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
