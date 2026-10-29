"""反序列化入口验证（CP-5 · 5.3）。

只验证"反序列化入口是否可达"，**不携带 gadget 链、不尝试命令执行**：
- 识别常见序列化格式（Java `rO0AB`、PHP `O:8:`、Python pickle、.NET `AAEAAAD/`、YAML `!!python`）；
- 投递两类小负载：benign（合法对象）与 malformed（截断流）；
- 判定依据是服务端是否回显反序列化错误（`InvalidClassException` / `unserialize(): Error` /
  `UnpicklingError` 等）——这说明"输入确实进了反序列化器"，属于入口可达证据，不是 RCE 证据；
- .NET 只做静态识别，不投递 BinaryFormatter 负载（避免触发不安全的反序列化）。
"""
from __future__ import annotations

import base64
import pickle
import re
from typing import Any, Optional
from urllib.parse import urlencode

FORMATS = ("java", "php", "python", "dotnet", "yaml")

ERROR_SIGNATURES: dict[str, tuple[str, ...]] = {
    "java": (
        "invalidclassexception", "classnotfoundexception", "streamcorruptedexception",
        "java.io.objectinputstream", "java.io.eofexception", "cannot deserialize",
        "deserialization", "invalid stream header",
    ),
    "php": (
        "unserialize()", "unserialize(", "notice: unserialize", "__php_incomplete_class",
        "unexpected end of", "unserialize error",
    ),
    "python": (
        "unpicklingerror", "invalid load key", "pickle", "unpickled",
    ),
    "dotnet": (
        "binaryformatter", "serializationexception", "system.runtime.serialization",
    ),
    "yaml": (
        "yaml.load", "constructerror", "!!python",
    ),
}

BLOCKED_MARKERS = ("blocked", "not allowed", "forbidden", "waf", "denied", "拦截")


def base64_pickle(value: Any = 1) -> str:
    """生成一个 benign 的 pickle（只含整数），不执行任何代码。"""
    return base64.b64encode(pickle.dumps(value, protocol=4)).decode("ascii")


def payloads(fmt: str) -> list[dict[str, str]]:
    """返回 [(variant, payload)]：benign + malformed。"""
    if fmt == "java":
        return [
            {"variant": "benign", "value": "rO0ABXQABHRlc3Q=",
             "note": "合法序列化 String（java.lang.String），不带 gadget"},
            {"variant": "malformed", "value": "rO0ABQ==",
             "note": "截断的 Java 序列化流（仅探测入口）"},
        ]
    if fmt == "php":
        return [
            {"variant": "benign", "value": 'O:8:"stdClass":1:{s:4:"test";s:4:"test";}',
             "note": "stdClass 对象，无魔术方法"},
            {"variant": "malformed", "value": 'O:8:"stdClass":1:{',
             "note": "截断的 PHP 序列化串"},
        ]
    if fmt == "python":
        # pickle.dumps(1, protocol=4) == b"\x80\x04K\x01."
        return [
            {"variant": "benign", "value": base64_pickle(1),
             "note": "pickle 整数 1，不导入任何模块"},
            {"variant": "malformed", "value": base64.b64encode(b"\x80\x04\x95").decode(),
             "note": "截断的 pickle 流"},
        ]
    if fmt == "dotnet":
        # 只投递 BinaryFormatter 头 + 空/截断流，触发解析错误，不携带任何 gadget
        return [
            {"variant": "benign", "value": "AAEAAAD/////AQAAAAAAAAA=",
             "note": ".NET BinaryFormatter 空图（无类型）"},
            {"variant": "malformed", "value": "AAEAAAD/////",
             "note": "截断的 BinaryFormatter 流"},
        ]
    if fmt == "yaml":
        return [
            {"variant": "benign", "value": "a: 1\nb: [1, 2]",
             "note": "普通 YAML，无 python tag"},
            {"variant": "malformed", "value": "a: [1, 2",
             "note": "截断 YAML（仅触发解析错误，不投 !!python 负载）"},
        ]
    return []


