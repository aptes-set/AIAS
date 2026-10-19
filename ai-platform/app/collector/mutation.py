"""
M7 变异矩阵 + 差分对比（纯函数，复用 RequestSpec/ResponseSpec，无新数据结构）。

对外：
- generate_variants(spec, dimensions=None) -> [(dimension, label, RequestSpec)]
- generate_one(spec, dimension, value)     -> RequestSpec | None
- compare_responses(baseline, results)     -> dict（可直接 JSON 返回）

证据绑定由 HttpEngine.execute 完成，本模块不写库。
"""
from __future__ import annotations

from dataclasses import replace
from typing import Optional
from urllib.parse import urlsplit, urlunsplit

from app.collector.spec import RequestSpec, ResponseSpec


WATCH_HEADERS = (
    "set-cookie", "location", "server", "www-authenticate",
    "x-powered-by", "content-type", "content-length",
)

_METHODS = ["GET", "POST", "HEAD", "OPTIONS", "PUT", "PATCH", "DELETE"]

_UA = {
    "browser": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0 Safari/537.36",
    "googlebot": "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
    "empty": "",
    "internal": "SentinelX-Internal/1.0",
}

_CT = {
    "json": ("application/json", '{"x":1}'),
    "form": ("application/x-www-form-urlencoded", "x=1"),
    "xml": ("application/xml", '<?xml version="1.0"?><x>1</x>'),
    "multipart": (
        "multipart/form-data; boundary=----X",
        "------X\r\nContent-Disposition: form-data; name=\"x\"\r\n\r\n1\r\n------X--",
    ),
}


# ---------- 各维度生成（返回 list[(label, spec)]） ----------

def _v_host(spec: RequestSpec, host: str = "evil.example.com"):
    h = dict(spec.headers or {})
    return [
        (f"Host: {host}", replace(spec, headers={**h, "Host": host})),
        ("X-Forwarded-Host", replace(spec, headers={**h, "X-Forwarded-Host": host})),
        ("X-Forwarded-For", replace(spec, headers={**h, "X-Forwarded-For": "127.0.0.1"})),
        ("X-Real-IP", replace(spec, headers={**h, "X-Real-IP": "127.0.0.1"})),
        ("Forwarded", replace(spec, headers={**h, "Forwarded": f"for=127.0.0.1;host={host};proto=http"})),
    ]


def _v_method(spec: RequestSpec):
    out, orig = [], (spec.method or "GET").upper()
    for m in _METHODS:
        if m != orig:
            out.append((m, replace(spec, method=m)))
    h = dict(spec.headers or {})
    for m in ("POST", "DELETE", "PUT"):
        out.append((f"X-HTTP-Method-Override: {m}",
                    replace(spec, method="GET", headers={**h, "X-HTTP-Method-Override": m})))
    if orig == "POST":
        sep = "&" if "?" in spec.url else "?"
        for m in ("DELETE", "PUT"):
            out.append((f"_method={m}", replace(spec, url=f"{spec.url}{sep}_method={m}")))
    return out


def _v_path(spec: RequestSpec):
    out = []
    parts = urlsplit(spec.url)
    path = parts.path or "/"

    def _rebuild(p: str) -> str:
        return urlunsplit((parts.scheme, parts.netloc, p, parts.query, parts.fragment))

    if not path.startswith("//"):
        out.append(("//prefix", replace(spec, url=_rebuild("//" + path.lstrip("/")))))
    out.append(("/./", replace(spec, url=_rebuild("/./" + path.lstrip("/")))))
    out.append(("upper", replace(spec, url=_rebuild(path.upper()))))
    if not path.endswith("/"):
        out.append(("trailing-slash", replace(spec, url=_rebuild(path + "/"))))
    if "/" in path[1:]:
        segs = path.lstrip("/").split("/", 1)
        encoded = "/%2f" + segs[1] if len(segs) == 2 else path
        out.append(("encode-2f", replace(spec, url=_rebuild(encoded))))
    out.append(("semicolon", replace(spec, url=_rebuild(path + ";x=y"))))
    if path.count("/") >= 2:
        segs = path.rstrip("/").split("/")
        parent = "/".join(segs[:-1]) + "/../" + segs[-1]
        if not parent.startswith("/"):
            parent = "/" + parent
        out.append(("..", replace(spec, url=_rebuild(parent))))
    return out


def _v_ua(spec: RequestSpec):
    h = dict(spec.headers or {})
    return [(name, replace(spec, headers={**h, "User-Agent": ua})) for name, ua in _UA.items()]


def _v_cookie(spec: RequestSpec):
    return [
        ("empty", replace(spec, cookies={})),
        ("role=admin", replace(spec, cookies={**(spec.cookies or {}), "role": "admin"})),
        ("debug=1", replace(spec, cookies={**(spec.cookies or {}), "debug": "1"})),
    ]


