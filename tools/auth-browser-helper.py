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

import base64
import hashlib
import json
import os
import concurrent.futures
import re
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
SCREEN_STATE = os.getenv("AUTH_HELPER_SCREEN_STATE") or "/tmp/aias_screen_state.json"
# 2A/T4：storage_state 按 label 分文件（同站多账号互不覆盖）
SCREEN_STATE_DIR = os.path.dirname(SCREEN_STATE) or "/tmp"
DEFAULT_LABEL = "primary"
LABEL_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,15}$")
MAX_SCREEN_LABELS = int(os.getenv("AUTH_HELPER_MAX_LABELS", "4") or 4)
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


_headless_playwright = None
_headless_browser = None


def _ensure_headless():
    """验证码探测/取图/回填专用：headless chromium。

    为什么不复用 _ensure_browser()：那是给 noVNC 看的有头窗口（依赖 Xvfb/DISPLAY）。
    容器里 X server 不可用时（实测发生过），有头启动会直接失败，
    但"渲染 + 截图取验证码"根本不需要人看见浏览器窗口 —— headless 更稳。
    """
    global _headless_playwright, _headless_browser
    if _headless_browser is not None:
        return _headless_browser
    from playwright.sync_api import sync_playwright  # 局部导入
    _headless_playwright = sync_playwright().start()
    _headless_browser = _headless_playwright.chromium.launch(
        headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
    return _headless_browser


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


# ---------------------------------------------------------------------------
# 验证码人工接管（C-01..C-05）
#
# 边界（用户明确要求）：只服务"验证码/登录"这一件事，不参与扫描渗透主链路；
# 所有端点都要求 task_id，复用 _session 的跨任务 403；不改 /open /status /close 语义。
# ---------------------------------------------------------------------------

# 在页面里跑的探测脚本：只读 DOM，不发网络请求。
PROBE_JS = r"""
(() => {
  // shadow DOM 穿透遍历：金智/antd 这类页面把 input 放在自定义组件的 shadow root 里，
  // document.querySelectorAll('input') 会返回 0 个（实测 dlmu 就是这样）。
  const all = (sel) => {
    const out = [];
    const walk = (root, d) => {
      if (d > 8) return;
      root.querySelectorAll(sel).forEach((e) => out.push(e));
      root.querySelectorAll('*').forEach((e) => { if (e.shadowRoot) walk(e.shadowRoot, d + 1); });
    };
    walk(document, 0);
    return out;
  };
  const labelOf = (el) => {
    const byFor = el.id ? document.querySelector(`label[for="${el.id}"]`) : null;
    const wrap = el.closest ? el.closest('label') : null;
    return ((byFor && byFor.innerText) || (wrap && wrap.innerText) || '').trim().slice(0, 60);
  };
  const visible = (el) => {
    const r = el.getBoundingClientRect();
    const st = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && st.display !== 'none' && st.visibility !== 'hidden';
  };
  const inputs = all('input,select,textarea').filter((el) => el.type !== 'hidden').slice(0, 60).map((el) => {
    const base = {
      name: el.name || '', id: el.id || '', type: (el.type || el.tagName || '').toLowerCase(),
      placeholder: el.getAttribute('placeholder') || '', label: labelOf(el),
      required: !!el.required, visible: visible(el), autocomplete: el.getAttribute('autocomplete') || '',
    };
    // 2A/T3：<select> 的选项文案要带出来，否则第二步（安全问题这类）只能靠猜。
    if (String(el.tagName).toLowerCase() === 'select') {
      base.options = Array.from(el.options || []).map((o) => (o.text || '').trim().slice(0, 40)).slice(0, 12);
    }
    return base;
  });
  const hidden = all('input[type=hidden]').slice(0, 40).map((el) => ({
    name: el.name || '', id: el.id || '', has_value: !!(el.value || '').length }));
  const forms = all('form').slice(0, 10).map((f) => ({
    action: f.getAttribute('action') || '', method: (f.getAttribute('method') || 'get').toLowerCase() }));

  // 角色推断：不靠固定字段名，靠 type + 语义关键词（学号/手机/邮箱/用户名都算 username）
  const roleOf = (i) => {
    const hay = (i.name + ' ' + i.id + ' ' + i.placeholder + ' ' + i.label).toLowerCase();
    if (i.type === 'password') return 'password';
    if (/captcha|verify|vcode|checkcode|captcha_code/.test(hay)) return 'captcha';
    if (/user|account|login|name|email|mobile|phone|xh|gh|学号|工号|账号|用户名|邮箱|手机/.test(hay)) return 'username';
    return 'other';
  };
  const roles = {};
  inputs.forEach((i) => {
    const r = roleOf(i);
    if (r !== 'other' && !roles[r]) {
      roles[r] = i.id ? '#' + i.id : (i.name ? `input[name="${i.name}"]` : `input[type="${i.type}"]`);
    }
  });
  if (!roles.password) {
    const pw = all('input[type=password]')[0];
    if (pw) roles.password = pw.id ? '#' + pw.id : 'input[type=password]';
  }

  // 提交按钮：id/class/文案（定位用）
  // 同时保留"所有可见按钮"给 LLM 分析用（它要能区分 忘记密码/注册/第三方登录）
  const allBtns = all('button, a').filter(visible).slice(0, 12);
  const btns = allBtns.filter((b) => {
    const t = (b.innerText || '').trim();
    return /登录|登 录|sign in|login|submit/i.test(t) || /submit|login-button/i.test((b.id || '') + ' ' + (b.className || ''));
  });
  const visibleBtn = btns.filter(visible)[0] || btns[0];
  let submitSel = '';
  if (visibleBtn) submitSel = visibleBtn.id ? '#' + visibleBtn.id : '';

  // 验证码线索
  const imgs = all('img').map((el) => ({
    src: el.currentSrc || el.src || '', id: el.id || '', cls: String(el.className || ''),
    alt: el.getAttribute('alt') || '', visible: visible(el) }));
  const capImgs = imgs.filter((i) => /captcha|verify|code|kaptcha|vcode/i.test(i.src + i.id + i.cls + i.alt));
  const canvas = all('canvas').map((c) => ({ id: c.id || '', cls: String(c.className || ''), visible: visible(c) }));
  const iframes = all('iframe').map((f) => ({ src: f.src || '', id: f.id || '', cls: String(f.className || '') }))
    .filter((f) => /recaptcha|hcaptcha|geetest|turnstile|captcha/i.test(f.src + f.id + f.cls));
  const capInputHay = (i) => ((i.name || '') + ' ' + (i.id || '') + ' ' +
                              (i.getAttribute('placeholder') || '')).toLowerCase();
  // 2A/T3：先按强关键词找（captcha/verify/vcode/kaptcha），"code" 只能兜底 ——
  // 多步站点的 email_code 里也有 code，按旧正则会把邮箱码当成图形码输入框。
  const capInput = all('input').find((i) => /captcha|verify|vcode|kaptcha/.test(capInputHay(i)))
    || all('input').find((i) => /code/.test(capInputHay(i)));
  // 2A/T3：验证码"形态"只按**可见**元素判 —— 多步站点把第二步的验证码 img 放在
  // hidden 的 section 里，第一步探测也会看到它；按不可见元素判成 image 会让
  // "第一步提交"被 captcha_required 挡住（实测 auth-lab 就是这样）。
  const visCapImgs = capImgs.filter((i) => i.visible);
  const visCanvas = canvas.filter((c) => c.visible);

  const html = document.documentElement ? document.documentElement.outerHTML : '';
  const hints = [];
  [['croypto', /login-croypto|croypto/i], ['encrypt', /encrypt|rsa|publicKey|sm2|sm4/i],
   ['lt', /\blt\b|login.?ticket/i], ['execution', /execution|csrf|_token/i],
   ['risk', /riskSystemSwitch|riskMessage|captchaVendor/i]]
    .forEach(([name, re]) => { if (re.test(html)) hints.push(name); });

  return {
    url: location.href, title: document.title, forms, inputs, hidden, roles,
    buttons: allBtns.map((b) => ({ tag: b.tagName.toLowerCase(),
      text: (b.innerText || '').trim().slice(0, 20), id: b.id || '',
      cls: String(b.className || '').slice(0, 60), type: b.getAttribute('type') || '',
      visible: visible(b) })),
    submit: { selector: submitSel, text: visibleBtn ? (visibleBtn.innerText || '').trim().slice(0, 20) : '' },
    has_password: inputs.some((i) => i.type === 'password'),
    captcha: {
      imgs: capImgs.slice(0, 5), canvas: canvas.slice(0, 5), iframes: iframes.slice(0, 5),
      input_selector: capInput ? (capInput.id ? '#' + capInput.id : `input[name="${capInput.name}"]`) : '',
      input_visible: capInput ? visible(capInput) : false,
      kind: iframes.length ? 'third_party' : (visCapImgs.length || visCanvas.length ? 'image' : 'none'),
      hidden_kind: (!visCapImgs.length && !visCanvas.length && (capImgs.length || canvas.length))
        ? 'image' : 'none',
    },
    hints,
    csrf: all('input[type=hidden]').filter((e) => /execution|_token|lt|csrf/i.test((e.name || '') + (e.id || '')))
      .map((e) => ({ name: e.name || e.id, len: (e.value || '').length })),
    body_text_head: (document.body ? document.body.innerText : '').replace(/\s+/g, ' ').slice(0, 300),
  };
})()
"""


def _tier_of(info: dict[str, Any]) -> tuple[str, list[str]]:
    """三级 + 可复核理由。判据全部来自渲染后的 DOM，不看站点名。"""
    reasons: list[str] = []
    captcha = info.get("captcha") or {}
    roles = info.get("roles") or {}
    if captcha.get("kind") == "third_party":
        reasons.append("检测到第三方验证码 iframe（recaptcha/geetest/turnstile）→ 只能人做")
        return "captcha_hard", reasons
    if not info.get("has_password") and not roles.get("password"):
        if info.get("inputs"):
            reasons.append("有输入框但无密码框 → 多步登录或非密码流")
            return "http_form", reasons
        reasons.append("渲染后未发现任何登录输入框（可能是纯前端路由/需交互）")
        return "none", reasons
    hints = set(info.get("hints") or [])
    if {"croypto", "encrypt"} & hints:
        reasons.append("密码框存在且页面有前端加密线索（croypto/encrypt）→ 必须浏览器内提交")
        return "browser_rendered", reasons
    reasons.append("密码框存在且无前端加密 → HTTP 直连或浏览器提交均可")
    return "http_form", reasons


def _new_page(url: str):
    # 验证码链路一律用 headless：不依赖 X server，也不需要人看窗口
    browser = _ensure_headless()
    context = browser.new_context(ignore_https_errors=True)
    page = context.new_page()
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    return context, page


def _probe(body: dict[str, Any]) -> dict[str, Any]:
    """给 URL → 渲染 → 登录面清单 + 分级。只读，不提交任何表单。"""
    task_id = _require_task(body)
    url = str(body.get("url") or "").strip()
    if not url:
        raise HelperError("missing url", status=400)
    settle_ms = int(body.get("settle_ms") or 1500)
    context, page = _new_page(url)
    try:
        try:
            page.wait_for_load_state("networkidle", timeout=settle_ms)
        except Exception:  # noqa: BLE001 页面有轮询时不要卡死
            pass
        info = page.evaluate(PROBE_JS)
        tier, reasons = _tier_of(info)
        session_id = uuid.uuid4().hex
        with _lock:
            _sessions[session_id] = {"context": context, "page": page,
                                     "url": page.url, "task_id": task_id,
                                     "captcha_kind": (info.get("captcha") or {}).get("kind") or "none",
                                     "captcha_input_visible": bool(
                                         (info.get("captcha") or {}).get("input_visible"))}
    except Exception:
        context.close()
        raise
    payload = {"session_id": session_id, "task_id": task_id,
               "requested_url": url, "final_url": page.url, "tier": tier, "reasons": reasons,
               "has_password": info.get("has_password")}
    payload.update({k: info.get(k) for k in
                    ("title", "forms", "inputs", "hidden", "captcha", "hints", "body_text_head",
                     "roles", "submit", "csrf", "buttons")})
    return payload


def _pick_captcha_selector(page) -> str:
    """离验证码输入框最近的图优先，其次全局 captcha 图，最后 canvas。"""
    try:
        return page.evaluate(r"""
        (() => {
          const score = (el) => {
            const s = (el.currentSrc || el.src || '') + ' ' + (el.id||'') + ' ' +
                      (el.className||'') + ' ' + (el.getAttribute('alt')||'');
            return /captcha|verify|code|kaptcha|vcode|check/i.test(s) ? 1 : 0;
          };
          const inputs = Array.from(document.querySelectorAll('input')).filter(
            (i) => /captcha|verify|vcode|code/i.test((i.name||'') + (i.id||'') +
                   (i.getAttribute('placeholder')||'')));
          for (const inp of inputs) {
            const scope = inp.closest('form') || inp.parentElement || document;
            const img = Array.from(scope.querySelectorAll('img')).sort((a,b)=>score(b)-score(a))[0];
            if (img && score(img)) { img.setAttribute('data-aias-captcha','1'); return '[data-aias-captcha="1"]'; }
          }
          const img = Array.from(document.querySelectorAll('img')).sort((a,b)=>score(b)-score(a))[0];
          if (img && score(img)) { img.setAttribute('data-aias-captcha','1'); return '[data-aias-captcha="1"]'; }
          const canvas = document.querySelector('canvas');
          if (canvas) { canvas.setAttribute('data-aias-captcha','1'); return '[data-aias-captcha="1"]'; }
          return '';
        })()
        """) or ""
    except Exception:  # noqa: BLE001
        return ""


_screen_pw = None
_screen_browser = None
# 2A/T4：一个 label 一套 context（同站不同账号必须互不覆盖）。
# label -> {"context", "page", "state", "task_id", "url"}
_screen_contexts: dict[str, dict[str, Any]] = {}
_screen_lock = threading.Lock()
# Playwright Sync 对象跟线程绑定：必须由一个**长期存活**的线程创建并持有。
# 用一次性 threading.Thread 会让对象随线程退出而失效，下次调用报
# "cannot switch to a different thread (which happens to have exited)"（用户实测）。
_SCREEN_EXECUTOR = concurrent.futures.ThreadPoolExecutor(
    max_workers=1, thread_name_prefix="screen")


def _screen_call(fn, *args, timeout: int = 120):
    """把 screen 相关操作投递到同一个线程执行，保证 Playwright 对象始终在同一线程。"""
    future = _SCREEN_EXECUTOR.submit(fn, *args)
    return future.result(timeout=timeout)


def _normalize_label(body: dict[str, Any]) -> str:
    """label 规则（任务书 §5 已定）：^[a-z0-9][a-z0-9-]{0,15}$，默认 primary。"""
    raw = str(body.get("label") or "").strip().lower()
    if not raw:
        return DEFAULT_LABEL
    if not LABEL_RE.match(raw):
        raise HelperError(
            "label 只允许 ^[a-z0-9][a-z0-9-]{0,15}$（例如 primary / alice / bob）", status=400)
    return raw


def _screen_state_path(label: str) -> str:
    return os.path.join(SCREEN_STATE_DIR, f"aias_screen_state_{label}.json")


def _screen_labels() -> list[str]:
    with _screen_lock:
        return sorted(_screen_contexts)


def _migrate_legacy_state() -> None:
    """老版本只有一个 /tmp/aias_screen_state.json；第一次按 label 用时迁给 primary。"""
    target = _screen_state_path(DEFAULT_LABEL)
    try:
        if os.path.exists(SCREEN_STATE) and not os.path.exists(target):
            os.replace(SCREEN_STATE, target)
    except OSError:
        pass


def _show_screen_sync(label: str, url: str) -> dict[str, Any]:
    """在**独立线程 + 独立 playwright 实例**里开有头窗口（按 label 各一套 context）。

    为什么必须独立（实测教训）：
      直接在当前请求线程复用 _ensure_browser() 会触发
      "It looks like you are using Playwright Sync API inside the asyncio loop"，
      而且会把全局 playwright 状态搞坏 —— 之后连 /probe 都 500（用户看到"AI 服务暂不可用"）。
      这里用单独的 playwright + 单独线程，和 headless 探测彻底隔离。

    为什么按 label 分 context（2A/T4）：
      同站两个账号（alice/bob）共用一个 context 时 cookie 会互相覆盖，
      越权判定直接失真；所以 context 与 storage_state 都按 label 隔离。
    """
    global _screen_pw, _screen_browser
    from playwright.sync_api import sync_playwright

    state_path = _screen_state_path(label)
    # 浏览器/上下文可能已被关闭（TargetClosedError），这里整体重建而不是复用死对象
    try:
        alive = _screen_browser is not None and _screen_browser.is_connected()
    except Exception:  # noqa: BLE001
        alive = False
    if not alive:
        _screen_pw = sync_playwright().start()
        _screen_browser = _screen_pw.chromium.launch(
            headless=False, args=LAUNCH_ARGS or ["--no-sandbox", "--disable-dev-shm-usage"])
        with _screen_lock:
            _screen_contexts.clear()
    entry = _screen_contexts.get(label)
    if entry is not None:
        try:
            if entry["context"].pages is None:
                entry = None
        except Exception:  # noqa: BLE001 context 已关闭
            entry = None
    if entry is None:
        kwargs = {"viewport": {"width": 1440, "height": 900}, "ignore_https_errors": True}
        if os.path.exists(state_path):
            kwargs["storage_state"] = state_path
        context = _screen_browser.new_context(**kwargs)
        entry = {"context": context, "page": None, "state": state_path,
                 "task_id": "", "url": ""}
        with _screen_lock:
            _screen_contexts[label] = entry
    page = entry.get("page")
    if page is None or page.is_closed():
        page = entry["context"].new_page()
        entry["page"] = page
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    try:
        page.wait_for_load_state("networkidle", timeout=3000)
    except Exception:  # noqa: BLE001
        pass
    page.bring_to_front()
    try:
        entry["context"].storage_state(path=state_path)
    except Exception:  # noqa: BLE001 持久化失败不影响本次打开
        pass
    entry["url"] = page.url
    return {"ok": True, "label": label, "session_id": f"screen-login-{label}",
            "url": page.url, "title": page.title(), "visible": True, "novnc": True,
            "labels": _screen_labels()}


def _show_screen(body: dict[str, Any]) -> dict[str, Any]:
    """在有头浏览器里打开登录页，让 noVNC 真的看得见、人可以直接操作。

    body:
      url      必填
      label    primary / alice / bob …（默认 primary）
      create   true 时"新建"语义：label 已存在就拒绝（覆盖会让越权判定失真）；
               默认 false = 已存在就复用同一套 context（重新打开页面不算新会话）
    """
    url = str(body.get("url") or "").strip()
    if not url.startswith("http"):
        raise HelperError("url 必填且必须是绝对地址", status=400)
    label = _normalize_label(body)
    create = bool(body.get("create"))
    exists = label in _screen_contexts
    if create and exists:
        raise HelperError(
            f"label_exists: 画面会话 {label} 已存在（覆盖会让越权判定失真）；"
            f"换个 label，或先 /screen/close 删除。当前：{_screen_labels()}", status=409)
    if not exists and len(_screen_contexts) >= MAX_SCREEN_LABELS:
        raise HelperError(
            f"too_many_labels: 画面会话上限 {MAX_SCREEN_LABELS} 个，当前 {_screen_labels()}；"
            f"先删除一个（POST /screen/close {{\"label\": \"...\"}}）再建", status=409)
    _migrate_legacy_state()
    try:
        return _screen_call(_show_screen_sync, label, url, timeout=120)
    except concurrent.futures.TimeoutError:
        return {"ok": False, "error": "screen_timeout", "reason": "有头窗口 120s 内没有打开"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": "screen_failed",
                "reason": f"{type(exc).__name__}: {str(exc)[:200]}"}


def _restore_screen_context(label: str) -> bool:
    """从该 label 的 storage_state 恢复画面上下文（容器重启后 cookie 不丢）。"""
    global _screen_pw, _screen_browser
    state_path = _screen_state_path(label)
    if not os.path.exists(state_path):
        return False
    try:
        from playwright.sync_api import sync_playwright

        if _screen_browser is None or not _screen_browser.is_connected():
            _screen_pw = sync_playwright().start()
            _screen_browser = _screen_pw.chromium.launch(
                headless=False, args=LAUNCH_ARGS or ["--no-sandbox", "--disable-dev-shm-usage"])
        context = _screen_browser.new_context(
            viewport={"width": 1440, "height": 900}, ignore_https_errors=True,
            storage_state=state_path)
        page = context.new_page()
        with _screen_lock:
            _screen_contexts[label] = {"context": context, "page": page, "state": state_path,
                                       "task_id": "", "url": "", "restored": True}
        return True
    except Exception:  # noqa: BLE001
        return False


def _screen_cookies_sync(label: str, full: bool, url: str = "") -> dict[str, Any]:
    entry = _screen_contexts.get(label)
    if entry is None:
        # 老版本只留一个 /tmp/aias_screen_state.json：取 cookie 前也做一次迁移，
        # 否则"升级后没重新打开画面"会报 no_screen（cookie 其实还在文件里）。
        _migrate_legacy_state()
    if entry is None and not _restore_screen_context(label):
        return {"ok": False, "error": "no_screen", "label": label,
                "reason": f"label={label} 还没有打开过真实画面（先 /screen/show 带 label）",
                "labels": _screen_labels()}
    entry = _screen_contexts.get(label) or {}
    context = entry.get("context")
    page = entry.get("page")
    if context is None:
        return {"ok": False, "error": "no_screen", "label": label, "labels": _screen_labels()}
    try:
        context.storage_state(path=_screen_state_path(label))
    except Exception:  # noqa: BLE001
        pass
    cookies = context.cookies()
    # 同一浏览器上下文里会累积多个站点的 cookie（实测 dlmu 与 gitee 混在一起）。
    # 落库前按目标域名过滤，否则请求会带上无关 cookie，容易被风控当成异常。
    if url:
        try:
            from urllib.parse import urlparse

            host = (urlparse(url).hostname or "").lower()

            def keep(c: dict) -> bool:
                domain = str(c.get("domain") or "").lstrip(".").lower()
                if not domain:
                    return True
                return host == domain or host.endswith("." + domain) or domain.endswith(host)

            cookies = [c for c in cookies if keep(c)]
        except Exception:  # noqa: BLE001 过滤失败就不过滤，别把功能弄坏
            pass
    page_url = title = ""
    try:
        page_url = page.url if page is not None else ""
        title = page.title() if page is not None else ""
    except Exception:  # noqa: BLE001
        pass
    out = []
    for c in cookies:
        item = {"name": c.get("name"), "domain": c.get("domain"), "path": c.get("path"),
                "httpOnly": c.get("httpOnly"), "secure": c.get("secure"),
                "expires": c.get("expires")}
        if full:
            item["value"] = c.get("value")
        out.append(item)
    return {"ok": True, "label": label, "count": len(cookies), "cookies": out,
            "url": page_url, "title": title, "names": [c.get("name") for c in cookies],
            "storage_state": _screen_state_path(label), "labels": _screen_labels()}


def _screen_cookies(body: dict[str, Any]) -> dict[str, Any]:
    """把有头窗口里当前的 cookie 交出来（人已经在 noVNC 里登录完成时用）。"""
    label = _normalize_label(body)
    try:
        return _screen_call(_screen_cookies_sync, label, bool(body.get("full")),
                            str(body.get("url") or ""), timeout=60)
    except concurrent.futures.TimeoutError:
        return {"ok": False, "error": "cookie_timeout", "label": label}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": "cookie_failed", "label": label, "reason": str(exc)[:200]}


def _screen_close_sync(label: str) -> dict[str, Any]:
    with _screen_lock:
        entry = _screen_contexts.pop(label, None)
    closed = False
    if entry is not None:
        try:
            entry["context"].close()
            closed = True
        except Exception:  # noqa: BLE001 已经关了也算关
            closed = True
    state_path = _screen_state_path(label)
    removed = False
    if os.path.exists(state_path):
        try:
            os.remove(state_path)
            removed = True
        except OSError:
            removed = False
    return {"ok": True, "label": label, "closed": closed, "storage_removed": removed,
            "storage_state": state_path, "labels": _screen_labels()}


def _screen_close(body: dict[str, Any]) -> dict[str, Any]:
    """删除一个 label：释放 context + 删除对应 storage_state 文件（不影响其它 label）。"""
    label = _normalize_label(body)
    if label not in _screen_contexts and not os.path.exists(_screen_state_path(label)):
        raise HelperError(
            f"unknown label: {label}（当前 {_screen_labels()}）", status=404)
    try:
        return _screen_call(_screen_close_sync, label, timeout=60)
    except concurrent.futures.TimeoutError:
        return {"ok": False, "error": "close_timeout", "label": label}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": "close_failed", "label": label, "reason": str(exc)[:200]}


def _refresh(body: dict[str, Any]) -> dict[str, Any]:
    """在**同一个浏览器会话**里重新解析当前页（可选重新加载）。

    为什么必须复用 session（实测教训）：
      用户连续登录失败后，站点才下发图形验证码。而 /probe 每次 new_context()，
      不带 cookie、也没有失败计数 —— 站点认为"这是全新访客"，验证码不会出现。
      所以"重置本步"用 probe 永远探测不到验证码，必须 reload 同一个 page。

    2A/T3 为什么默认**不** reload（实测教训）：
      多步登录的第二步是前端异步切换出来的，page.goto() 会把页面打回第一步，
      于是"提交后自动发现第二步字段"永远发现不了（auth-lab 实测）。
      所以 reload 改成显式参数：回答提交后的探测传 reload=False（只重读 DOM），
      "重置本步/换一张验证码"这种确实要刷新的场景传 reload=True。

    返回结构与 /probe 一致（session_id 不变），调用方可以直接刷新表单。
    """
    task_id = _require_task(body)
    session_id = str(body.get("session_id") or "")
    if not session_id:
        raise HelperError("missing session_id", status=400)
    session = _session(session_id, task_id)
    page = session["page"]
    url = str(body.get("url") or "") or page.url
    settle_ms = int(body.get("settle_ms") or 1500)
    reload = bool(body.get("reload"))
    try:
        if reload or (url and url != page.url):
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
        try:
            page.wait_for_load_state("networkidle", timeout=settle_ms)
        except Exception:  # noqa: BLE001
            pass
        info = page.evaluate(PROBE_JS)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": "refresh_failed", "session_id": session_id,
                "reason": f"{type(exc).__name__}: {str(exc)[:200]}", "reloaded": reload}

    tier, reasons = _tier_of(info)
    kind = (info.get("captcha") or {}).get("kind") or "none"
    with _lock:
        if session_id in _sessions:
            _sessions[session_id]["captcha_kind"] = kind
            _sessions[session_id]["captcha_input_visible"] = bool(
                (info.get("captcha") or {}).get("input_visible"))
            _sessions[session_id]["url"] = page.url
    payload = {"ok": True, "session_id": session_id, "task_id": task_id,
               "requested_url": url, "final_url": page.url, "tier": tier, "reasons": reasons,
               "has_password": info.get("has_password"), "refreshed": True,
               "reloaded": reload}
    payload.update({k: info.get(k) for k in
                    ("title", "forms", "inputs", "hidden", "captcha", "hints",
                     "body_text_head", "roles", "submit", "csrf", "buttons")})
    return payload


