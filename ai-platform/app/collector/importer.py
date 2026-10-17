"""
导入器：把外部请求格式转为 RequestSpec。

支持：
- curl 命令（-H/-X/--data/--cookie/-k/--http1.0/--http2 等）
- Burp 原始请求（请求行 + 头 + 空行 + body）
- HAR（浏览器导出，取 entries[].request）
"""
from __future__ import annotations

import json
import shlex

from app.collector.spec import RequestSpec


def parse_curl(cmd: str) -> RequestSpec:
    if not cmd or not cmd.strip():
        return RequestSpec()
    tokens = shlex.split(cmd)
    if not tokens or tokens[0] != "curl":
        tokens = ["curl"] + tokens

    method = None
    url = ""
    headers = {}
    cookies = {}
    body = None
    body_encoding = "raw"
    http_version = "1.1"
    follow = True
    verify_tls = True

    i = 1
    while i < len(tokens):
        t = tokens[i]
        if t in ("-X", "--request") and i + 1 < len(tokens):
            method = tokens[i + 1].upper(); i += 2
        elif t in ("-H", "--header") and i + 1 < len(tokens):
            k, _, v = tokens[i + 1].partition(":")
            headers[k.strip()] = v.strip(); i += 2
        elif t in ("-b", "--cookie") and i + 1 < len(tokens):
            for part in tokens[i + 1].split(";"):
                k, _, v = part.strip().partition("=")
                if k:
                    cookies[k] = v
            i += 2
        elif t in ("-d", "--data", "--data-raw", "--data-binary") and i + 1 < len(tokens):
            body = tokens[i + 1]; i += 2
        elif t == "--data-urlencode" and i + 1 < len(tokens):
            body = tokens[i + 1]; body_encoding = "form"; i += 2
        elif t in ("-k", "--insecure"):
            verify_tls = False; i += 1
        elif t in ("-L", "--location"):
            follow = True; i += 1
        elif t == "--http1.0":
            http_version = "1.0"; i += 1
        elif t == "--http1.1":
            http_version = "1.1"; i += 1
        elif t == "--http2":
            http_version = "2"; i += 1
        elif t.startswith("http://") or t.startswith("https://"):
            url = t; i += 1
        else:
            i += 1

    if not method:
        method = "POST" if body else "GET"
    if not url:
        return RequestSpec()

    ct = headers.get("Content-Type", "") or headers.get("content-type", "")
    if "json" in ct.lower():
        body_encoding = "json"
    elif "x-www-form-urlencoded" in ct.lower():
        body_encoding = "form"
    elif "multipart" in ct.lower():
        body_encoding = "multipart"

    return RequestSpec(
        method=method, url=url, headers=headers, cookies=cookies,
        body=body, body_encoding=body_encoding, http_version=http_version,
        follow_redirects=follow, verify_tls=verify_tls,
    )


def parse_burp(raw: str) -> RequestSpec:
    if not raw or ("\r\n" not in raw and "\n" not in raw):
        return RequestSpec()
    text = raw.replace("\r\n", "\n")
    head, _, body = text.partition("\n\n")
    lines = head.split("\n")
    if not lines:
        return RequestSpec()

    first = lines[0].split(" ")
    if len(first) < 2:
        return RequestSpec()
    method = first[0].upper()
    path = first[1]
    http_version = first[2].split("/")[-1] if len(first) > 2 and "/" in first[2] else "1.1"

    headers = {}
    for line in lines[1:]:
        if ":" in line:
            k, _, v = line.partition(":")
            headers[k.strip()] = v.strip()

    host = headers.get("Host", "")
    scheme = "https" if "https" in raw.lower() else "http"
    url = f"{scheme}://{host}{path}" if host else path

    cookies = {}
    if "Cookie" in headers:
        for part in headers["Cookie"].split(";"):
            k, _, v = part.strip().partition("=")
            if k:
                cookies[k] = v

    body_encoding = "raw"
    ct = headers.get("Content-Type", "").lower()
    if "json" in ct:
        body_encoding = "json"
    elif "x-www-form-urlencoded" in ct:
        body_encoding = "form"
    elif "multipart" in ct:
        body_encoding = "multipart"

    return RequestSpec(
        method=method, url=url, headers=headers, cookies=cookies,
        body=body if body else None, body_encoding=body_encoding,
        http_version=http_version,
    )


def parse_har(har_json: dict | str) -> list[RequestSpec]:
    if isinstance(har_json, str):
        har_json = json.loads(har_json)
    entries = (har_json or {}).get("log", {}).get("entries", [])
    specs = []
    for e in entries:
        r = e.get("request", {})
        method = (r.get("method") or "GET").upper()
        url = r.get("url") or ""
        if not url:
            continue
        headers = {h["name"]: h["value"] for h in r.get("headers", []) if "name" in h}
        cookies = {c["name"]: c["value"] for c in r.get("cookies", []) if "name" in c}
        body = None
        post = r.get("postData") or {}
        if post:
            body = post.get("text")
        ct = headers.get("Content-Type", "").lower()
        body_encoding = "json" if "json" in ct else ("form" if "x-www-form-urlencoded" in ct else "raw")
        http_version = (r.get("httpVersion") or "HTTP/1.1").split("/")[-1]
        specs.append(RequestSpec(
            method=method, url=url, headers=headers, cookies=cookies,
            body=body, body_encoding=body_encoding, http_version=http_version,
        ))
    return specs


def parse_any(raw: str):
    s = (raw or "").strip()
    if s.startswith("{"):
        try:
            obj = json.loads(s)
            if "log" in obj:
                return parse_har(obj)
        except Exception:
            pass
    if s.startswith("curl "):
        return parse_curl(s)
    if s.split("\n", 1)[0].split(" ")[0] in (
        "GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "TRACE",
    ):
        return parse_burp(s)
    return RequestSpec()