def _base64_pickle_like(text: str) -> bool:
    """扫描文本中的 base64 片段，解码后以 pickle 0x80 开头的才算。"""
    for m in re.finditer(r"[A-Za-z0-9+/]{6,}={0,2}", text):
        cand = m.group(0)
        try:
            raw = base64.b64decode(cand + "=" * (-len(cand) % 4), validate=False)
        except Exception:  # noqa: BLE001
            continue
        if raw[:1] == b"\x80":
            return True
    return False


def detect(text: Any) -> list[str]:
    """从任意文本中识别序列化格式（去重保序）。"""
    if not isinstance(text, str):
        return []
    low = text.lower()
    found: list[str] = []
    if "ro0ab" in low or "aced0005" in low or "java serialized" in low:
        found.append("java")
    if re.search(r'\b(?:O|a|s|i|b):\d+[:;{]', text) or "unserialize" in low:
        found.append("php")
    if "\\x80\\x04" in low or "pickle" in low or _base64_pickle_like(text):
        found.append("python")
    if "aaeaaad" in low or "binaryformatter" in low:
        found.append("dotnet")
    if "!!python" in low or "yaml.load" in low:
        found.append("yaml")
    return found


def detect_param(url: str, explicit: Optional[str] = None) -> Optional[str]:
    if explicit:
        return explicit
    hints = ("data", "payload", "token", "viewstate", "obj", "object", "session",
             "cookie", "state", "input", "serialized", "value")
    try:
        from urllib.parse import parse_qsl, urlsplit
        params = dict(parse_qsl(urlsplit(url).query, keep_blank_values=True))
    except ValueError:
        return None
    for name in params:
        if name.lower() in hints:
            return name
    return next(iter(params), None)


def set_param(url: str, param: str, value: str) -> str:
    from urllib.parse import parse_qsl, urlsplit, urlunsplit

    parts = urlsplit(url)
    params = dict(parse_qsl(parts.query, keep_blank_values=True))
    params[param] = value
    return urlunsplit((parts.scheme, parts.netloc, parts.path,
                       urlencode(params, doseq=True), parts.fragment))


def judge(resp: Any, spec: dict[str, Any] | None = None) -> tuple[str, float, str]:
    spec = spec or {}
    if not isinstance(resp, dict):
        return "uncertain", 0.2, "无响应"
    if resp.get("error"):
        return "uncertain", 0.2, f"执行失败: {str(resp.get('error'))[:120]}"
    try:
        status = int(resp.get("status") or 0)
    except (TypeError, ValueError):
        status = 0
    body = str(resp.get("body") or resp.get("body_preview") or "")
    low = body.lower()
    fmt = str(spec.get("format") or "")
    variant = str(spec.get("variant") or "benign")

    if status in (401, 403):
        return "fail", 0.75, f"反序列化请求被拒（{status}）"
    if any(m in low for m in BLOCKED_MARKERS):
        return "fail", 0.7, "响应含拦截/WAF 特征"

    sigs = ERROR_SIGNATURES.get(fmt, ())
    if any(s in low for s in sigs):
        conf = 0.85 if variant == "malformed" else 0.75
        return "success", conf, f"响应回显 {fmt} 反序列化错误，入口可达"

    if status >= 500:
        return "uncertain", 0.5, f"服务端错误 {status}，可能是反序列化异常但无明确特征"
    if status == 400:
        return "uncertain", 0.4, "400 但无序列化错误特征，无法确认入口"
    if status == 200:
        return "uncertain", 0.35, "负载被接受但无错误回显，入口未证实"
    return "uncertain", 0.3, f"状态 {status} 无法判定"


