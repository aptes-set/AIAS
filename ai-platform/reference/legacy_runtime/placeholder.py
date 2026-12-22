"""Cross-step placeholder resolution (PH-01..PH-04).

问题：多步链路里，第 N 步的参数往往只能由第 N-1 步的响应填出来（token /
session / 上一步 URL）。模型要么把值抄进 ``args_hint``（抄错就 403，抄对也不
可复现），要么每一步都手工重复上一步的结果。两种做法都让"链路"断在模型手里。

本模块只做一件事：在 ``executor`` 里把 ``args`` 字符串中的占位符替换成
**前序步骤真实产出**的值，并把替换记录交回给调用方（service 写
``compiled_args`` 事件时用）。

语法（最小集，不做表达式、不做函数）：

    {{step1.token}}        第 1 步 observation.data 的字段（字段不在 data 里时
                           回落到该步 body 解析出来的 JSON 字段 —— 见下）
    {{step2.body.session}} 显式从某一步的 body JSON 取字段
    {{last.url}}           最近一步的 url
    {{last.body.x}}        最近一步 body JSON 的字段 x
    {{session.cookie}}      当前会话的全部 cookie（``k=v; k2=v2``）
    {{session.cookie.sid}}  当前会话的单个 cookie

硬约束：

* **未定义的引用不是空串**。静默替换成 ``""`` 会让请求带着空 token 打到靶场，
  403 看起来像"靶场不配合"，实际是占位符写错了。这里抛
  :class:`PlaceholderError`，``error=placeholder_undefined`` 并附
  ``available``（当前真正可用的键），模型下一步就能自我纠正。
* **循环引用不许把进程打死**。``{{last.body.x}}`` 解析出来的值本身又含
  ``{{last.body.x}}`` 时，深度上限 + 表达式栈双向兜底，抛
  ``placeholder_cycle``。
* **纯函数**。不联网、不读环境变量；输入相同则输出相同（单测/回放友好）。

字段回落规则（为什么 ``{{step1.token}}`` 也能命中）：``http_request`` 的
observation 把 body 存成 ``data.body_preview``（字符串），并非结构化字段。
因此 :func:`_step_lookup` 的查找顺序是

    ① obs["data"][key]                    结构化字段（status/url/session_id…）
    ② json(data["body_preview"])[key]     响应体 JSON 字段（token/session/flag…）
    ③ obs[key]                            observation 顶层的透传句柄

``source`` 记录命中的那一层（``step1.data.token`` / ``step1.body.token``），
写进事件后可以追责"这个值到底从哪一层来的"。
"""
from __future__ import annotations

import json
import re
from typing import Any, Iterable

# B3（N-39）：错误信息里要说清"这一步为什么取不到" —— 落在 task_context 的摘要只保留
# 最近 MAX_ENTRIES 步，窗口外的引用就是这一种情况（单一事实来源在 step_history）。
from reference.legacy_runtime.step_history import MAX_ENTRIES as STEP_WINDOW_STEPS

CODE_UNDEFINED = "placeholder_undefined"
CODE_CYCLE = "placeholder_cycle"
CODE_BAD_SYNTAX = "placeholder_bad_syntax"

DEFAULT_MAX_DEPTH = 5
AVAILABLE_LIMIT = 60
VALUE_PREVIEW = 120

PLACEHOLDER_RE = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
_STEP_RE = re.compile(r"^step(\d+)$", re.I)

# 这些键在 observation.data 里是"整段响应体"，取字段时要看解析后的 JSON。
_BODY_KEYS = ("body", "json", "data")


