"""CTF flag hunter.

The planner is vulnerability-oriented; when the user explicitly asks for a flag
we must also run a deterministic, low-cost artifact sweep.  It probes common flag
and source-disclosure locations, follows robots.txt disallow entries and page
scripts, scans bodies/headers for flag patterns, and records every probe/clue so
the report can explain what was tried even when nothing is found.
"""
from __future__ import annotations

import json
import re
import base64
import binascii
from typing import Any
from urllib.parse import urljoin, urlparse

FLAG_RE = re.compile(
    r"(?i)\b(?:flag|ctf|sctf|dasctf|nssctf|hgame|moectf|buu|iscc)\{[^}\r\n]{1,200}\}"
)
# 常见硬编码位置；入口页与 robots 会动态补充
DEFAULT_PATHS = [
    "/flag",
    "/flag.txt",
    "/flag.php",
    "/FLAG",
    "/.git/config",
    "/www.zip",
    "/backup.zip",
    "/sitemap.xml",
    "/index.php~",
    "/.DS_Store",
]
SCRIPT_RE = re.compile(r"<script[^>]+src=[\"']([^\"']+)[\"']", re.I)
COMMENT_RE = re.compile(r"<!--(.*?)-->", re.S)
ROBOTS_RE = re.compile(r"(?im)^\s*disallow:\s*(\S+)")
SUSPICIOUS_JS = ("atob(", "cryptojs", "eval(", "_0x", "fromcharcode", "decrypt")
VENDOR_JS = ("jquery", "bootstrap", "naranja", "lodash", "react", "vue", "angular")
B64_RE = re.compile(r"[A-Za-z0-9+/]{8,}={0,2}")
SOURCE_MAP_RE = re.compile(r"sourceMappingURL=([^\s*]+)")


def _wants_flag(hint: str) -> bool:
    low = (hint or "").lower()
    return any(k in low for k in ("flag", "ctf", "夺旗", "拿flag", "找flag", "靶场"))


def _extract(text: str) -> str | None:
    if not text:
        return None
    m = FLAG_RE.search(text)
    return m.group(0) if m else None


