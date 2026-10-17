"""
导出器：把 RequestSpec 转为可复现格式。

- to_curl：可直接粘贴执行的 curl 命令（M7 自动深入用）
- to_har：打包多个 (RequestSpec, ResponseSpec) 为标准 HAR 1.2
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from app.collector.spec import RequestSpec, ResponseSpec


def _shq(s: str) -> str:
    return "'" + str(s).replace("'", "'\\''") + "'"


def to_curl(spec: RequestSpec) -> str:
    parts = ["curl"]
    if spec.method and spec.method.upper() != "GET":
        parts += ["-X", spec.method.upper()]
    for k, v in (spec.headers or {}).items():
        parts += ["-H", _shq(f"{k}: {v}")]
    if spec.cookies:
        cookie_str = "; ".join(f"{k}={v}" for k, v in spec.cookies.items())
        parts += ["-b", _shq(cookie_str)]
    if spec.body is not None:
        parts += ["--data-raw", _shq(spec.body)]
    if spec.http_version == "1.0":
        parts += ["--http1.0"]
    elif spec.http_version == "2":
        parts += ["--http2"]
    if not spec.verify_tls:
        parts += ["-k"]
    if not spec.follow_redirects:
        parts += ["--max-redirs", "0"]
    if spec.proxy:
        parts += ["-x", _shq(spec.proxy)]
    parts.append(_shq(spec.url))
    return " ".join(parts)


def _har_entry(spec: RequestSpec, resp: ResponseSpec | None = None) -> dict:
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    req = {
        "method": spec.method.upper(),
        "url": spec.url,
        "httpVersion": f"HTTP/{spec.http_version}",
        "headers": [{"name": k, "value": v} for k, v in (spec.headers or {}).items()],
        "cookies": [{"name": k, "value": v} for k, v in (spec.cookies or {}).items()],
        "queryString": [],
        "headersSize": -1,
        "bodySize": len((spec.body or "").encode("utf-8")),
    }
    if spec.body is not None:
        req["postData"] = {"mimeType": spec.headers.get("Content-Type", "text/plain"), "text": spec.body}

    return {
        "startedDateTime": now,
        "time": (resp.elapsed_ms if resp and resp.elapsed_ms else 0),
        "request": req,
        "response": {
            "status": (resp.status if resp else 0),
            "statusText": "",
            "httpVersion": f"HTTP/{spec.http_version}",
            "headers": [{"name": k, "value": v} for k, v in ((resp.headers if resp else {}) or {}).items()],
            "cookies": [],
            "content": {
                "size": len(((resp.body if resp else "") or "").encode("utf-8")),
                "mimeType": (resp.headers.get("Content-Type", "text/plain") if resp else "text/plain"),
                "text": (resp.body if resp else ""),
            },
            "redirectURL": "",
            "headersSize": -1,
            "bodySize": len(((resp.body if resp else "") or "").encode("utf-8")),
        },
        "cache": {},
        "timings": {"send": 0, "wait": (resp.elapsed_ms if resp and resp.elapsed_ms else 0), "receive": 0},
    }


def to_har(pairs) -> dict:
    entries = [_har_entry(s, r) for s, r in (pairs or [])]
    return {
        "log": {
            "version": "1.2",
            "creator": {"name": "Sentinel-X HttpEngine", "version": "5.0"},
            "entries": entries,
        }
    }


def to_har_json(pairs) -> str:
    return json.dumps(to_har(pairs), ensure_ascii=False, indent=2)