def _grab(body: dict[str, Any]) -> dict[str, Any]:
    """取验证码图。

    三种形态，按成本从低到高：
      1) <img src="data:...">      → 直接返回（零成本）
      2) <img src="http(s)://..."> → 用页面上下文 fetch（带 cookie/referer）取二进制
         —— 这一步很关键：很多站点的验证码图是**不可见**的（第二步才显示），
            元素截图会卡到超时（实测 30s），fetch 则不受可见性影响
      3) canvas / svg / 无 src 的 img → 元素截图（必须可见，不可见直接快速失败）
    """
    task_id = _require_task(body)
    session_id = str(body.get("session_id") or "")
    if not session_id:
        raise HelperError("missing session_id", status=400)
    session = _session(session_id, task_id)
    page = session["page"]
    # 可选：先在同一会话里 reload（验证码往往要"失败一次"或刷新才出现）
    if bool(body.get("reload")):
        try:
            page.goto(str(body.get("url") or page.url), wait_until="domcontentloaded", timeout=45000)
            try:
                page.wait_for_load_state("networkidle", timeout=int(body.get("settle_ms") or 1200))
            except Exception:  # noqa: BLE001
                pass
        except Exception:  # noqa: BLE001
            pass
    selector = str(body.get("selector") or "") or _pick_captcha_selector(page)
    if not selector:
        return {"ok": False, "error": "captcha_not_found",
                "reason": "page has no captcha element (may need a failed submit first)",
                "page_url": page.url, "page_title": page.title()}
    element = page.query_selector(selector)
    if element is None:
        return {"ok": False, "error": "captcha_not_found", "selector": selector,
                "page_url": page.url}

    tag = (element.evaluate("e => e.tagName.toLowerCase()") or "").lower()
    src = str(element.evaluate("e => e.currentSrc || e.src || ''") or "")

    if tag == "img" and src.startswith("data:"):
        size = len(src) - len(src.split(",", 1)[0])
        return {"ok": True, "session_id": session_id, "task_id": task_id,
                "selector": selector, "image": src, "bytes": int(size * 0.75),
                "sha256": hashlib.sha256(src.encode("utf-8")).hexdigest(),
                "source": "data-url", "page_url": page.url, "page_title": page.title()}

    if tag == "img" and src.startswith("http"):
        try:
            raw = page.evaluate(r"""async (url) => {
                const resp = await fetch(url, {credentials: 'include', cache: 'no-store'});
                const ctype = resp.headers.get('content-type') || '';
                const buf = await resp.arrayBuffer();
                const bytes = new Uint8Array(buf);
                let out = '';
                for (let i = 0; i < bytes.length; i++) out += String.fromCharCode(bytes[i]);
                const text = /json|text/i.test(ctype) ? new TextDecoder().decode(bytes) : '';
                return {ctype, b64: btoa(out), text};
            }""", src)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": "captcha_fetch_failed", "selector": selector,
                    "src": src[:120], "reason": f"{type(exc).__name__}: {str(exc)[:160]}"}
        if not raw or not raw.get("b64"):
            return {"ok": False, "error": "captcha_fetch_empty", "src": src[:120]}
        ctype = str(raw.get("ctype") or "")
        text = str(raw.get("text") or "")
        # 形态：接口返回 JSON（例如 {"captcha_id":..., "image":"<base64 或 data url>"}）
        if text.strip().startswith("{"):
            try:
                payload = json.loads(text)
            except ValueError:
                payload = {}
            inner = payload.get("image") or payload.get("img") or payload.get("data") or ""
            if isinstance(inner, str) and inner:
                img = inner if inner.startswith("data:") else "data:image/png;base64," + inner
                # 2A/T3：api-json 形态把 captcha_id 一起回传 —— 图与 id 必须来自**同一次**
                # 接口响应，否则调用方按 cookie 猜 id 会拿到已消费/上一张的验证码。
                captcha_id = str(payload.get("captcha_id") or payload.get("captchaId")
                                 or payload.get("id") or "")
                return {"ok": True, "session_id": session_id, "task_id": task_id,
                        "selector": selector, "image": img, "bytes": int(len(img) * 0.75),
                        "sha256": hashlib.sha256(img.encode("utf-8")).hexdigest(),
                        "source": "api-json", "src": src[:120], "captcha_id": captcha_id,
                        "page_url": page.url, "page_title": page.title()}
            return {"ok": False, "error": "captcha_json_without_image",
                    "src": src[:120], "keys": sorted(payload.keys())[:8]}
        img = "data:image/png;base64," + str(raw["b64"])
        return {"ok": True, "session_id": session_id, "task_id": task_id,
                "selector": selector, "image": img, "bytes": int(len(str(raw["b64"])) * 0.75),
                "sha256": hashlib.sha256(img.encode("utf-8")).hexdigest(),
                "source": "img-fetch", "src": src[:120],
                "page_url": page.url, "page_title": page.title()}

    # canvas / svg / 无 src：必须可见，否则快速失败（不要卡 30 秒）
    try:
        visible = bool(element.is_visible())
    except Exception:  # noqa: BLE001
        visible = False
    if not visible:
        return {"ok": False, "error": "captcha_not_visible", "selector": selector,
                "reason": "验证码元素当前不可见（可能要先提交第一步/点上一步），截图会卡住",
                "page_url": page.url, "page_title": page.title()}
    png = element.screenshot(type="png", timeout=5000)
    image = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
    return {"ok": True, "session_id": session_id, "task_id": task_id,
            "selector": selector, "image": image, "bytes": len(png),
            "sha256": hashlib.sha256(png).hexdigest(), "source": "element-shot",
            "box": element.bounding_box() or {},
            "page_url": page.url, "page_title": page.title()}


