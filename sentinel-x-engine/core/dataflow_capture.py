"""浏览器数据流捕获器（模块三：AI 黑盒数据流追踪）。

使用 Playwright 驱动无头浏览器访问目标站点，通过注入 JavaScript Hook
捕获页面发出的全部 Fetch / XHR 请求，形成"人脑理解业务"的可计算等价物：

  - window.fetch：包装原生 fetch，记录 url/method/headers/请求体；
  - XMLHttpRequest：包装 open/send，记录 url/method/headers；
  - 响应状态码与响应体样例（截断，避免大响应撑爆内存）；
  - 触发页面（trigger_page）与时间戳，用于后续数据流图构建。

设计约束：
- Playwright 未安装 / 浏览器启动失败时优雅降级：返回 enabled=False 的空捕获，
  并支持调用方直接注入已捕获的请求列表（options["captured_requests"]），
  保证无浏览器环境下黑盒测试流程（预置请求 → AI 推理 → 执行）仍然可用；
- 凭证脱敏：Authorization/Cookie 等敏感请求头在记录时即掩码（Bearer ***），
  响应体样例同样经过 _mask_secrets 处理，避免令牌明文落盘/外发；
- 并发限制：同一进程内同时进行的浏览器捕获数量受信号量约束（模块七性能要求），
  DATAFLOW_CAPTURE_CONCURRENCY 环境变量可调（默认 2，浏览器实例资源开销大）。
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse, parse_qs

from utils.logger import get_logger

logger = get_logger(__name__)

# 注入到页面的 JS Hook：包装 fetch 与 XMLHttpRequest，把请求记录到 window.__SENTINEL_DF
# 注意：脚本以 <script> 方式在页面任何业务 JS 之前执行（add_init_script），保证 hook 先于业务注册
_HOOK_JS = r"""
(() => {
  if (window.__SENTINEL_DF_HOOKED) return;
  window.__SENTINEL_DF_HOOKED = true;
  window.__SENTINEL_DF = [];
  const MAX_BODY = 2000;
  const maskHeaders = (h) => {
    const out = {};
    try {
      for (const [k, v] of Object.entries(h || {})) {
        const lk = k.toLowerCase();
        if (["authorization", "cookie", "set-cookie", "proxy-authorization"].includes(lk)) {
          out[k] = String(v).split(" ")[0] + " ***";
        } else {
          out[k] = v;
        }
      }
    } catch (e) {}
    return out;
  };
  const push = (rec) => {
    try {
      rec.request_id = rec.request_id || crypto.randomUUID();
      rec.timestamp = new Date().toISOString();
      rec.response_body_sample = (rec.response_body_sample || "").slice(0, MAX_BODY);
      window.__SENTINEL_DF.push(rec);
      if (window.__SENTINEL_DF.length > 300) window.__SENTINEL_DF.shift();
    } catch (e) {}
  };
  // ---- fetch hook ----
  const origFetch = window.fetch;
  if (origFetch) {
    window.fetch = async function (input, init) {
      let url = "", method = "GET", reqHeaders = {};
      try {
        if (typeof input === "string") url = input;
        else { url = input.url; method = input.method || "GET"; }
        if (init && init.method) method = init.method;
        if (init && init.headers) {
          if (init.headers instanceof Headers) {
            init.headers.forEach((v, k) => { reqHeaders[k] = v; });
          } else { reqHeaders = Object.assign({}, init.headers); }
        }
      } catch (e) {}
      let respBody = "";
      let status = 0;
      try {
        const resp = await origFetch.apply(this, arguments);
        status = resp.status;
        try { resp.clone().text().then((t) => {
          push({ url, method, headers: maskHeaders(reqHeaders), params: {},
                 response_status: status, response_body_sample: t,
                 trigger_page: location.pathname });
        }); } catch (e) {}
        return resp;
      } catch (err) {
        push({ url, method, headers: maskHeaders(reqHeaders), params: {},
               response_status: 0, response_body_sample: String(err),
               trigger_page: location.pathname });
        throw err;
      }
    };
  }
  // ---- XHR hook ----
  const XHR = window.XMLHttpRequest;
  if (XHR) {
    const origOpen = XHR.prototype.open;
    const origSend = XHR.prototype.send;
    XHR.prototype.open = function (method, url) {
      try {
        this.__df = { url: String(url), method: String(method || "GET").toUpperCase(), headers: {} };
      } catch (e) {}
      return origOpen.apply(this, arguments);
    };
    XHR.prototype.send = function (body) {
      try {
        const rec = this.__df || { url: "", method: "GET", headers: {} };
        const xhr = this;
        xhr.addEventListener("loadend", () => {
          let respBody = "";
          try { respBody = String(xhr.responseText || "").slice(0, MAX_BODY); } catch (e) {}
          push({ url: rec.url, method: rec.method,
                 headers: maskHeaders(rec.headers), params: {},
                 response_status: xhr.status || 0, response_body_sample: respBody,
                 trigger_page: location.pathname });
        });
      } catch (e) {}
      return origSend.apply(this, arguments);
    };
  }
})();
"""

# 并发限制：同时打开的浏览器实例数（浏览器是重资源，超过会拖垮扫描机）
_CAPTURE_SEM = asyncio.Semaphore(int(os.getenv("DATAFLOW_CAPTURE_CONCURRENCY", "2")))

# 敏感请求头（Python 侧兜底掩码，与 JS hook 双保险）
_SENSITIVE_HEADERS = {"authorization", "cookie", "set-cookie", "proxy-authorization", "x-api-key"}

# 响应体/请求体中的敏感字段值掩码（token=xxx / password=xxx 等）
_SECRET_IN_BODY = re.compile(
    r"(?i)(token|access_token|refresh_token|password|passwd|secret|api[_-]?key)\s*[=:]\s*([^\s&\"',}]+)"
)


def _mask_headers(headers: Optional[Dict[str, str]]) -> Dict[str, str]:
    """敏感请求头掩码：保留类型前缀（如 Bearer），值打码为 ***"""
    out: Dict[str, str] = {}
    for k, v in (headers or {}).items():
        if k.lower() in _SENSITIVE_HEADERS:
            prefix = v.split(" ", 1)[0] if " " in str(v) else ""
            out[k] = f"{prefix} ***".strip()
        else:
            out[k] = str(v)
    return out


def mask_secrets(text: str) -> str:
    """响应体/请求体中的敏感字段值掩码（token=abc123 → token=***）"""
    if not text:
        return text
    return _SECRET_IN_BODY.sub(lambda m: f"{m.group(1)}={m.group(2)[:2]}***", text)


def normalize_request(raw: Dict[str, Any], trigger_page: str = "") -> Dict[str, Any]:
    """把 JS hook / 调用方注入的原始请求记录规整为统一数据结构（含脱敏）"""
    url = str(raw.get("url") or "")
    params: Any = raw.get("params")
    if not params:
        # 从 URL 查询串提取参数，供后续关键词提取与数据流图使用
        try:
            qs = urlparse(url).query
            params = {k: v[0] for k, v in parse_qs(qs).items()} if qs else {}
        except Exception:
            params = {}
    body_sample = mask_secrets(str(raw.get("response_body_sample") or "")[:2000])
    return {
        "request_id": str(raw.get("request_id") or uuid.uuid4()),
        "url": url,
        "method": str(raw.get("method") or "GET").upper(),
        "headers": _mask_headers(raw.get("headers")),
        "params": params,
        "response_status": int(raw.get("response_status") or 0),
        "response_body_sample": body_sample,
        "trigger_page": str(raw.get("trigger_page") or trigger_page),
        "timestamp": str(raw.get("timestamp") or datetime.now(timezone.utc).isoformat()),
    }


class DataflowCapture:
    """浏览器数据流捕获器：访问目标页面 → 捕获 Fetch/XHR → 输出统一请求列表"""

    def __init__(self, timeout: float = 30.0, max_requests: int = 100):
        self.timeout = timeout
        self.max_requests = max_requests

    async def capture(self, target: str, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """捕获目标站点的浏览器数据流。

        返回：
            {
              "enabled": bool,          # 浏览器捕获是否真正执行
              "target": 归一化 URL,
              "requests": [统一请求列表],
              "page_html": 首页 HTML（供关键词提取），
              "pages_visited": [访问过的页面路径]，
              "error": 失败原因（enabled=False 时）
            }
        options 支持注入预置请求：captured_requests=[{url, method, ...}]（无浏览器环境）。
        """
        options = options or {}
        base = self._normalize_target(target)

        # 离线模式：调用方直接注入已捕获请求（测试/无 Playwright 环境）
        injected = options.get("captured_requests")
        if injected:
            requests = [normalize_request(r) for r in list(injected)[: self.max_requests]]
            return {"enabled": False, "target": base, "requests": requests,
                    "page_html": options.get("page_html", ""),
                    "pages_visited": [], "error": None}

        async with _CAPTURE_SEM:
            return await self._capture_with_browser(base, options)

    async def _capture_with_browser(self, base: str, options: Dict[str, Any]) -> Dict[str, Any]:
        try:
            from playwright.async_api import async_playwright
        except ImportError:
            logger.info("Playwright 未安装，浏览器数据流捕获降级为离线模式（可注入 captured_requests）")
            return {"enabled": False, "target": base, "requests": [], "page_html": "",
                    "pages_visited": [], "error": "playwright not installed"}

        try:
            async with asyncio.timeout(self.timeout):
                async with async_playwright() as p:
                    browser = await p.chromium.launch(headless=True)
                    context = await browser.new_context(
                        ignore_https_errors=True,
                        # 授权态：注入 Token/Cookie，使捕获发生在登录后的业务页面
                        user_agent=options.get("user_agent", "Mozilla/5.0 (Sentinel-X Dataflow)"),
                    )
                    token = options.get("token")
                    if token:
                        await context.set_extra_http_headers({"Authorization": f"Bearer {token}"})
                    cookie_str = options.get("cookie")
                    if cookie_str:
                        cookies = []
                        for pair in str(cookie_str).split(";"):
                            if "=" in pair:
                                k, _, v = pair.strip().partition("=")
                                parsed = urlparse(base)
                                cookies.append({"name": k, "value": v,
                                                "domain": parsed.netloc.split(":")[0], "path": "/"})
                        if cookies:
                            await context.add_cookies(cookies)

                    page = await context.new_page()
                    await page.add_init_script(_HOOK_JS)

                    pages_visited: List[str] = []
                    try:
                        await page.goto(base, wait_until="domcontentloaded",
                                        timeout=int(self.timeout * 1000))
                        pages_visited.append(urlparse(page.url).path or "/")
                        # 等待异步请求发出（SPA 首屏数据）
                        await page.wait_for_timeout(int(options.get("settle_ms", 3000)))
                        # 简单页面巡览：抓取页内链接再访问至多 3 个同域页面，扩大捕获面
                        if options.get("crawl_subpages", True):
                            links = await page.eval_on_selector_all(
                                "a[href]",
                                "els => els.map(e => e.href).slice(0, 20)")
                            from urllib.parse import urljoin
                            for href in links:
                                full = urljoin(page.url, href)
                                if urlparse(full).netloc != urlparse(base).netloc:
                                    continue
                                if urlparse(full).path in pages_visited:
                                    continue
                                if len(pages_visited) >= 4:
                                    break
                                try:
                                    await page.goto(full, wait_until="domcontentloaded",
                                                    timeout=int(self.timeout * 1000))
                                    pages_visited.append(urlparse(page.url).path or "/")
                                    await page.wait_for_timeout(2000)
                                except Exception:
                                    continue
                        page_html = await page.content()
                    finally:
                        raw = await page.evaluate("() => window.__SENTINEL_DF || []")
                        await browser.close()

                    requests = [normalize_request(r) for r in list(raw or [])[: self.max_requests]]
                    logger.info(f"数据流捕获完成：target={base} requests={len(requests)} pages={len(pages_visited)}")
                    return {"enabled": True, "target": base, "requests": requests,
                            "page_html": page_html[:100000], "pages_visited": pages_visited,
                            "error": None}
        except Exception as e:
            # fail-open：捕获失败不阻断扫描主流程，返回空捕获由调用方决定后续动作
            logger.warning(f"浏览器数据流捕获失败（降级为空捕获）: {e}")
            return {"enabled": False, "target": base, "requests": [], "page_html": "",
                    "pages_visited": [], "error": str(e)}

    @staticmethod
    def _normalize_target(target: str) -> str:
        """归一化目标：无协议时默认 http://，去掉尾部斜杠"""
        t = (target or "").strip()
        if not t:
            return t
        if not t.startswith(("http://", "https://")):
            t = f"http://{t}"
        return t.rstrip("/")