def judge_diff(results: list[dict], spec: dict[str, Any] | None = None) -> tuple[str, float, str]:
    """差分判定：同一参数下 benign vs malformed 的响应差异。"""
    spec = spec or {}
    if len(results) < 2:
        return "uncertain", 0.25, "差分判定需要 benign + malformed 两条响应"
    benign, malformed = results[0], results[-1]
    if not isinstance(benign, dict) or not isinstance(malformed, dict):
        return "uncertain", 0.2, "差分响应缺失"
    if benign.get("error") or malformed.get("error"):
        return "uncertain", 0.3, "差分请求执行失败"
    fmt = str(spec.get("format") or "")
    mal_low = str(malformed.get("body") or malformed.get("body_preview") or "").lower()
    if any(s in mal_low for s in ERROR_SIGNATURES.get(fmt, ())):
        return "success", 0.85, f"malformed 负载触发 {fmt} 解析错误（入口可达）"

    st_b = int(benign.get("status") or 0)
    st_m = int(malformed.get("status") or 0)
    body_b = str(benign.get("body") or benign.get("body_preview") or "")
    body_m = str(malformed.get("body") or malformed.get("body_preview") or "")
    if st_b != st_m:
        return "success", 0.65, f"benign({st_b}) 与 malformed({st_m}) 状态不同，说明负载进入解析"
    if st_b == 200 and body_b.strip() and body_b == body_m:
        return "fail", 0.7, "两种负载响应完全一致，未见反序列化行为"
    if st_b >= 500 and st_m >= 500:
        return "uncertain", 0.5, "两侧均 5xx，无法区分是否反序列化"
    return "uncertain", 0.4, "响应差异不足以判定"


def _first_url(text: Any) -> Optional[str]:
    if not isinstance(text, str):
        return None
    m = re.search(r"https?://[^\s\"'<>]+", text)
    return m.group(0) if m else None


def plan(
    signal: str,
    *,
    url: Optional[str] = None,
    param: Optional[str] = None,
    fmt: Optional[str] = None,
    method: str = "GET",
    max_branches: int = 2,
) -> dict[str, Any]:
    from app.agents.branches import new_branch

    detected = detect(signal)
    fmt = (fmt or (detected[0] if detected else "")).lower()
    if fmt not in FORMATS:
        return {"ok": False, "family": "deser", "detected": detected,
                "reason": "信号中未识别到序列化格式"}
    if fmt == "dotnet":
        # 只投递 BinaryFormatter 头/截断流，不携带 gadget
        pass
    if fmt not in FORMATS:
        return {"ok": False, "family": "deser", "detected": detected,
                "reason": "信号中未识别到序列化格式"}

    target = url or _first_url(signal)
    if not target:
        return {"ok": False, "family": "deser", "detected": detected,
                "reason": "缺少包含序列化参数的 URL"}
    name = detect_param(target, param)
    if not name:
        return {"ok": False, "family": "deser", "detected": detected,
                "reason": "URL 中没有可注入的序列化参数"}

    def _args(value: str, variant: str) -> dict[str, Any]:
        if method.upper() == "POST":
            return {
                "method": "POST", "url": target,
                "headers": {"Content-Type": "application/x-www-form-urlencoded"},
                "body": urlencode({name: value}), "bodyEncoding": "raw",
                "label": f"deser:{fmt}:{variant}",
            }
        return {
            "method": "GET", "url": set_param(target, name, value),
            "label": f"deser:{fmt}:{variant}",
        }

    items = payloads(fmt)
    variants = items[: max(1, max_branches - 1)] if max_branches >= 2 else []
    branches = []
    for item in variants:
        branches.append(new_branch(
            "other",
            f"参数 {name} 存在 {fmt} 反序列化入口（{item['variant']} 负载可达）",
            tool="http_request",
            args=_args(item["value"], item["variant"]),
            judge={"kind": "deser", "format": fmt, "variant": item["variant"]},
            mechanism_pattern_id="deserialization",
            notes=item["note"],
        ))
    if len(items) >= 2:
        benign, malformed = items[0], items[-1]
        steps = [
            {"tool": "http_request", "args": _args(benign["value"], "benign")},
            {"tool": "http_request", "args": _args(malformed["value"], "malformed")},
        ]
        branches.append(new_branch(
            "other",
            f"参数 {name} 的 {fmt} 反序列化入口可由 benign/malformed 差分证实",
            tool="http_request",
            args=steps[0]["args"],
            steps=steps,
            judge={"kind": "deser_diff", "format": fmt},
            mechanism_pattern_id="deserialization",
            notes="差分判定：服务端吞掉异常时仍可凭状态/错误差异识别入口",
        ))
    return {"ok": True, "family": "deser", "detected": detected, "format": fmt,
            "url": target, "param": name, "branches": branches[:max_branches]}