def _fill_fields(page, fields: dict[str, Any]) -> dict[str, Any]:
    """按角色填值：{"username": "...", "password": "...", "captcha": "..."}。

    选择器来自 probe 的 roles / LLM 给出的 fields；也可由调用方直接给 selector。
    只填页面里真实存在的字段，缺哪个就报哪个，不瞎填。
    注意：不可见的字段（多步登录第二步）会 timeout，这里捕获成 errors 而不是抛出去。
    """
    filled: dict[str, Any] = {}
    errors: list[str] = []
    for role, value in (fields or {}).items():
        if value is None or str(value) == "":
            continue
        selector = str(value.get("selector") if isinstance(value, dict) else "") or ""
        text = str(value.get("value") if isinstance(value, dict) else value)
        if not selector:
            selector = page.evaluate(r"""
            ((role) => {
              const all = (sel) => { const out = [];
                const walk = (root, d) => { if (d > 8) return;
                  root.querySelectorAll(sel).forEach((e) => out.push(e));
                  root.querySelectorAll('*').forEach((e) => { if (e.shadowRoot) walk(e.shadowRoot, d + 1); });
                }; walk(document, 0); return out; };
              const inputs = all('input').filter((i) => i.type !== 'hidden');
              const hay = (i) => ((i.name||'') + ' ' + (i.id||'') + ' ' +
                                  (i.getAttribute('placeholder')||'')).toLowerCase();
              let pick = null;
              if (role === 'password') pick = inputs.find((i) => i.type === 'password');
              else if (role === 'captcha') pick = inputs.find((i) => /captcha|verify|vcode|code/.test(hay(i)));
              else pick = inputs.find((i) => i.type !== 'password' &&
                    /user|account|login|name|email|mobile|phone|xh|gh/.test(hay(i)));
              if (!pick) return '';
              pick.setAttribute('data-aias-fill', role);
              return '[data-aias-fill="' + role + '"]';
            })
            """, role) or ""
        if not selector:
            errors.append(f"{role}:not_found")
            continue
        # 2A/T3：第二步常有 <select>（安全问题/区号）。fill/type 对 select 会直接抛
        # "Element is not an <input>"，所以先判标签再决定填法。
        tag = ""
        try:
            element = page.query_selector(selector)
            if element is not None:
                tag = str(element.evaluate("e => e.tagName.toLowerCase()") or "")
        except Exception:  # noqa: BLE001 判不出标签就按 input 走老路
            tag = ""
        if tag == "select":
            try:
                page.select_option(selector, label=text, timeout=5000)
                actual = str(page.input_value(selector, timeout=5000) or "")
                if not actual:
                    errors.append(f"{role}:select_empty")
                    continue
                filled[role] = {"selector": selector, "len": len(actual),
                                "mode": "select", "value_matches": actual == text}
            except Exception as exc:  # noqa: BLE001 选项文案不匹配也算"这一项没填上"
                errors.append(f"{role}:{type(exc).__name__}")
            continue
        try:
            # 必须用 click + 逐字符 type，不能用 fill：
            # fill 直接设 value，不派发 keydown/keypress/keyup；金智这类站点的密码
            # 前端加密（croypto/encrypt）挂在键盘事件上，fill 会绕过它，
            # 提交时站点收到"未加密/空"的密码 → 回 "Please complete your information"。
            try:
                page.click(selector, timeout=5000)
            except Exception:  # noqa: BLE001 有的框被遮罩挡着，直接聚焦
                page.focus(selector, timeout=5000)
            page.fill(selector, "", timeout=5000)
            page.type(selector, text, delay=35, timeout=15000)
            actual = page.input_value(selector, timeout=5000)
            if not actual:
                errors.append(f"{role}:empty_after_type")
                continue
            filled[role] = {"selector": selector, "len": len(actual),
                            "mode": "type", "value_matches": actual == text}
        except Exception as exc:  # noqa: BLE001 不可见/超时都算"这一项没填上"
            errors.append(f"{role}:{type(exc).__name__}")
    return {"filled": filled, "errors": errors}


