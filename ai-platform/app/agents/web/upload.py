"""文件上传验证（CP-5 · 5.1）。

验证链路：
    multipart 上传（扩展名/MIME/魔术字节变体）
      → 若给出 landing 模板，再 GET 落地文件
      → 判定"被接受 / 落地可见 / 落地可执行"

安全边界：
- 默认 `mode="stored"`：只上传含随机标记的**纯文本**文件，落到哪算哪，不执行；
- `mode="exec"` 才会把内容写成 `<?php echo "<marker>"; ?>` 这类可打印表达式，
  用于证明"落地后被执行"；仍不包含任何命令执行/回连；
- 不投递 .htaccess、不写系统目录、不做路径穿越落盘。
"""
from __future__ import annotations

import re
import uuid
from typing import Any, Optional
from urllib.parse import quote, urlsplit, urlunsplit

DANGEROUS_EXTS = (
    ".php", ".phtml", ".php3", ".php4", ".php5", ".pht", ".phar",
    ".jsp", ".jspx", ".asp", ".aspx", ".ashx", ".asmx", ".cgi", ".pl",
)

UPLOAD_ERROR_MARKERS = (
    "not allowed", "invalid file", "file type", "unsupported", "forbidden",
    "permission denied", "too large", "exceeded", "上传失败", "不允许", "文件类型",
    "非法文件", "禁止上传",
)

_BLOCKED_STATUS = (401, 403, 400, 413, 415, 422)

_FORM_RE = re.compile(r"<form\b[^>]*>.*?</form>", re.I | re.S)
_FILE_INPUT_RE = re.compile(
    r"<input\b[^>]*type\s*=\s*[\"']?file[\"']?[^>]*>", re.I
)
_INPUT_NAME_RE = re.compile(r"name\s*=\s*[\"']([^\"']+)[\"']", re.I)
_ACTION_RE = re.compile(r"action\s*=\s*[\"']([^\"']*)[\"']", re.I)
_ENCTYPE_RE = re.compile(r"enctype\s*=\s*[\"']([^\"']+)[\"']", re.I)


def find_upload_forms(html: str) -> list[dict[str, Any]]:
    """从 HTML 里提取 multipart 上传表单（action / 文件字段 / 其他字段）。"""
    if not isinstance(html, str):
        return []
    out: list[dict[str, Any]] = []
    for block in _FORM_RE.findall(html):
        enc = _ENCTYPE_RE.search(block)
        if not enc or "multipart/form-data" not in enc.group(1).lower():
            continue
        inputs = _FILE_INPUT_RE.findall(block)
        if not inputs:
            continue
        field = None
        for inp in inputs:
            m = _INPUT_NAME_RE.search(inp)
            if m:
                field = m.group(1)
                break
        action = _ACTION_RE.search(block)
        out.append({
            "action": action.group(1) if action else "",
            "file_field": field or "file",
            "inputs": [m.group(1) for m in _INPUT_NAME_RE.finditer(block)],
        })
    return out


def guess_file_field(html: str) -> Optional[str]:
    forms = find_upload_forms(html)
    return forms[0]["file_field"] if forms else None


def build_multipart(
    fields: dict[str, str],
    *,
    file_field: str,
    filename: str,
    content: str,
    content_type: str = "application/octet-stream",
    boundary: Optional[str] = None,
) -> tuple[str, str]:
    """构造 multipart/form-data 请求体（返回 body, Content-Type 头）。

    body 统一是 str：标记内容均为 ASCII，http_engine 会按 utf-8 编码发送。
    """
    boundary = boundary or f"----SentinelX{uuid.uuid4().hex}"
    lines: list[str] = []
    for name, value in (fields or {}).items():
        lines += [
            f"--{boundary}",
            f'Content-Disposition: form-data; name="{name}"',
            "",
            str(value),
        ]
    lines += [
        f"--{boundary}",
        f'Content-Disposition: form-data; name="{file_field}"; filename="{filename}"',
        f"Content-Type: {content_type}",
        "",
        content,
        f"--{boundary}--",
        "",
    ]
    return "\r\n".join(lines), f"multipart/form-data; boundary={boundary}"