def _v_protocol(spec: RequestSpec):
    cur = (spec.http_version or "1.1")
    return [(f"HTTP/{v}", replace(spec, http_version=v)) for v in ("1.0", "1.1", "2") if v != cur]


def _v_content_type(spec: RequestSpec):
    if (spec.method or "GET").upper() not in ("POST", "PUT", "PATCH"):
        return []
    h = dict(spec.headers or {})
    return [
        (name, replace(spec, headers={**h, "Content-Type": ct}, body=body, body_encoding="raw"))
        for name, (ct, body) in _CT.items()
    ]


def _v_referer(spec: RequestSpec):
    h = dict(spec.headers or {})
    parts = urlsplit(spec.url)
    origin = f"{parts.scheme}://{parts.netloc}"
    return [
        ("same-origin", replace(spec, headers={**h, "Referer": origin + "/"})),
        ("external", replace(spec, headers={**h, "Referer": "https://evil.example.com/"})),
        ("empty", replace(spec, headers={**h, "Referer": ""})),
    ]


_GEN = {
    "host": _v_host,
    "method": _v_method,
    "path": _v_path,
    "ua": _v_ua,
    "cookie": _v_cookie,
    "protocol": _v_protocol,
    "contentType": _v_content_type,
    "referer": _v_referer,
}


def list_dimensions() -> list:
    return list(_GEN.keys())


def generate_variants(spec: RequestSpec, dimensions: Optional[list] = None,
                      max_per_dim: int = 10) -> list:
    """返回 [(dimension, label, RequestSpec)]；失败的单维度自动跳过。"""
    dims = dimensions or list(_GEN.keys())
    out = []
    for d in dims:
        fn = _GEN.get(d)
        if fn is None:
            continue
        try:
            items = fn(spec)
        except Exception:
            continue
        for label, s in items[:max_per_dim]:
            out.append((d, label, s))
    return out


def generate_one(spec: RequestSpec, dimension: str, value: str):
    """按单一 (dimension, label) 生成一个 RequestSpec；未命中返回 None。"""
    fn = _GEN.get(dimension)
    if fn is None:
        return None
    for label, s in fn(spec):
        if label == value:
            return s
    return None


# ---------- 差分对比 ----------

def _body_len(resp: ResponseSpec) -> int:
    return len(resp.body.encode("utf-8", errors="replace")) if resp.body else 0


def _header_subset(resp: ResponseSpec) -> dict:
    h = resp.headers or {}
    return {k.lower(): v for k, v in h.items() if k.lower() in WATCH_HEADERS}


def compare_responses(baseline: ResponseSpec, results: list) -> dict:
    """
    results: [(dimension, label, ResponseSpec), ...]
    返回 dict（可直接 JSON），无新 dataclass。
    """
    base_len = _body_len(baseline)
    base_hash = baseline.body_hash
    base_status = baseline.status
    base_ms = baseline.elapsed_ms or 0
    base_hdrs = _header_subset(baseline)

    len_th = max(20, int(base_len * 0.05))
    time_th = max(500, int(base_ms * 0.5))

    rows = []
    interesting = 0
    for dim, label, resp in results:
        r_len = _body_len(resp)
        hdrs = _header_subset(resp)
        hdr_diff = {}
        for k in set(base_hdrs) | set(hdrs):
            if base_hdrs.get(k) != hdrs.get(k):
                hdr_diff[k] = {"base": base_hdrs.get(k), "cur": hdrs.get(k)}

        diff_status = resp.status != base_status
        diff_length = abs(r_len - base_len) >= len_th
        diff_hash = bool(resp.body_hash and base_hash and resp.body_hash != base_hash)
        diff_time = abs((resp.elapsed_ms or 0) - base_ms) >= time_th

        score = (10 if diff_status else 0) + (5 if diff_length else 0) \
              + (3 if diff_hash else 0) + (5 * len(hdr_diff)) + (2 if diff_time else 0)
        is_int = score > 0 or bool(resp.error)
        if is_int:
            interesting += 1

        rows.append({
            "dimension": dim,
            "label": label,
            "status": resp.status,
            "bodyLen": r_len,
            "bodyHash": resp.body_hash,
            "elapsedMs": resp.elapsed_ms,
            "exchangeId": resp.exchange_id,
            "error": resp.error,
            "diffStatus": diff_status,
            "diffLength": diff_length,
            "diffHash": diff_hash,
            "diffHeaders": hdr_diff,
            "diffTime": diff_time,
            "interesting": is_int,
            "score": score,
        })

    rows.sort(key=lambda r: r["score"], reverse=True)
    return {
        "baseline": {
            "status": base_status,
            "bodyLen": base_len,
            "bodyHash": base_hash,
            "elapsedMs": base_ms,
            "exchangeId": baseline.exchange_id,
        },
        "rows": rows,
        "interestingCount": interesting,
        "total": len(rows),
    }