def _find_submit_selector(page) -> str:
    """在（可能带 shadow root 的）页面里找提交按钮，找不到返回空串。

    2A/T3 实测坑：标记属性会残留在 DOM 里 —— 第一步给"下一步"打了
    data-aias-submit="1"，第二步再找"登录"又打一个，于是同一个选择器命中 2 个元素，
    page.click 等到超时（Page.click: Timeout 15000ms exceeded）。
    所以每次先把旧标记清掉，保证选择器唯一。
    """
    try:
        return page.evaluate(r"""
        (() => {
          document.querySelectorAll('[data-aias-submit]').forEach(
            (e) => e.removeAttribute('data-aias-submit'));
          const all = (sel) => { const out = [];
            const walk = (root, d) => { if (d > 8) return;
              root.querySelectorAll(sel).forEach((e) => out.push(e));
              root.querySelectorAll('*').forEach((e) => { if (e.shadowRoot) walk(e.shadowRoot, d + 1); });
            }; walk(document, 0); return out; };
          const vis = (el) => { const r = el.getBoundingClientRect();
            return r.width > 0 && r.height > 0 && getComputedStyle(el).display !== 'none'; };
          const btns = all('button, a').filter((b) => {
            const t = (b.innerText || '').trim();
            return /登录|登 录|sign in|login|submit|下一步|next/i.test(t) ||
                   /submit|login-button|next/i.test((b.id || '') + ' ' + (b.className || ''));
          });
          const b = btns.filter(vis)[0] || btns[0];
          if (!b) return '';
          b.setAttribute('data-aias-submit', '1');
          return '[data-aias-submit="1"]';
        })()
        """) or ""
    except Exception:  # noqa: BLE001
        return ""