async def hunt_flag(
    base_url: str,
    execute_tool,
    *,
    user_id: int,
    task_id: str,
    hint: str = "",
    event_bus: Any = None,
    max_requests: int = 24,
    seed: dict | None = None,
) -> dict:
    """Probe flag/clue locations; return {found, flag, probes, clues, artifacts}."""
    if not _wants_flag(hint):
        return {"found": False, "flag": None, "probes": [], "clues": [],
                "artifacts": [], "skipped": "hint 未要求 flag"}

    base = base_url if base_url.endswith("/") else base_url + "/"
    origin = "{0.scheme}://{0.netloc}/".format(urlparse(base))
    queue: list[str] = ["/", "/robots.txt"] + DEFAULT_PATHS
    seen: set[str] = set()
    probes: list[dict] = []
    artifacts: list[str] = []
    clues: list[dict] = []
    found = None
    unreachable = False
    js_count = 0
    js_analyzed = 0
    browser_used = False

    def emit(payload: dict) -> None:
        if event_bus is not None:
            try:
                event_bus.emit(payload)
            except Exception:  # noqa: BLE001
                pass

    def add_clue(kind: str, value: str, source: str) -> None:
        value = (value or "").strip()
        if not value:
            return
        item = {"kind": kind, "value": value[:300], "source": source}
        if item not in clues:
            clues.append(item)
            emit({
                "type": "thinking",
                "agent": "flag_hunter",
                "phase": "clue",
                "content": f"发现线索 [{kind}]：{value[:200]}（来源 {source}）",
            })

    emit({
        "type": "thinking",
        "agent": "flag_hunter",
        "phase": "plan",
        "content": "用户要求找 flag：先看首页/robots，再跟进 disallow 与页面脚本，最后探常见 flag/源码/备份路径",
    })

    while queue and len(probes) < max_requests:
        raw_path = queue.pop(0)
        if not raw_path:
            continue
        if raw_path.startswith("http://") or raw_path.startswith("https://"):
            url = raw_path
        else:
            url = urljoin(origin if raw_path.startswith("/") else base, raw_path)
        if url in seen:
            continue
        seen.add(url)

        try:
            if raw_path == "/" and isinstance(seed, dict) and seed.get("body") is not None:
                result = seed
            else:
                result = await execute_tool(
                    "http_request",
                    {"method": "GET", "url": url, "label": f"flag-hunt:{raw_path}",
                     "followRedirects": True, "timeout": 8},
                    user_id=user_id,
                    task_id=task_id,
                )
        except Exception as exc:  # noqa: BLE001
            result = {"error": f"{type(exc).__name__}: {exc}"}

        body = ""
        headers = ""
        status = None
        error = None
        if isinstance(result, dict):
            status = result.get("status")
            error = result.get("error")
            body = result.get("body") or result.get("body_preview") or ""
            headers = json.dumps(result.get("headers") or {}, ensure_ascii=False)
        text = f"{body}\n{headers}"
        hit = _extract(text)
        probes.append({
            "path": raw_path,
            "status": status,
            "error": error,
            "body_len": len(str(body)),
            "hit": bool(hit),
        })
        emit({
            "type": "thinking",
            "agent": "flag_hunter",
            "phase": "probe",
            "content": (
                f"探测 {raw_path} -> status={status} len={len(str(body))}"
                + (f"；命中 {hit}" if hit else "")
                + (f"；错误 {error}" if error else "")
            ),
            "path": raw_path,
        })
        if hit:
            found = hit
            artifacts.append(f"{raw_path}: {hit}")
            emit({"type": "objective_hit", "kind": "flag", "value": hit,
                  "path": raw_path, "url": url})
            break

        try:
            status_code = int(status)
        except (TypeError, ValueError):
            status_code = 0
        if status_code in (502, 503, 504):
            unreachable = True
            emit({
                "type": "thinking",
                "agent": "flag_hunter",
                "phase": "target_unreachable",
                "content": (f"目标返回 HTTP {status_code}（网关/靶机不可达），"
                            f"停止盲探；请重启靶机或检查 target URL"),
            })
            break


        low = str(body).lower()
        if "robots.txt" in raw_path.lower():
            for dis in ROBOTS_RE.findall(str(body)):
                add_clue("robots", dis, raw_path)
                if len(queue) < 40:
                    queue.insert(0, dis)
        # secretkey / 密钥 / 提示文件
        if any(k in raw_path.lower() for k in ("secret", "key", "password", "token")):
            add_clue("secret-file", f"{raw_path} = {str(body)[:120]}", raw_path)
        # 首页注释与脚本
        if "<html" in low or "<script" in low or raw_path == "/":
            for comment in COMMENT_RE.findall(str(body))[:3]:
                if comment.strip():
                    add_clue("html-comment", comment.strip(), raw_path)
            for src in SCRIPT_RE.findall(str(body))[:14]:
                if js_count >= 12:
                    break
                if src.startswith("//"):
                    src = "http:" + src
                elif not src.startswith("http"):
                    src = urljoin(url, src)
                if src not in seen and len(queue) < 44:
                    queue.insert(1, src)
                    js_count += 1

            # JS-heavy / Canvas / 游戏页：必须真实渲染一次，不能只抓 HTML 文本
            if not browser_used and (
                    "<canvas" in low or "<script" in low or "fps" in low):
                browser_used = True
                try:
                    capture = await execute_tool(
                        "browser_capture",
                        {"url": url, "waitUntil": "networkidle",
                         "captureHar": True, "captureJs": True,
                         "captureScreenshot": True, "timeout": 45},
                        user_id=user_id, task_id=task_id,
                    )
                    capture_text = json.dumps(capture, ensure_ascii=False, default=str)
                    capture_hit = _extract(capture_text)
                    if capture_hit:
                        found = capture_hit
                        artifacts.append(f"browser: {capture_hit}")
                        emit({"type": "objective_hit", "kind": "flag",
                              "value": capture_hit, "path": raw_path, "url": url})
                    else:
                        summary = {
                            "jsFileCount": capture.get("jsFileCount"),
                            "xhrCount": capture.get("xhrCount"),
                            "websocketCount": capture.get("websocketCount"),
                            "consoleCount": capture.get("consoleCount"),
                            "sourcemapCount": capture.get("sourcemapCount"),
                        }
                        add_clue("browser-capture", json.dumps(summary, ensure_ascii=False),
                                 raw_path)
                except Exception as exc:  # noqa: BLE001
                    add_clue("browser-capture-error",
                             f"{type(exc).__name__}: {exc}", raw_path)
                if found:
                    break
        # JS 混淆/编码线索（第三方库 minify 的 eval/fromCharCode 不算）
        if raw_path.lower().endswith(".js") or ".js?" in raw_path.lower():
            if any(v in raw_path.lower() for v in VENDOR_JS):
                continue
            flags = [token for token in SUSPICIOUS_JS if token in low]
            if flags:
                add_clue("js-obfuscated", f"{raw_path} 含 {', '.join(flags)}，可能需要用密钥解码", raw_path)

            # 先做确定性解码：atob/内嵌 base64 经常直接藏 flag 或端点
            for token in B64_RE.findall(str(body))[:24]:
                try:
                    decoded = base64.b64decode(token, validate=False).decode("utf-8", "ignore")
                except (binascii.Error, ValueError):
                    continue
                if len(decoded) < 4:
                    continue
                decoded_hit = _extract(decoded)
                if decoded_hit:
                    found = decoded_hit
                    artifacts.append(f"{raw_path} base64: {decoded_hit}")
                    emit({"type": "objective_hit", "kind": "flag",
                          "value": decoded_hit, "path": raw_path, "url": url})
                    break
                # 只记录可读且像端点/密钥/提示的解码结果，避免把二进制噪声写进报告
                printable = sum(ch.isprintable() for ch in decoded) / max(len(decoded), 1)
                if printable >= 0.85 and any(
                        k in decoded.lower() for k in
                        ("http://", "https://", "/api/", "token", "secret", "key")):
                    add_clue("js-base64", f"{raw_path} -> {decoded[:160]}", raw_path)

            for sm in SOURCE_MAP_RE.findall(str(body))[:3]:
                sm_url = urljoin(url, sm.strip())
                if sm_url not in seen and len(queue) < 44:
                    queue.append(sm_url)
                    add_clue("source-map", sm_url, raw_path)

            # 可疑 JS 交给分析工具，而不是只记录“可能有混淆”
            if flags and js_analyzed < 3:
                js_analyzed += 1
                try:
                    analysis = await execute_tool(
                        "analyze_js",
                        {"code_snippet": str(body)[:12000],
                         "file_path": raw_path,
                         "context": "CTF flag hunt: decode obfuscation / find secret"},
                        user_id=user_id, task_id=task_id,
                    )
                    analysis_text = json.dumps(analysis, ensure_ascii=False, default=str)
                    analysis_hit = _extract(analysis_text)
                    if analysis_hit:
                        found = analysis_hit
                        artifacts.append(f"{raw_path} analysis: {analysis_hit}")
                        emit({"type": "objective_hit", "kind": "flag",
                              "value": analysis_hit, "path": raw_path, "url": url})
                    else:
                        add_clue("js-analysis", analysis_text[:220], raw_path)
                except Exception as exc:  # noqa: BLE001
                    add_clue("js-analysis-error", f"{type(exc).__name__}: {exc}", raw_path)
            if found:
                break

    if not found:
        emit({
            "type": "thinking",
            "agent": "flag_hunter",
            "phase": "verdict",
            "content": (
                f"已探测 {len(probes)} 个位置、发现 {len(clues)} 条线索，未直接匹配 flag；"
                "将线索交给报告与后续利用假设"
            ),
        })

    return {
        "found": bool(found),
        "flag": found,
        "probes": probes,
        "clues": clues,
        "artifacts": artifacts,
        "checked": len(probes),
        "unreachable": unreachable,
    }