class PlaceholderError(Exception):
    """占位符解析失败（可读错误 + 机器可判的 code + 可用键）。"""

    def __init__(
        self,
        message: str,
        *,
        code: str = CODE_UNDEFINED,
        expression: str = "",
        available: Iterable[str] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.expression = expression
        self.available = list(available or [])

    def payload(self) -> dict[str, Any]:
        """``executor`` 直接展开进 observation 的字段。"""
        return {
            "ok": False,
            "error": self.code,
            "summary": str(self),
            "detail": str(self),
            "hint": (
                "占位符引用不到值：用 available 里的键重写下一条 args，"
                "不要手工抄 token/session，也不要留空串"
            ),
            "available": self.available,
            "placeholder": self.expression,
        }


# --------------------------------------------------------------------------- #
# cookie / body 取值辅助
# --------------------------------------------------------------------------- #
def _parse_cookie_header(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for chunk in str(text or "").split(";"):
        if "=" not in chunk:
            continue
        name, _, value = chunk.partition("=")
        name = name.strip()
        if name:
            out[name] = value.strip()
    return out


def session_cookies(session: Any) -> dict[str, str]:
    """从 ``DecisionContext.session`` 的几种历史形态里取 cookie。

    已知形态（见 ``compile_args.build_available``）：

    * ``{"cookies": {"sid": "..."}}``
    * ``{"cookie": "sid=...; x=y"}``
    * ``{"sessions": [{"cookies": {"sid": "..."}}, ...]}``  ← 当前生产形态
    """
    if not isinstance(session, dict):
        return {}
    cookies = session.get("cookies")
    if isinstance(cookies, dict) and cookies:
        return {str(k): str(v) for k, v in cookies.items()}
    header = session.get("cookie") or session.get("cookie_header")
    if isinstance(header, str) and header.strip():
        return _parse_cookie_header(header)
    for item in session.get("sessions") or []:
        if not isinstance(item, dict):
            continue
        inner = item.get("cookies")
        if isinstance(inner, dict) and inner:
            return {str(k): str(v) for k, v in inner.items()}
        header = item.get("cookie")
        if isinstance(header, str) and header.strip():
            return _parse_cookie_header(header)
    return {}


def _body_of(observation: Any) -> Any:
    """observation 里的响应体：优先结构化 dict，其次解析 ``body_preview``。"""
    if not isinstance(observation, dict):
        return None
    data = observation.get("data") if isinstance(observation.get("data"), dict) else {}
    for key in _BODY_KEYS:
        value = data.get(key)
        if isinstance(value, (dict, list)):
            return value
    for key in ("body_preview", "body", "text", "summary"):
        raw = data.get(key) if key in data else observation.get(key)
        if isinstance(raw, str) and raw.strip():
            try:
                return json.loads(raw)
            except (ValueError, TypeError):
                return None
    return None


def _dig(node: Any, parts: list[str]) -> tuple[bool, Any]:
    """按 dotted path 取值；返回 ``(found, value)``。"""
    current = node
    for part in parts:
        if isinstance(current, dict):
            if part not in current:
                return False, None
            current = current[part]
        elif isinstance(current, (list, tuple)):
            if not part.isdigit():
                return False, None
            index = int(part)
            if index >= len(current):
                return False, None
            current = current[index]
        else:
            return False, None
    return True, current


def _step_lookup(observation: Any, parts: list[str]) -> tuple[bool, Any, str]:
    """在"某一步"里找字段，返回 ``(found, value, source_path)``。

    ``source_path`` 是**命中层**的路径（``url`` / ``body.token``），由调用方
    拼成 ``step1.body.token`` 这样的可追责来源。查找顺序见模块 docstring：
    结构化 data → 解析后的 body（``body.`` 前缀显式指名）→ observation 顶层。
    """
    if not parts:
        return True, observation, ""
    if not isinstance(observation, dict):
        return False, None, ""
    data = observation.get("data") if isinstance(observation.get("data"), dict) else {}
    if parts[0] in data:
        found, value = _dig(data, parts)
        if found:
            return True, value, ".".join(parts)
    body = _body_of(observation)
    if body is not None:
        if parts[0].lower() in _BODY_KEYS and len(parts) > 1:
            found, value = _dig(body, parts[1:])
            if found:
                return True, value, "body." + ".".join(parts[1:])
        found, value = _dig(body, parts)
        if found:
            return True, value, "body." + ".".join(parts)
    found, value = _dig(observation, parts)
    if found:
        return True, value, ".".join(parts)
    return False, None, ""


# --------------------------------------------------------------------------- #
# 可用键（未定义引用时的自纠正清单）
# --------------------------------------------------------------------------- #
def _json_keys(node: Any, depth: int = 1) -> list[str]:
    keys: list[str] = []
    if not isinstance(node, dict) or depth < 0:
        return keys
    for key, value in node.items():
        text = str(key)
        keys.append(text)
        if isinstance(value, dict) and depth > 0:
            keys.extend(f"{text}.{inner}" for inner in _json_keys(value, depth - 1))
    return keys


def available_keys(
    history: Iterable[dict[str, Any]] | None = None,
    session: Any = None,
    *,
    limit: int = AVAILABLE_LIMIT,
) -> list[str]:
    """当前真正可用的占位符键（去重保序，有上限）。"""
    out: list[str] = []

    def add(key: str) -> None:
        if key and key not in out and len(out) < limit:
            out.append(key)

    steps = [item for item in (history or []) if isinstance(item, dict)]
    for index, observation in enumerate(steps, 1):
        data = observation.get("data") if isinstance(observation.get("data"), dict) else {}
        for key in data:
            add(f"step{index}.{key}")
        body = _body_of(observation)
        if body is not None:
            for key in _json_keys(body):
                add(f"step{index}.body.{key}")
    if steps:
        last = steps[-1]
        for key in ("url", "status", "title"):
            add(f"last.{key}")
        body = _body_of(last)
        if body is not None:
            for key in _json_keys(body):
                add(f"last.body.{key}")
    if session_cookies(session):
        add("session.cookie")
        for name in session_cookies(session):
            add(f"session.cookie.{name}")
    return out


# --------------------------------------------------------------------------- #
# 单表达式解析
# --------------------------------------------------------------------------- #
def _resolve_expression(
    expression: str,
    *,
    history: list[dict[str, Any]],
    session: Any,
    stack: tuple[str, ...],
    max_depth: int,
) -> tuple[Any, str]:
    """解析一个表达式（不含花括号），返回 ``(value, canonical_source)``。"""
    expr = str(expression or "").strip()
    if not expr:
        raise PlaceholderError(
            "空占位符 {{}}",
            code=CODE_BAD_SYNTAX,
            expression=expression,
            available=available_keys(history, session),
        )
    if expr in stack:
        chain = " -> ".join((*stack, expr))
        raise PlaceholderError(
            f"占位符循环引用：{chain}",
            code=CODE_CYCLE,
            expression=expr,
            available=available_keys(history, session),
        )
    if len(stack) >= max_depth:
        chain = " -> ".join((*stack, expr))
        raise PlaceholderError(
            f"占位符嵌套超过 {max_depth} 层：{chain}",
            code=CODE_CYCLE,
            expression=expr,
            available=available_keys(history, session),
        )

    parts = [part for part in expr.split(".") if part]
    head = parts[0]
    tail = parts[1:]

    if head.lower() in ("last", "prev"):
        if not history:
            raise PlaceholderError(
                f"{{{{{expr}}}}} 没有上一步可引用（history 为空）",
                expression=expr,
                available=available_keys(history, session),
            )
        found, value, hit = _step_lookup(history[-1], tail)
        if not found:
            raise PlaceholderError(
                f"{{{{{expr}}}}} 未定义：上一步 observation 里没有 {' '.join(tail) or '(整个 observation)'}",
                expression=expr,
                available=available_keys(history, session),
            )
        return value, f"last.{hit}" if hit else "last"

    match = _STEP_RE.match(head)
    if match:
        index = int(match.group(1))
        if index < 1 or index > len(history):
            raise PlaceholderError(
                f"{{{{{expr}}}}} 未定义：当前只有 {len(history)} 步历史（step{index} 不存在）",
                expression=expr,
                available=available_keys(history, session),
            )
        found, value, hit = _step_lookup(history[index - 1], tail)
        if not found:
            # B3（N-39）：空步位说明"这一步没有可用记录"，最常见的原因是它已经滑出
            # 最近 N 步的落盘窗口（service 只回读最近 20 步的摘要，见
            # runtime/step_history.py）。把原因说出来，模型才会换引用而不是改字段名。
            slot = history[index - 1]
            outside = "" if isinstance(slot, dict) and slot else \
                f"（该步没有留下可用记录：可能在最近 {STEP_WINDOW_STEPS} 步窗口之外）"
            raise PlaceholderError(
                f"{{{{{expr}}}}} 未定义：第 {index} 步里没有 "
                f"{' '.join(tail) or '(整个 observation)'}{outside}",
                expression=expr,
                available=available_keys(history, session),
            )
        return value, f"step{index}.{hit}" if hit else f"step{index}"

    if head.lower() == "session":
        if len(parts) < 2 or parts[1].lower() not in ("cookie", "cookies"):
            raise PlaceholderError(
                f"{{{{{expr}}}}} 不支持：session 只暴露 cookie / cookie.<name>",
                code=CODE_BAD_SYNTAX,
                expression=expr,
                available=available_keys(history, session),
            )
        cookies = session_cookies(session)
        if not cookies:
            raise PlaceholderError(
                f"{{{{{expr}}}}} 未定义：当前会话没有 cookie（先做一次会话建立/登录）",
                expression=expr,
                available=available_keys(history, session),
            )
        if len(parts) == 2:
            return "; ".join(f"{k}={v}" for k, v in cookies.items()), "session.cookie"
        name = ".".join(parts[2:])
        if name not in cookies:
            raise PlaceholderError(
                f"{{{{{expr}}}}} 未定义：会话里没有 cookie {name!r}",
                expression=expr,
                available=available_keys(history, session),
            )
        return cookies[name], f"session.cookie.{name}"

    raise PlaceholderError(
        f"{{{{{expr}}}}} 未定义：不认识的根 {head!r}（支持 stepN / last / session.cookie）",
        expression=expr,
        available=available_keys(history, session),
    )


def _stringify(value: Any) -> str:
    """占位符是"拼进字符串"的，所以值必须能落成文本。"""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    return json.dumps(value, ensure_ascii=False, default=str)


def _replace_text(
    text: str,
    *,
    history: list[dict[str, Any]],
    session: Any,
    stack: tuple[str, ...],
    max_depth: int,
    records: list[dict[str, Any]],
    arg_path: str,
) -> str:
    """替换一段字符串里的所有占位符（自身含占位符时递归，带环检测）。"""

    def repl(match: re.Match[str]) -> str:
        expr = match.group(1).strip()
        # 传"父层栈"：`_resolve_expression` 自己判断本表达式是否已在解析中。
        value, source = _resolve_expression(
            expr, history=history, session=session,
            stack=stack, max_depth=max_depth,
        )
        rendered = _stringify(value)
        if PLACEHOLDER_RE.search(rendered):
            # 取出来的值自身还含占位符：把本表达式压栈后再解析，环会被拦下。
            rendered = _replace_text(
                rendered, history=history, session=session,
                stack=stack + (expr,), max_depth=max_depth,
                records=[], arg_path=arg_path,
            )
        records.append({
            "arg": arg_path,
            "expr": match.group(0),
            "placeholder": expr,
            "source": source,
            "value": rendered[:VALUE_PREVIEW],
        })
        return rendered

    return PLACEHOLDER_RE.sub(repl, text)


def _walk(
    node: Any,
    *,
    history: list[dict[str, Any]],
    session: Any,
    stack: tuple[str, ...],
    max_depth: int,
    records: list[dict[str, Any]],
    path: str,
) -> Any:
    if isinstance(node, str):
        if not PLACEHOLDER_RE.search(node):
            return node
        # JSON body：**先解析再替换**。直接对字符串做文本替换时，值里带一个
        # `"` 就会把报文弄成非法 JSON；按结构替换后 json.dumps 负责转义。
        # 类型仍然保持 string（`http_request.body` 的 schema 就是 string）。
        stripped = node.strip()
        if stripped.startswith(("{", "[")):
            try:
                parsed = json.loads(stripped)
            except (ValueError, TypeError):
                parsed = None
            if isinstance(parsed, (dict, list)):
                return json.dumps(
                    _walk(
                        parsed, history=history, session=session, stack=stack,
                        max_depth=max_depth, records=records, path=path,
                    ),
                    ensure_ascii=False,
                )
        return _replace_text(
            node, history=history, session=session, stack=stack,
            max_depth=max_depth, records=records, arg_path=path,
        )
    if isinstance(node, dict):
        return {
            key: _walk(
                value, history=history, session=session, stack=stack,
                max_depth=max_depth, records=records,
                path=f"{path}.{key}" if path else str(key),
            )
            for key, value in node.items()
        }
    if isinstance(node, (list, tuple)):
        return [
            _walk(
                value, history=history, session=session, stack=stack,
                max_depth=max_depth, records=records,
                path=f"{path}[{index}]",
            )
            for index, value in enumerate(node)
        ]
    return node


# --------------------------------------------------------------------------- #
# 对外入口
# --------------------------------------------------------------------------- #
def has_placeholder(value: Any) -> bool:
    """``args`` 里是否真的出现了占位符（避免无谓的深拷贝/记录）。"""
    if isinstance(value, str):
        return bool(PLACEHOLDER_RE.search(value))
    if isinstance(value, dict):
        return any(has_placeholder(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return any(has_placeholder(v) for v in value)
    return False


def resolve_args(
    args: dict[str, Any] | None,
    *,
    history: Iterable[dict[str, Any]] | None = None,
    session: Any = None,
    max_depth: int = DEFAULT_MAX_DEPTH,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """解析 ``args`` 里的占位符。

    :return: ``(new_args, records)``；``records`` 每条形如
        ``{"arg": "url", "expr": "{{step1.token}}", "placeholder": "step1.token",
           "source": "step1.body.token", "value": "…"}``
    :raises PlaceholderError: 未定义 / 循环 / 语法错误（**不静默降级为空串**）
    """
    steps = [item for item in (history or []) if isinstance(item, dict)]
    payload = dict(args or {})
    if not has_placeholder(payload):
        return payload, []
    records: list[dict[str, Any]] = []
    resolved = _walk(
        payload, history=steps, session=session, stack=(),
        max_depth=max(1, int(max_depth)), records=records, path="",
    )
    # 变量名 `resolved` 与 service 侧语义一致：这里是"替换后的 args"。
    return (resolved if isinstance(resolved, dict) else payload), records


def resolve_text(
    text: str,
    *,
    history: Iterable[dict[str, Any]] | None = None,
    session: Any = None,
    max_depth: int = DEFAULT_MAX_DEPTH,
) -> tuple[str, list[dict[str, Any]]]:
    """只解析一段文本（URL / header 单值场景）。"""
    steps = [item for item in (history or []) if isinstance(item, dict)]
    records: list[dict[str, Any]] = []
    rendered = _replace_text(
        str(text or ""), history=steps, session=session, stack=(),
        max_depth=max(1, int(max_depth)), records=records, arg_path="",
    )
    return rendered, records


def resolve_or_error(
    args: dict[str, Any] | None,
    *,
    history: Iterable[dict[str, Any]] | None = None,
    session: Any = None,
    max_depth: int = DEFAULT_MAX_DEPTH,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]], PlaceholderError | None]:
    """``executor`` 用的无异常包装：失败返回 ``(None, [], error)``。"""
    try:
        resolved, records = resolve_args(
            args, history=history, session=session, max_depth=max_depth
        )
        return resolved, records, None
    except PlaceholderError as exc:
        return None, [], exc
