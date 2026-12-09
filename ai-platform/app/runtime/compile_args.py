"""意图 → 参数编译（1B 核心 / 任务书 §三）。

Reasoner 只输出 `next_action`（自然语言计划），`DecisionFrame` 里原先没有参数字段；
`service.step` 只有 `_default_args()`（按工具名枚举 13 个），其余 110 个工具拿到 `{}`
→ schema 校验必挂（生产库 21 条 invalid_args 全是这么来的）。

四级优先级（严格按批准口径，source 取值固定为这四个）：

  ① from_hint          `frame.args_hint`（模型显式给的结构化参数，最高优先）
  ② from_next_action   `next_action` 里的 URL / HTTP 方法 / key=value 形式的 session/channel/token
  ③ from_observation   上一步 observation 的真实 url、会话 id、body 里出现的 JWT；
                       以及当前 session 摘要里已有的会话
  ④ from_target        `task.target`（最保守的兜底，只填 url/host/端口这类"目标级"参数）

行为约束：
  · 只填 input_schema 声明过的键（避免 additionalProperties=false 的 schema 被污染）；
  · 每个键记来源（`sources[key]`），service 写 `compiled_args` 事件时用它追责；
  · 纯函数、不联网、不看全局状态，方便单测。
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

URL_RE = re.compile(r"https?://[^\s\"'<>()（）\[\]，。；;、]+", re.I)
METHOD_RE = re.compile(r"\b(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\b")
KV_RE = re.compile(
    r"\b(sessionId|session_id|channel_id|channelId|token|captchaCode|cve_id)\b"
    r"\s*[=:：]\s*([A-Za-z0-9_\-\.]{3,})"
)
JWT_RE = re.compile(r"eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{4,}")
BODY_RE = re.compile(r"\bbody\s*[=:：]\s*(\{.*?\}|\[.*?\])", re.S)
# 路径片段：/api/v1/orders/1 这种，从 next_action 里抽"显式写出的路径"（判据 ④ 会用到）
PATH_RE = re.compile(r"(?<![\w.])/(?:[A-Za-z0-9_\-.~%]+/?)+")

SOURCE_HINT = "from_hint"
SOURCE_NEXT_ACTION = "from_next_action"
SOURCE_OBSERVATION = "from_observation"
SOURCE_TARGET = "from_target"
SOURCES = (SOURCE_HINT, SOURCE_NEXT_ACTION, SOURCE_OBSERVATION, SOURCE_TARGET)

# 这些键名等价，合并时按同义处理（schema 里叫哪个就填哪个）
_SYNONYMS = {
    "sessionid": ("sessionId", "session_id", "sid"),
    "channelid": ("channel_id", "channelId"),
}
MAX_ARG_TEXT = 2000


def _clip(value: Any, limit: int = MAX_ARG_TEXT) -> Any:
    if isinstance(value, str):
        return value[:limit]
    return value


def _first_url(text: str) -> str:
    match = URL_RE.search(str(text or ""))
    if not match:
        return ""
    return match.group(0).rstrip(".,;)]}'\"")


def explicit_paths(text: str) -> list[str]:
    """next_action 里显式写出的路径（判据 ④ 用它做匹配，不含 query）。"""
    out: list[str] = []
    for match in PATH_RE.finditer(str(text or "")):
        candidate = match.group(0).rstrip(".,;)]}'\"")
        if candidate and candidate != "/" and candidate not in out:
            out.append(candidate)
    return out


def _host_port(url: str) -> tuple[str, int | None]:
    try:
        parsed = urlparse(url if "://" in url else f"http://{url}")
    except ValueError:
        return "", None
    host = parsed.hostname or ""
    port = parsed.port
    if port is None:
        port = 443 if parsed.scheme == "https" else 80 if parsed.scheme == "http" else None
    return host, port


def _canonical_keys(name: str) -> tuple[str, ...]:
    low = str(name).lower()
    return (name,) + _SYNONYMS.get(low, ())


def _from_next_action(frame: Any, props: set[str]) -> dict[str, Any]:
    """② 从 next_action 抽：URL / 方法 / key=value。"""
    text = str(getattr(frame, "next_action", "") or "")
    if not text:
        return {}
    out: dict[str, Any] = {}
    url = _first_url(text)
    host, port = _host_port(url) if url else ("", None)
    method_match = METHOD_RE.search(text)
    body_match = BODY_RE.search(text)
    paths = explicit_paths(text)

    for prop in props:
        low = prop.lower()
        if low == "url" and url:
            out[prop] = url
        elif low in ("host", "hostname") and host:
            out[prop] = host
        elif low == "port" and port:
            out[prop] = port
        elif low in ("ports",) and port:
            out[prop] = [port]
        elif low == "method" and method_match:
            out[prop] = method_match.group(1).upper()
        elif low in ("path", "uri") and paths:
            out[prop] = paths[0]
        elif low == "body" and body_match:
            out[prop] = body_match.group(1)[:MAX_ARG_TEXT]

    for key, value in KV_RE.findall(text):
        for prop in props:
            if key in _canonical_keys(prop) or prop.lower() == key.lower():
                out.setdefault(prop, _clip(value))
    return out


def _from_observation(observation: dict[str, Any] | None, props: set[str]) -> dict[str, Any]:
    """③ 从上一步 observation 抽：真实 URL / 会话 / token，外加当前 session 摘要。"""
    observation = observation or {}
    data = observation.get("data") if isinstance(observation.get("data"), dict) else {}
    url = str(data.get("url") or data.get("final_url") or observation.get("url") or "")
    host, port = _host_port(url) if url else ("", None)
    preview = str(data.get("body_preview") or "")
    jwt_match = JWT_RE.search(preview)
    session_ids = _session_ids(observation)

    out: dict[str, Any] = {}
    for prop in props:
        low = prop.lower()
        if low == "url" and url:
            out[prop] = url
        elif low in ("host", "hostname") and host:
            out[prop] = host
        elif low == "port" and port:
            out[prop] = port
        elif low in ("ports",) and port:
            out[prop] = [port]
        elif low in ("sessionid", "session_id", "sid") and session_ids:
            out[prop] = session_ids[0]
        elif low in ("channel_id", "channelid") and session_ids:
            # pivot 的 channel_id 常与会话同名（实测 lab-l2），先给会话 id 当提示
            out[prop] = session_ids[0]
        elif low == "token" and jwt_match:
            out[prop] = jwt_match.group(0)
        elif low == "baseurl" and url:
            parsed = urlparse(url)
            out[prop] = f"{parsed.scheme}://{parsed.netloc}"
    return out


def _session_ids(observation: dict[str, Any]) -> list[str]:
    ids: list[str] = []
    for key in ("session_id", "sessionId", "channel_id", "channelId"):
        value = observation.get(key)
        if isinstance(value, str) and value and value not in ids:
            ids.append(value)
    data = observation.get("data") if isinstance(observation.get("data"), dict) else {}
    for key in ("session_id", "sessionId", "channel_id", "channelId", "current"):
        value = data.get(key)
        if isinstance(value, str) and value and value not in ids:
            ids.append(value)
    session = observation.get("session") if isinstance(observation.get("session"), dict) else {}
    for item in (session.get("sessions") or [])[:4]:
        if isinstance(item, dict):
            for key in ("sessionId", "session_id", "id"):
                value = item.get(key)
                if isinstance(value, str) and value and value not in ids:
                    ids.append(value)
    return ids


def compile_args(
    tool: str,
    frame: Any,
    *,
    schema: dict[str, Any] | None = None,
    target_args: dict[str, Any] | None = None,
    observation: dict[str, Any] | None = None,
    session: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, str]]:
    """返回 (args, sources)。sources[key] ∈ {from_hint, from_next_action, from_observation, from_target}。"""
    schema = schema or {}
    props = {str(k) for k in (schema.get("properties") or {})}
    required = [str(x) for x in (schema.get("required") or [])]
    allowed = props | set(required)

    hint = getattr(frame, "args_hint", None)
    hint = dict(hint) if isinstance(hint, dict) else {}
    sampled_observation = dict(observation or {})
    if session and "session" not in sampled_observation:
        sampled_observation["session"] = session

    layers: list[tuple[str, dict[str, Any]]] = [
        (SOURCE_HINT, {k: _clip(v) for k, v in hint.items()
                       if k in allowed and v not in (None, "", [], {})}),
        (SOURCE_NEXT_ACTION, _from_next_action(frame, allowed)),
        (SOURCE_OBSERVATION, _from_observation(sampled_observation, allowed)),
        (SOURCE_TARGET, {k: _clip(v) for k, v in (target_args or {}).items()
                         if k in allowed and v not in (None, "", [], {})}),
    ]

    args: dict[str, Any] = {}
    sources: dict[str, str] = {}
    for source_name, values in layers:
        for key, value in values.items():
            if key in args and args[key] not in (None, "", [], {}):
                continue
            args[key] = value
            sources[key] = source_name

    # 简单类型纠正：schema 要 integer/array，但抽到的是字符串
    for key, spec in (schema.get("properties") or {}).items():
        if key not in args or not isinstance(spec, dict):
            continue
        want = str(spec.get("type") or "")
        value = args[key]
        if want == "integer" and isinstance(value, str) and value.isdigit():
            args[key] = int(value)
        elif want == "array" and isinstance(value, str):
            args[key] = [value]
    return args, sources


def missing_required(schema: dict[str, Any] | None, args: dict[str, Any]) -> list[str]:
    schema = schema or {}
    return [str(k) for k in (schema.get("required") or [])
            if k not in args or args[k] in (None, "", [], {})]


def build_available(task: dict[str, Any], observation: dict[str, Any] | None = None,
                    session: dict[str, Any] | None = None) -> dict[str, Any]:
    """喂给 arg_hints 的「可复用值」：target / 上一步 url / 会话 / token。"""
    target = str(task.get("target") or "")
    data = (observation or {}).get("data") if isinstance((observation or {}).get("data"), dict) else {}
    url = str(data.get("url") or data.get("final_url") or target)
    host, port = _host_port(url) if url else ("", None)
    ids = _session_ids(observation or {})
    token_match = JWT_RE.search(str(data.get("body_preview") or ""))
    available: dict[str, Any] = {
        "target": target,
        "url": url,
        "host": host,
        "port": port,
    }
    if ids:
        available["sessionId"] = ids[0]
        available["channel_id"] = ids[0]
    if token_match:
        available["token"] = token_match.group(0)[:200]
    sessions = (session or {}).get("sessions") or []
    if sessions and isinstance(sessions[0], dict):
        session_ids = [str(s.get("sessionId") or s.get("id") or "") for s in sessions[:4]]
        available["sessions"] = [x for x in session_ids if x]
    return {k: v for k, v in available.items() if v not in (None, "", [], {})}
