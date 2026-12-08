"""
BrowserEngine：Playwright 按需拉起，采集 HAR/JS/XHR/WebSocket/截图/控制台日志。

设计：
- 单例 + Semaphore 严格串行（BROWSER_MAX_INSTANCES=1）
- 即启即关（每次 capture 拉起 browser，结束后关闭）
- 产物落盘 /app/data/artifacts/{task_id}/{capture_id}/
- 证据写 http_exchange，artifactPath 指向目录

资源限制（2 核 3.5G 环境）：
- --no-sandbox / --disable-dev-shm-usage / --disable-gpu
- mem_limit: 550m + shm_size: 256m（compose 已加）
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from pathlib import Path
from typing import Optional

from app.clients import backend as backend_client
from app.config import settings

logger = logging.getLogger(__name__)

ARTIFACT_ROOT = Path("/app/data/artifacts")
MAX_JS_FILES = 20
MAX_JS_BYTES = 200_000
MAX_XHR = 50
MAX_WS = 20
MAX_CONSOLE = 100

# M6.10: 动态 Hook 注入脚本（不破坏原页面，try/catch 包裹）
SENTINEL_HOOK_SCRIPT = r"""
(() => {
  if (window.__sentinel_hooks) return;
  const H = { fetch: [], xhr: [], crypto: [], storage: [], ws: [], eval: [], codec: [], cookie: [] };
  window.__sentinel_hooks = H;
  const MAX = 50;
  const safe = (fn) => { try { fn(); } catch (e) {} };

  // fetch
  const _fetch = window.fetch;
  if (_fetch) {
    window.fetch = function(input, init) {
      safe(() => {
        const url = typeof input === 'string' ? input : (input && input.url) || '';
        const method = (init && init.method) || (input && input.method) || 'GET';
        if (H.fetch.length < MAX) H.fetch.push({
          url: String(url).slice(0, 500),
          method: String(method).toUpperCase(),
          body: init && init.body ? String(init.body).slice(0, 500) : null,
          headers: init && init.headers ? Object.fromEntries(
            init.headers instanceof Headers ? init.headers.entries() : Object.entries(init.headers)
          ) : {},
        });
      });
      return _fetch.apply(this, arguments);
    };
  }

  // XHR
  const _open = XMLHttpRequest.prototype.open;
  const _send = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function(method, url) {
    safe(() => { this.__sentinel_meta = { method, url: String(url).slice(0, 500) }; });
    return _open.apply(this, arguments);
  };
  XMLHttpRequest.prototype.send = function(body) {
    safe(() => {
      if (this.__sentinel_meta && H.xhr.length < MAX) {
        H.xhr.push({
          url: this.__sentinel_meta.url,
          method: String(this.__sentinel_meta.method).toUpperCase(),
          body: body ? String(body).slice(0, 500) : null,
        });
      }
    });
    return _send.apply(this, arguments);
  };

  // crypto.subtle
  const _subtle = window.crypto && window.crypto.subtle;
  if (_subtle) {
    ['encrypt','decrypt','sign','digest','deriveKey','deriveBits'].forEach((name) => {
      const orig = _subtle[name];
      if (typeof orig !== 'function') return;
      _subtle[name] = function() {
        safe(() => {
          if (H.crypto.length < MAX) H.crypto.push({
            op: name,
            algo: arguments[0] && arguments[0].name ? arguments[0].name : 'unknown',
            ts: Date.now(),
          });
        });
        return orig.apply(this, arguments);
      };
    });
  }

  // localStorage.setItem
  const _setItem = Storage.prototype.setItem;
  Storage.prototype.setItem = function(k, v) {
    safe(() => {
      if (H.storage.length < MAX) H.storage.push({
        key: String(k).slice(0, 100),
        value: String(v).slice(0, 200),
        storage: this === window.localStorage ? 'local' : 'session',
      });
    });
    return _setItem.apply(this, arguments);
  };

  // WebSocket 帧（已有 page.on('websocket') 抓，这里补 JS 层 send 的 body）
  const _WS = window.WebSocket;
  if (_WS) {
    window.WebSocket = function(url, protocols) {
      const ws = new _WS(url, protocols);
      safe(() => {
        const _wsSend = ws.send;
        ws.send = function(data) {
          safe(() => {
            if (H.ws.length < MAX) H.ws.push({
              url: String(url).slice(0, 300),
              data: String(data).slice(0, 300),
              ts: Date.now(),
            });
          });
          return _wsSend.apply(this, arguments);
        };
      });
      return ws;
    };
    window.WebSocket.prototype = _WS.prototype;
  }

  // M6.10 扩展：eval / Function
  const _eval = window.eval;
  if (_eval) {
    window.eval = function(code) {
      safe(() => { if (H.eval.length < MAX) H.eval.push({ type: 'eval', code: String(code).slice(0, 300) }); });
      return _eval.apply(this, arguments);
    };
  }
  const _Function = window.Function;
  if (_Function) {
    const HookedFunction = function() {
      safe(() => {
        const body = arguments.length > 0 ? String(arguments[arguments.length - 1]) : '';
        if (H.eval.length < MAX) H.eval.push({ type: 'Function', body: body.slice(0, 300) });
      });
      return _Function.apply(this, arguments);
    };
    HookedFunction.prototype = _Function.prototype;
    window.Function = HookedFunction;
  }

  // M6.10 扩展：atob / btoa
  const _atob = window.atob, _btoa = window.btoa;
  if (_atob) {
    window.atob = function(s) {
      const r = _atob.call(this, s);
      safe(() => { if (H.codec.length < MAX) H.codec.push({ op: 'atob', in: String(s).slice(0, 100), out: String(r).slice(0, 100) }); });
      return r;
    };
  }
  if (_btoa) {
    window.btoa = function(s) {
      const r = _btoa.call(this, s);
      safe(() => { if (H.codec.length < MAX) H.codec.push({ op: 'btoa', in: String(s).slice(0, 100), out: String(r).slice(0, 100) }); });
      return r;
    };
  }

  // M6.10 扩展：crypto.getRandomValues
  if (window.crypto && window.crypto.getRandomValues) {
    const _grv = window.crypto.getRandomValues;
    window.crypto.getRandomValues = function(arr) {
      safe(() => { if (H.crypto.length < MAX) H.crypto.push({ op: 'getRandomValues', ts: Date.now() }); });
      return _grv.call(this, arr);
    };
  }

  // M6.10 扩展：document.cookie setter
  try {
    const desc = Object.getOwnPropertyDescriptor(Document.prototype, 'cookie');
    if (desc && desc.set) {
      Object.defineProperty(document, 'cookie', {
        get: desc.get,
        set: function(v) {
          safe(() => { if (H.cookie.length < MAX) H.cookie.push({ value: String(v).slice(0, 300) }); });
          return desc.set.call(this, v);
        },
        configurable: true,
      });
    }
  } catch (e) {}
})();
"""



def _browser_args() -> list:
    return [
        "--no-sandbox",
        "--disable-dev-shm-usage",
        "--disable-gpu",
        "--disable-software-rasterizer",
        "--disable-extensions",
        "--disable-background-networking",
        "--disable-default-apps",
        "--mute-audio",
    ]


def _legacy_task_id(v) -> int:
    raw = str(v or "").replace("-", "")
    if len(raw) >= 15 and all(c in "0123456789abcdefABCDEF" for c in raw):
        try:
            return int(raw[:15], 16)
        except ValueError:
            return 0
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


class BrowserEngine:
    def __init__(self):
        self._max_instances = max(1, int(getattr(settings, "browser_max_instances", 1) or 1))
        self._sem = asyncio.Semaphore(self._max_instances)
        self._playwright = None

    async def _ensure_playwright(self):
        if self._playwright is None:
            from playwright.async_api import async_playwright
            self._playwright = await async_playwright().start()
            logger.info("Playwright started (max_instances=%s)", self._max_instances)
        return self._playwright

    async def close(self):
        if self._playwright is not None:
            try:
                await self._playwright.stop()
            except Exception:
                pass
            self._playwright = None
            logger.info("Playwright stopped")

    async def capture(
        self,
        url: str,
        user_id: int = 0,
        task_id: str = "",
        session_id: Optional[str] = None,
        cookies: Optional[dict] = None,
        headers: Optional[dict] = None,
        wait_until: str = "domcontentloaded",
        capture_har: bool = True,
        capture_js: bool = True,
        capture_screenshot: bool = True,
        timeout: Optional[float] = None,
        proxy: Optional[str] = None,
        label: Optional[str] = None,
        evaluate: str = "",
    ) -> dict:
        if not url:
            return {"error": "url 为空"}
        async with self._sem:
            return await self._do_capture(
                url=url, user_id=user_id, task_id=task_id, session_id=session_id,
                cookies=cookies or {}, headers=headers or {},
                wait_until=wait_until, capture_har=capture_har, capture_js=capture_js,
                capture_screenshot=capture_screenshot, timeout=timeout,
                proxy=proxy, label=label, evaluate=evaluate,
            )

    async def _do_capture(self, url, user_id, task_id, session_id, cookies, headers,
                          wait_until, capture_har, capture_js, capture_screenshot,
                          timeout, proxy, label, evaluate="") -> dict:
        from playwright.async_api import Error as PWError, TimeoutError as PWTimeout

        started = time.time()
        capture_id = uuid.uuid4().hex[:12]
        base_dir = ARTIFACT_ROOT / str(task_id or "0") / capture_id
        base_dir.mkdir(parents=True, exist_ok=True)
        har_path = base_dir / "capture.har"
        screenshot_path = base_dir / "screenshot.png"

        timeout_sec = float(timeout or getattr(settings, "browser_timeout_seconds", 60) or 60)
        timeout_ms = int(timeout_sec * 1000)

        xhrs: list = []
        websockets: list = []
        console_logs: list = []
        dialog_messages: list = []
        evaluate_result = None
        js_urls: set = set()
        sourcemap_urls: set = set()

        browser = None
        context = None
        page = None
        nav_status = None
        final_url = url
        page_title = ""
        dom_html = ""
        error_msg = None
        # P1-9：必须在任何 try 之前初始化——浏览器启动/goto 抛异常时会直接跳到
        # 外层 except，再引用 hooks_data 就是 UnboundLocalError（真实 bug）。
        hooks_data = None

        try:
            pw = await self._ensure_playwright()
            browser = await pw.chromium.launch(headless=True, args=_browser_args())

            ctx_kwargs = {
                "extra_http_headers": headers or {},
                "viewport": {"width": 1366, "height": 768},
                "ignore_https_errors": True,
            }
            if capture_har:
                ctx_kwargs["record_har_path"] = str(har_path)
                ctx_kwargs["record_har_content"] = "embed"
            if proxy:
                ctx_kwargs["proxy"] = {"server": proxy}
            context = await browser.new_context(**ctx_kwargs)

            if cookies:
                try:
                    await context.add_cookies([
                        {"name": k, "value": str(v), "url": url}
                        for k, v in cookies.items()
                    ])
                except Exception as e:
                    logger.warning("add_cookies failed: %s", e)

            page = await context.new_page()

            # M6.10: 注入动态 Hook（fetch/XHR/crypto/localStorage/WebSocket）
            try:
                await page.add_init_script(SENTINEL_HOOK_SCRIPT)
            except Exception as e:
                logger.warning("hook script inject failed: %s", e)

            def _on_request(req):
                try:
                    if req.resource_type in ("xhr", "fetch"):
                        if len(xhrs) < MAX_XHR:
                            xhrs.append({
                                "method": req.method,
                                "url": req.url[:2048],
                                "resourceType": req.resource_type,
                            })
                except Exception:
                    pass

            def _on_response(resp):
                try:
                    u = resp.url
                    if u.endswith(".js.map") or ".js.map?" in u:
                        sourcemap_urls.add(u)
                    elif u.endswith(".js") or ".js?" in u:
                        js_urls.add(u)
                except Exception:
                    pass

            def _on_websocket(ws):
                try:
                    if len(websockets) >= MAX_WS:
                        return
                    info = {"url": ws.url, "sent": [], "received": []}
                    websockets.append(info)
                    ws.on("framesent", lambda p: info["sent"].append(str(p)[:500]) if len(info["sent"]) < 50 else None)
                    ws.on("framereceived", lambda p: info["received"].append(str(p)[:500]) if len(info["received"]) < 50 else None)
                except Exception:
                    pass

            def _on_console(msg):
                try:
                    if len(console_logs) < MAX_CONSOLE:
                        console_logs.append({"type": msg.type, "text": (msg.text or "")[:500]})
                except Exception:
                    pass

            async def _on_dialog(dialog):
                try:
                    if len(dialog_messages) < 50:
                        dialog_messages.append({
                            "type": dialog.type,
                            "message": (dialog.message or "")[:2000],
                        })
                    await dialog.dismiss()
                except Exception:
                    pass

            page.on("request", _on_request)
            page.on("response", _on_response)
            page.on("websocket", _on_websocket)
            page.on("console", _on_console)
            page.on("dialog", _on_dialog)

            try:
                nav_resp = await page.goto(url, wait_until=wait_until, timeout=timeout_ms)
                if nav_resp is not None:
                    nav_status = nav_resp.status
            except PWTimeout:
                error_msg = f"goto timeout after {timeout_sec}s"
            except PWError as e:
                error_msg = f"goto error: {e}"

            # 给 XHR/WebSocket 一点时间发出
            try:
                await page.wait_for_timeout(1500)
            except Exception:
                pass

            if evaluate:
                try:
                    evaluate_result = await page.evaluate(evaluate)
                    await page.wait_for_timeout(500)
                except Exception as e:  # noqa: BLE001
                    evaluate_result = {"error": f"{type(e).__name__}: {e}"}

            try:
                page_title = await page.title()
            except Exception:
                page_title = ""

            # M6.10: 取出 Hook 采集结果（在 try 外先置 None：异常路径也不会 UnboundLocal）
            hooks_data = None
            try:
                hooks_data = await page.evaluate("() => window.__sentinel_hooks || null")
            except Exception:
                hooks_data = None
            try:
                final_url = page.url
            except Exception:
                final_url = url
            try:
                dom_html = (await page.content())[:12000]
            except Exception:
                dom_html = ""

            if capture_screenshot:
                try:
                    await page.screenshot(path=str(screenshot_path), full_page=True)
                except Exception as e:
                    logger.warning("screenshot failed: %s", e)

            # 下载 JS 源码
            js_contents = {}
            if capture_js:
                targets = list(js_urls)[:MAX_JS_FILES]
                for js_url in targets:
                    try:
                        r = await context.request.get(js_url, timeout=8000)
                        if r.status == 200:
                            text = await r.text()
                            js_contents[js_url] = text[:MAX_JS_BYTES]
                    except Exception:
                        continue
                for i, (u, c) in enumerate(js_contents.items()):
                    try:
                        (base_dir / f"js_{i}.txt").write_text(
                            f"URL: {u}\n\n{c}", encoding="utf-8"
                        )
                    except Exception:
                        pass

        except Exception as e:
            logger.exception("browser capture failed")
            error_msg = error_msg or f"{type(e).__name__}: {e}"
            js_contents = {}
        finally:
            try:
                if context is not None:
                    await context.close()
            except Exception:
                pass
            try:
                if browser is not None:
                    await browser.close()
            except Exception:
                pass

        # 读 HAR
        har_summary = None
        if capture_har and har_path.exists():
            try:
                har_raw = json.loads(har_path.read_text(encoding="utf-8"))
                entries = har_raw.get("log", {}).get("entries", [])
                har_summary = {
                    "entryCount": len(entries),
                    "urls": [e.get("request", {}).get("url", "")[:512] for e in entries[:200]],
                }
            except Exception:
                har_summary = None

        elapsed_ms = int((time.time() - started) * 1000)
        result = {
            "status": nav_status,
            "title": page_title,
            "finalUrl": final_url,
            "domText": dom_html,
            "elapsedMs": elapsed_ms,
            "xhrCount": len(xhrs),
            "xhrs": xhrs,
            "websocketCount": len(websockets),
            "websockets": websockets,
            "consoleCount": len(console_logs),
            "consoleLogs": console_logs,
            "dialogCount": len(dialog_messages),
            "dialogs": dialog_messages,
            "evaluateResult": evaluate_result,
            "jsFileCount": len(js_urls),
            "jsFiles": list(js_urls)[:MAX_JS_FILES],
            "jsDownloadedCount": len(js_contents),
            # 直接给 LLM 一小段真实 JS；完整代码仍可通过 fetch_js_content 读取
            "jsContentSamples": {
                u: c[:6000] for u, c in list(js_contents.items())[:3]
            },
            "sourcemapCount": len(sourcemap_urls),
            "sourcemaps": list(sourcemap_urls)[:MAX_JS_FILES],
            "har": har_summary,
            "screenshot": str(screenshot_path) if screenshot_path.exists() else None,
            "artifactPath": str(base_dir),
            "hooks": hooks_data,
            "error": error_msg,
        }

        # M6.10: hooks 落盘
        if hooks_data:
            try:
                (base_dir / "hooks.json").write_text(
                    json.dumps(hooks_data, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            except Exception:
                pass

        # 写证据
        if user_id:
            try:
                payload = {
                    "taskId": _legacy_task_id(task_id),
                    "sessionId": session_id,
                    "label": label or f"browser:{url[:60]}",
                    "method": "GET",
                    "url": url,
                    "responseStatus": nav_status,
                    "elapsedMs": elapsed_ms,
                    "error": error_msg,
                    "artifactPath": result["artifactPath"],
                    "consoleLog": json.dumps(console_logs[:MAX_CONSOLE], ensure_ascii=False)[:100000],
                    "tags": ["browser", "capture"],
                }
                w = await backend_client.write_http_exchange(payload, user_id=user_id)
                if isinstance(w, dict) and "exchangeId" in w:
                    result["exchangeId"] = str(w["exchangeId"])
            except Exception:
                logger.exception("browser evidence write failed")

        return result


_engine: Optional[BrowserEngine] = None


def get_browser_engine() -> BrowserEngine:
    global _engine
    if _engine is None:
        _engine = BrowserEngine()
    return _engine


async def close_browser_engine() -> None:
    global _engine
    if _engine is not None:
        await _engine.close()
        _engine = None
