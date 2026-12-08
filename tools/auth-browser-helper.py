"""Windows 宿主机 Playwright 浏览器交接 helper（P2-07 模式 A）。

运行方式（宿主机，不在容器里）：

    python tools/auth-browser-helper.py

打开一个有头 Edge/Chromium 窗口，用户在窗口里**自己**输入账号密码；
helper 不做任何自动填写、不读取输入框内容、不保存凭据。
AIAS 容器通过 host.docker.internal:18800 调用它。

P2-07 新增：
- **任务绑定**：``/open`` 必须带 ``task_id``，``/status`` / ``/close`` 校验同一 ``task_id``，
  跨任务访问返回 403 —— 浏览器 session 只属于当前任务；
- **刷脸检测**：``/open`` / ``/status`` 返回 ``biometric_detected``（页面文本命中
  ``AUTH_HELPER_BIOMETRIC_MARKERS`` 时为 true），AI 侧据此进入 blocked_biometric；
- 仍然只用 stdlib + playwright，不引入新依赖。

线程模型：Playwright 的 sync API 绑定创建它的线程，因此默认用**单线程** HTTPServer
（``AUTH_HELPER_CONCURRENCY=thread`` 可切回多线程，仅在确认无并发会话时使用）。
"""
from __future__ import annotations

import json
import os
import threading
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from typing import Any

HOST = os.getenv("AUTH_HELPER_HOST", "0.0.0.0")
PORT = int(os.getenv("AUTH_HELPER_PORT", "18800"))
# 空字符串 = 用 Playwright 自带 chromium（容器/无 Edge 环境）；Windows 宿主机默认 msedge
BROWSER_CHANNEL = os.getenv("AUTH_HELPER_CHANNEL", "msedge")
CONCURRENCY = os.getenv("AUTH_HELPER_CONCURRENCY", "serial").lower()
# 有头/无头：容器里靠 Xvfb 提供 DISPLAY，仍用有头模式以便 noVNC 看到窗口
HEADLESS = (os.getenv("AUTH_HELPER_HEADLESS") or "0") not in ("0", "false", "False")
# 额外 Chromium 启动参数（容器以 root 运行时需要 --no-sandbox）
LAUNCH_ARGS = [a.strip() for a in (os.getenv("AUTH_HELPER_LAUNCH_ARGS") or "").split(",") if a.strip()]

# 刷脸/活体 markers：与 adapter 的 browser.biometric_markers 同义
DEFAULT_MARKERS = ["刷脸", "人脸", "人脸识别", "face", "liveness", "活体", "面容"]
TEXT_LIMIT = 20000

_playwright = None
_browser = None
_sessions: dict[str, dict[str, Any]] = {}
_lock = threading.Lock()


class HelperError(Exception):
    """带 HTTP 状态码的 helper 错误（400 缺参 / 403 跨任务 / 404 未知 session）。"""

    def __init__(self, message: str, status: int = 400):
        self.status = status
        super().__init__(message)


def markers() -> list[str]:
    raw = os.getenv("AUTH_HELPER_BIOMETRIC_MARKERS")
    if not raw:
        return list(DEFAULT_MARKERS)
    return [item.strip() for item in raw.split(",") if item.strip()]


def _ensure_browser():
    """懒加载 playwright：没装 playwright 时至少 /health 可用。"""
    global _playwright, _browser
    if _browser is not None:
        return _browser
    from playwright.sync_api import sync_playwright  # 局部导入，避免无 playwright 环境直接崩

    _playwright = sync_playwright().start()
    _browser = _playwright.chromium.launch(
        headless=HEADLESS,
        channel=BROWSER_CHANNEL or None,
        args=LAUNCH_ARGS or None,
    )
    return _browser


def _page_text(page) -> str:
    try:
        return (page.inner_text("body") or "")[:TEXT_LIMIT]
    except Exception:  # noqa: BLE001 页面还没 ready / 空 body
        return ""