def filename_variants(marker: str) -> list[dict[str, str]]:
    """常见上传绕过文件名/类型组合（顺序即优先级）。"""
    stem = f"sntl_{marker[:8]}"
    return [
        {"name": f"{stem}.php", "mime": "application/x-php", "prefix": "",
         "id": "ext-php", "hypothesis": "直接上传 .php 扩展名被接受并可访问",
         "note": "最直接的扩展名校验缺失"},
        {"name": f"{stem}.jpg.php", "mime": "image/jpeg", "prefix": "GIF89a\n",
         "id": "double-ext", "hypothesis": "双扩展名 .jpg.php 绕过扩展名黑名单",
         "note": "部分中间件只看最后一个点之前的扩展名"},
        {"name": f"{stem}.php%00.jpg", "mime": "image/jpeg", "prefix": "GIF89a\n",
         "id": "null-byte", "hypothesis": "文件名空字节截断绕过扩展名校验",
         "note": "PHP < 5.3.4 等旧运行时可能截断；仅作可行性判定"},
    ]


def _status(resp: Any) -> int:
    try:
        return int((resp or {}).get("status") or 0)
    except (TypeError, ValueError):
        return 0


def _body(resp: Any) -> str:
    if not isinstance(resp, dict):
        return ""
    return str(resp.get("body") or resp.get("body_preview") or "")


def _location(resp: Any) -> str:
    if not isinstance(resp, dict):
        return ""
    headers = resp.get("headers") or {}
    if isinstance(headers, dict):
        for k, v in headers.items():
            if str(k).lower() == "location":
                return str(v)
    return ""


def looks_blocked(resp: Any) -> bool:
    st = _status(resp)
    if st in (401, 403):
        return True
    body = _body(resp).lower()
    return any(m in body for m in UPLOAD_ERROR_MARKERS)


def judge_accepted(resp: Any) -> tuple[str, float, str]:
    """只判断"上传请求被服务端接受"（未验证落地）。"""
    if not isinstance(resp, dict):
        return "uncertain", 0.2, "上传无响应"
    if resp.get("error"):
        return "uncertain", 0.2, f"上传执行失败: {str(resp.get('error'))[:120]}"
    st = _status(resp)
    if looks_blocked(resp):
        return "fail", 0.8, f"上传被拒（{st}）或响应含拒绝特征"
    if st in (200, 201, 202, 204):
        return "success", 0.6, f"上传被接受（{st}），但未验证落地路径"
    if st in (301, 302, 303, 307, 308):
        loc = _location(resp).lower()
        if any(k in loc for k in ("login", "signin")):
            return "fail", 0.7, "上传被重定向到登录页"
        return "uncertain", 0.4, f"上传重定向到 {loc[:80]}，需追落地"
    if st in _BLOCKED_STATUS:
        return "fail", 0.7, f"上传被校验拒绝（{st}）"
    if st >= 500:
        return "uncertain", 0.3, f"服务端错误 {st}"
    return "uncertain", 0.35, f"状态 {st} 无法判定"


def judge_stored(upload_resp: Any, landing_resp: Any, marker: str) -> tuple[str, float, str]:
    """上传 + 访问落地文件，判定"文件真的落地且可访问"。"""
    accepted, conf, note = judge_accepted(upload_resp)
    if accepted == "fail":
        return "fail", conf, note
    if not isinstance(landing_resp, dict) or landing_resp.get("error"):
        return "uncertain", 0.4, "落地文件访问失败，无法证明可访问"
    st, body = _status(landing_resp), _body(landing_resp)
    if st == 200 and marker and marker in body:
        return "success", 0.92, f"落地文件可访问且含上传标记 {marker}（存储型上传）"
    if st == 200 and marker and marker not in body:
        return "uncertain", 0.5, "落地路径 200 但未回显标记（可能被重命名/转码）"
    if st == 404:
        return "uncertain", 0.55, "落地路径 404（上传被接受但落盘路径不可预测）"
    if st in (401, 403):
        return "uncertain", 0.5, f"落地文件被访问控制拦截（{st}）"
    return "uncertain", 0.4, f"落地访问状态 {st}，无法判定"


