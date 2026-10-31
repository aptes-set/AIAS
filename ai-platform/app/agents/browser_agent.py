"""P4 Browser Agent：把浏览器抓取结果解析成侦察事实，接入主循环。

不直接起浏览器：调用内核工具 ``browser_capture``，因此 scope/审批/只读/护栏
全部生效；本模块只做结果解析与证据摘要。
"""
from __future__ import annotations

import json
import re
from urllib.parse import urlparse

_JS_ENDPOINT = re.compile(
    r"""(?:fetch|axios(?:\.\w+)?|\$\.ajax|\$\.get|\$\.post)\s*\(\s*["'`]([^"'`\s]{1,300})["'`]""",
    re.I)
_FORM = re.compile(r"<form\b[^>]*>", re.I)
_FORM_ACTION = re.compile(r"""action\s*=\s*["']([^"']+)["']""", re.I)
_SCRIPT_SRC = re.compile(r"""<script\b[^>]*\bsrc\s*=\s*["']([^"']+)["']""", re.I)


class BrowserAgent:
    def __init__(self, execute_tool_fn, *, emit=None) -> None:
        self._tool = execute_tool_fn
        self._emit = emit or (lambda *_: None)

    async def explore(self, url: str, *, user_id: int = 0, task_id: str = "") -> dict:
        if not url:
            return {"ok": False, "url": url, "error": "url required"}
        result = await self._tool(
            "browser_capture",
            {"url": url, "captureJs": True, "captureHar": True,
             "captureScreenshot": False, "label": "browser-agent:recon"},
            user_id=user_id, task_id=task_id,
        )
        if not isinstance(result, dict):
            return {"ok": False, "url": url, "error": "browser_capture returned non-dict"}
        if result.get("error"):
            return {"ok": False, "url": url, "error": str(result["error"]),
                    "rule": result.get("rule", "")}

        js_text = self._collect_js(result)
        html = self._collect_html(result)
        endpoints = sorted(set(_JS_ENDPOINT.findall(js_text)))[:50]
        forms = []
        for tag in _FORM.findall(html)[:20]:
            action = _FORM_ACTION.search(tag)
            forms.append({"action": action.group(1) if action else "",
                          "method": "post" if "post" in tag.lower() else "get"})
        scripts = sorted(set(_SCRIPT_SRC.findall(html)))[:50]
        has_spa = bool(re.search(r"<script\b|fetch\(|axios|\bReact\b|\bVue\b", html + js_text, re.I))
        parsed_host = urlparse(url).hostname or ""
        summary = {
            "ok": True, "url": url, "host": parsed_host,
            "js_bytes": len(js_text), "has_spa": has_spa,
            "endpoints": endpoints, "forms": forms, "script_src": scripts,
            "har_entries": len(result.get("har") or []) if isinstance(result.get("har"), list) else 0,
        }
        self._emit("browser", f"浏览器侦察 {url}：JS {summary['js_bytes']}B，"
                              f"端点 {len(endpoints)}，表单 {len(forms)}，SPA={has_spa}")
        return summary

    @staticmethod
    def _collect_js(result: dict) -> str:
        chunks = []
        for key in ("js", "javascript", "scripts", "js_content"):
            value = result.get(key)
            if isinstance(value, str):
                chunks.append(value)
            elif isinstance(value, list):
                for item in value:
                    if isinstance(item, str):
                        chunks.append(item)
                    elif isinstance(item, dict):
                        chunks.append(str(item.get("content") or item.get("source") or ""))
            elif isinstance(value, dict):
                chunks.append(str(value.get("content") or ""))
        return "\n".join(chunks)[:500_000]

    @staticmethod
    def _collect_html(result: dict) -> str:
        for key in ("html", "body", "content", "page"):
            value = result.get(key)
            if isinstance(value, str):
                return value[:500_000]
        return json.dumps(result, ensure_ascii=False, default=str)[:500_000]