def _biometric_hits(page) -> list[str]:
    text = _page_text(page).lower()
    if not text:
        return []
    return sorted({m for m in markers() if m.lower() in text})


def _require_task(body: dict[str, Any]) -> str:
    task_id = str(body.get("task_id") or body.get("taskId") or "").strip()
    if not task_id:
        raise HelperError("缺少 task_id：浏览器 session 必须绑定任务", status=400)
    return task_id


def _open(body: dict[str, Any]) -> dict[str, Any]:
    task_id = _require_task(body)
    url = str(body.get("url") or "about:blank")
    browser = _ensure_browser()
    context = browser.new_context()
    page = context.new_page()
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    session_id = uuid.uuid4().hex
    hits = _biometric_hits(page)
    with _lock:
        _sessions[session_id] = {
            "context": context,
            "page": page,
            "url": url,
            "task_id": task_id,
        }
    return {
        "session_id": session_id,
        "task_id": task_id,
        "url": page.url,
        "title": page.title(),
        "biometric_detected": bool(hits),
        "biometric_hits": hits,
    }


def _session(session_id: str, task_id: str) -> dict[str, Any]:
    with _lock:
        session = _sessions.get(session_id)
    if not session:
        raise HelperError("unknown session", status=404)
    if session["task_id"] != task_id:
        raise HelperError("session 属于其他任务，禁止跨任务使用", status=403)
    return session


def _status(body: dict[str, Any]) -> dict[str, Any]:
    task_id = _require_task(body)
    session_id = str(body.get("session_id") or "")
    if not session_id:
        raise HelperError("缺少 session_id", status=400)
    session = _session(session_id, task_id)
    page = session["page"]
    hits = _biometric_hits(page)
    return {
        "ok": True,
        "session_id": session_id,
        "task_id": task_id,
        "url": page.url,
        "title": page.title(),
        "cookie_count": len(session["context"].cookies()),
        "cookies": session["context"].cookies(),
        "biometric_detected": bool(hits),
        "biometric_hits": hits,
    }


def _close(body: dict[str, Any]) -> dict[str, Any]:
    task_id = _require_task(body)
    session_id = str(body.get("session_id") or "")
    if not session_id:
        raise HelperError("缺少 session_id", status=400)
    session = _session(session_id, task_id)
    with _lock:
        _sessions.pop(session_id, None)
    session["context"].close()
    return {"ok": True, "session_id": session_id, "task_id": task_id}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args):  # noqa: D401 静默默认访问日志
        return

    def _json(self, code: int, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        data = json.loads(self.rfile.read(length) or b"{}")
        return data if isinstance(data, dict) else {}

    def do_GET(self):
        if self.path.split("?")[0] == "/health":
            with _lock:
                count = len(_sessions)
            self._json(200, {
                "ok": True,
                "service": "auth-browser-helper",
                "sessions": count,
                "biometric_markers": markers(),
                "task_bound": True,
            })
        else:
            self._json(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        try:
            body = self._body()
            path = self.path.split("?")[0]
            if path == "/open":
                self._json(200, {"ok": True, **_open(body)})
            elif path == "/status":
                self._json(200, _status(body))
            elif path == "/close":
                self._json(200, _close(body))
            else:
                self._json(404, {"ok": False, "error": "not found"})
        except HelperError as exc:
            self._json(exc.status, {"ok": False, "error": str(exc)})
        except Exception as exc:  # noqa: BLE001 任何异常都返回结构化错误
            self._json(500, {"ok": False, "error": str(exc)[:300]})


def main() -> None:
    server_cls = ThreadingHTTPServer if CONCURRENCY == "thread" else HTTPServer
    server = server_cls((HOST, PORT), Handler)
    print(f"auth-browser-helper listening on http://{HOST}:{PORT} (concurrency={CONCURRENCY})")
    server.serve_forever()


if __name__ == "__main__":
    main()