def judge_exec(landing_resp: Any, marker: str) -> tuple[str, float, str]:
    """判定"落地文件被执行"（exec 模式专用）。"""
    if not isinstance(landing_resp, dict):
        return "uncertain", 0.2, "无落地响应"
    if landing_resp.get("error"):
        return "uncertain", 0.2, f"落地访问失败: {str(landing_resp.get('error'))[:120]}"
    st, body = _status(landing_resp), _body(landing_resp)
    if st != 200:
        return "uncertain", 0.3, f"落地访问状态 {st}"
    if marker and marker in body and "<?php" not in body.lower():
        return "success", 0.9, "落地文件被执行：标记被求值且未回显源码"
    if "<?php" in body.lower() or "<?=" in body.lower():
        return "fail", 0.7, "落地文件以源码形式返回（未执行）"
    return "uncertain", 0.4, "落地响应未包含执行标记"


def _first_url(text: Any) -> Optional[str]:
    if not isinstance(text, str):
        return None
    m = re.search(r"https?://[^\s\"'<>]+", text)
    return m.group(0) if m else None


def _with_landing(template: str, filename: str) -> str:
    if "{filename}" in template:
        return template.replace("{filename}", quote(filename))
    base = template.rstrip("/")
    return f"{base}/{quote(filename)}"


def plan(
    signal: str,
    *,
    upload_url: Optional[str] = None,
    file_field: Optional[str] = None,
    marker: Optional[str] = None,
    landing_template: Optional[str] = None,
    mode: str = "stored",
    fields: Optional[dict[str, str]] = None,
    max_branches: int = 3,
) -> dict[str, Any]:
    """规划上传验证分支。返回 {"ok","family":"upload","branches":[...]}。"""
    from app.agents.branches import new_branch

    url = upload_url or _first_url(signal)
    if not url:
        return {"ok": False, "family": "upload", "reason": "缺少上传接口 URL"}

    field = file_field or guess_file_field(signal) or "file"
    marker = marker or f"SNTL_UPLOAD_{uuid.uuid4().hex[:10].upper()}"
    mode = "exec" if str(mode).lower() == "exec" else "stored"
    wants_landing = bool(landing_template)

    branches = []
    for variant in filename_variants(marker)[: max(1, max_branches)]:
        if mode == "exec":
            payload = f"{variant['prefix']}<?php echo \"{marker}\"; ?>"
        else:
            payload = f"{variant['prefix']}{marker}\n"
        body, content_type = build_multipart(
            fields or {},
            file_field=field,
            filename=variant["name"],
            content=payload,
            content_type=variant["mime"],
        )
        steps = [{
            "tool": "http_request",
            "args": {
                "method": "POST",
                "url": url,
                "headers": {"Content-Type": content_type},
                "body": body,
                "bodyEncoding": "raw",
                "label": f"upload:{variant['id']}",
            },
        }]
        if wants_landing:
            steps.append({
                "tool": "http_request",
                "args": {
                    "method": "GET",
                    "url": _with_landing(landing_template, variant["name"]),
                    "label": f"upload:landing:{variant['id']}",
                },
            })
        judge = (
            {"kind": "upload_stored", "marker": marker}
            if wants_landing else
            {"kind": "upload_accepted", "marker": marker}
        )
        if wants_landing and mode == "exec":
            judge = {"kind": "upload_exec", "marker": marker}

        branches.append(new_branch(
            "other",
            variant["hypothesis"],
            tool="http_request",
            args=steps[0]["args"],
            steps=steps,
            judge=judge,
            mechanism_pattern_id="file-upload",
            notes=variant["note"],
        ))
    return {"ok": True, "family": "upload", "upload_url": url, "field": field,
            "marker": marker, "mode": mode, "branches": branches}