def _answer(body: dict[str, Any]) -> dict[str, Any]:
    """把人填的验证码/账号写回页面；可选提交。只操作本会话绑定的页面。"""
    task_id = _require_task(body)
    session_id = str(body.get("session_id") or "")
    if not session_id:
        raise HelperError("missing session_id", status=400)
    value = str(body.get("value") or "").strip()
    fields = body.get("fields") or {}
    # 没有验证码的站点只填账号密码，value 天然是空串；
    # 只有"既没 value 也没 fields"才算缺参（以前这里直接 400，导致无验证码站点永远提交不了）
    if not value and not fields:
        raise HelperError("missing value or fields", status=400)
    session = _session(session_id, task_id)

    # 有验证码的站点：提交空验证码等于白白浪费一次尝试（金智这类 4 次就锁），
    # 所以这里必须拦住，而不是"允许空值"。
    # 2A/T3：只有"验证码输入框当前可见"才拦 —— 多步站点的第二步验证码在第一步是
    # hidden 的，那时根本不该要求填（实测 auth-lab 第一步被这条挡成 422）。
    kind = str(session.get("captcha_kind") or "none")
    input_visible = bool(session.get("captcha_input_visible", True))
    has_inline_captcha = isinstance(fields, dict) and any(
        str(k).lower() in ("captcha", "captchacode") for k in fields.keys())
    if kind != "none" and input_visible and not value and not has_inline_captcha:
        raise HelperError(
            f"captcha_required: 该站点有验证码（{kind}），提交前必须填；"
            "空验证码提交会消耗一次尝试", status=422)
    page = session["page"]
    selector = str(body.get("selector") or "")
    # 调用方给的 selector 若是"某个要填的字段"（实测：分析器把 #email_code 当成图形码），
    # 直接弃用 —— 否则验证码会被填进邮箱码框，站点回报"图形验证码错误"。
    field_selectors = {str(item.get("selector")) for item in (fields or {}).values()
                       if isinstance(item, dict)}
    if selector and selector in field_selectors:
        selector = ""
    if not selector:
        # 2A/T3 实测坑：多步站点的 email_code 里也有 "code"，旧正则 /...|code/i 会
        # 把"邮箱验证码"当成图形验证码输入框，value 被填进错的地方。
        # 现在：先按强关键词（captcha/verify/vcode/kaptcha）找**可见**输入框，
        # 再把 fields 里已经显式指定的选择器排除掉，最后才退回旧正则。
        skip = [str(item.get("selector") or "") for item in (fields or {}).values()
                if isinstance(item, dict)]
        selector = page.evaluate(r"""
        ((skip) => {
          const hay = (i) => ((i.name||'') + ' ' + (i.id||'') + ' ' +
                              (i.getAttribute('placeholder')||'')).toLowerCase();
          const vis = (el) => { const r = el.getBoundingClientRect();
            return r.width > 0 && r.height > 0 && getComputedStyle(el).display !== 'none'; };
          const inputs = Array.from(document.querySelectorAll('input')).filter(
            (i) => i.type !== 'hidden' && !skip.includes(i.id ? '#' + i.id : ''));
          let pick = inputs.find((i) => vis(i) && /captcha|verify|vcode|kaptcha/.test(hay(i)));
          if (!pick) pick = inputs.find((i) => /captcha|verify|vcode|kaptcha/.test(hay(i)));
          if (!pick) pick = inputs.find((i) => vis(i) && /code/.test(hay(i)));
          if (!pick) pick = inputs.find((i) => /code/.test(hay(i)));
          if (!pick) return '';
          pick.setAttribute('data-aias-captcha-input','1');
          return '[data-aias-captcha-input="1"]';
        })""", skip) or ""
    if not selector:
        return {"ok": False, "error": "captcha_input_not_found", "page_url": page.url}
    fill_result = _fill_fields(page, fields)
    # 2A/T3：验证码值必须单独填 —— 旧写法是"只有别的字段一个都没填上时才填 value"，
    # 多步登录第二步（邮箱码/安全问题 + 图形码）会因此把图形码留空（实测）。
    if value and not has_inline_captcha:
        try:
            page.click(selector, timeout=5000)
        except Exception:  # noqa: BLE001 被遮罩挡着就聚焦
            try:
                page.focus(selector, timeout=5000)
            except Exception:  # noqa: BLE001
                pass
        try:
            page.fill(selector, "", timeout=5000)
            page.type(selector, value, delay=20, timeout=10000)
            typed = ""
            try:
                typed = str(page.input_value(selector, timeout=3000) or "")
            except Exception:  # noqa: BLE001
                typed = ""
            fill_result["filled"]["captcha_value"] = {
                "selector": selector, "len": len(value), "typed_matches": typed == value}
        except Exception as exc:  # noqa: BLE001
            fill_result["errors"].append(f"captcha_value:{type(exc).__name__}")
    if not fill_result["filled"]:
        return {"ok": False, "error": "nothing_filled",
                "reason": "既没有可填字段也没有 value（检查 fields 的 key 是否为 username/password）",
                "page_url": page.url}
    submitted = False
    if bool(body.get("submit")):
        target = str(body.get("submit_selector") or "") or _find_submit_selector(page)
        clicked = False
        if target:
            try:
                page.click(target, timeout=15000)
                clicked = True
            except Exception:  # noqa: BLE001 选择器歧义/被遮挡：退回回车提交
                clicked = False
        if not clicked:
            page.keyboard.press("Enter")
        submitted = True
        try:
            page.wait_for_load_state("networkidle", timeout=int(body.get("settle_ms") or 2000))
        except Exception:  # noqa: BLE001
            pass
    return {"ok": True, "session_id": session_id, "task_id": task_id,
            "selector": selector, "filled_len": len(value), "submitted": submitted,
            "captcha_kind": kind, "fill": fill_result,
            "url": page.url, "title": page.title(),
            "cookie_count": len(session["context"].cookies()),
            "body_text_head": _page_text(page)[:300],
            # 2A/T3：站点的成功/失败文案常在页面**底部**（auth-lab 的 #out 就是），
            # 只给 head 会把"登录成功"截掉，于是被判成 still_login。
            "body_text_tail": _page_text(page)[-600:]}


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
                "screen_labels": _screen_labels(),
                "max_screen_labels": MAX_SCREEN_LABELS,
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
            elif path == "/probe":
                self._json(200, {"ok": True, **_probe(body)})
            elif path == "/captcha/grab":
                self._json(200, _grab(body))
            elif path == "/captcha/answer":
                self._json(200, _answer(body))
            elif path == "/captcha/refresh":
                self._json(200, _refresh(body))
            elif path == "/screen/show":
                self._json(200, _show_screen(body))
            elif path == "/screen/cookies":
                self._json(200, _screen_cookies(body))
            elif path == "/screen/close":
                self._json(200, _screen_close(body))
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
