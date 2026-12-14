"""自定义工具：注册表 + 三类执行器（ARTEX A7 ``customtool.go`` 的 Python 对等实现）。

为什么需要这一层
================
内置工具靠 ``app.kernel.registry`` 静态注册，改一个参数就要发版；运营/交付现场真正
需要的是「不重启服务就多一个工具」。所以自定义工具走**数据**（定义表）而不是走代码：
一条定义 = 名字 + JSON Schema + kind + exec 配置，运行时才装配成可执行体。

三类执行器，语义各自不同，别混
==============================
``command``
    只接受 **argv 数组**，永远 ``shell=False``。这里刻意不接受字符串命令：一旦允许
    ``"nmap -p {ports} {target}"`` 这种形态，"禁止 shell 拼接"就只能靠引用做对，而
    引用做错是 RCE 级别的 bug。数组形态下 ``;`` ``&&`` ``$(...)`` 只是某个元素的普通
    字符，根本进不了解释器。参数渲染**逐元素整段替换**，不做任何词法切分。
    超时 → ``timeout``；非零退出码 → ``exit_code``（output 仍返回，调用方要能看见错误
    输出）；输出超上限 → 截断并置 ``truncated``。

``script``
    写临时文件 → 用**白名单解释器**执行。白名单是硬门槛（``INTERPRETERS``）：配置里写
    ``perl``/``/bin/sh -c``/任意绝对路径都直接 ``interpreter_not_allowed``，因为"用户
    可编辑的解释器字段 + 服务端执行"等于任意二进制执行。参数 JSON 走 stdin，标量参数
    另外镜像成 ``TOOL_<NAME>`` 环境变量（与 ARTEX 的 ``execPython`` 一致），这样脚本既
    能结构化读参数，也能被 shell 式脚本直接引用。

``http``
    原生请求：method/url/headers/body 都做占位符渲染（``identity`` 渲染，不做 shell 引
    用——URL 里的引号就该是引号）。响应体按字节截断（默认 1 MiB），避免一个流式接口把
    内存吃穿。HTTP 状态码**不算执行失败**：4xx/5xx 说明工具成功跑完并拿到了响应，失败
    与否由调用方看 ``status`` 判定；只有超时/连接错误才是 ``ok=False``。

返回结构统一
============
::

    {"ok": bool, "tool": str, "kind": str, "output": str, "error": str,
     "error_code": str, "elapsed_ms": float, "truncated": bool}

``error_code`` 是给程序判断的，``error`` 是给人看的。**任何**异常都在这里收敛成上面的
结构，``run_custom_tool`` 不向调用方抛（agent 侧拿异常会把整轮推理打断，而"工具坏了"
本该是模型能看到的一条观察）。

双存储
======
``MemoryCustomToolStore`` 供单测/单进程；``SQLiteCustomToolStore`` 跨进程共享。
两边返回值都是**深拷贝快照**（内存版 json round-trip，SQLite 本来就是行拷贝），否则调用
方改一下返回值就悄悄改到注册表，行为立刻分叉。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from abc import ABC, abstractmethod
from typing import Any, Iterable, Mapping

import httpx

from app.common.fs import safe_rmtree


# ---------------------------------------------------------------------- 常量

#: 三类执行器。``shell`` 在 ARTEX 里只是 bash 环境说明、没有可执行体，这里不提供。
TOOL_KINDS: tuple[str, ...] = ("command", "script", "http")

RISK_LEVELS: tuple[str, ...] = ("low", "medium", "high")

#: 工具名规范：小写字母开头 + 小写字母/数字/下划线，2-48 字符（与 ARTEX reToolKey 对齐）。
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,47}$")

#: 默认超时（毫秒）与硬上限。上限存在是因为「工具挂在服务进程里」：
#: 不封顶，一个 timeout_ms=86400000 的定义就能把 worker 线程池钉死一整天。
DEFAULT_TIMEOUT_MS: dict[str, int] = {"command": 120_000, "script": 120_000, "http": 30_000}
MAX_TIMEOUT_MS = 600_000
MIN_TIMEOUT_MS = 1

#: 默认输出上限（字节）与硬上限。command/script 是 stdout+stderr 合计。
DEFAULT_OUTPUT_LIMIT = 64 * 1024
MAX_OUTPUT_LIMIT = 1024 * 1024

#: http 响应体默认/最大保留字节。上限比默认大，但仍封顶：一个流式接口不该吃满内存。
DEFAULT_RESPONSE_LIMIT = 1024 * 1024
MAX_RESPONSE_LIMIT = 8 * 1024 * 1024

HTTP_METHODS: tuple[str, ...] = ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS")

#: 解释器白名单：键是**配置里能写的名字**，值只用于在宿主上找可执行文件。
#: 绝对路径、``sh -c``、``perl`` 一律不在表内 → 直接拒绝，不给「配错就 RCE」的机会。
INTERPRETERS: dict[str, str] = {
    "python": "python",
    "python3": "python3",
    "node": "node",
    "bash": "bash",
}

#: 解释器 → 临时文件后缀（Windows 上不重要的东西，但脚本内 ``__file__`` 之类会看）。
_INTERP_SUFFIX: dict[str, str] = {
    "python": ".py",
    "python3": ".py",
    "node": ".js",
    "bash": ".sh",
}

_ENV_KEY_RE = re.compile(r"[^A-Za-z0-9_]")


# ------------------------------------------------------------------ 参数 Schema 校验
#
# 刻意**不引第三方**（jsonschema 不在依赖里，也不该为一条工具定义拉一个新包）。
# 这里实现的是 JSON Schema 的判定子集：type / enum / required / properties /
# additionalProperties / items / minimum / maximum / minLength / maxLength /
# minItems / maxItems / pattern。够覆盖工具参数（全是扁平对象），未知关键字一律忽略
# （宽松失败比误拒一个合法调用安全）。

def _type_ok(expected: Any, value: Any) -> bool:
    """单个 JSON Schema 类型判定（bool 是 int 的子类，先排掉）。"""
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "null":
        return value is None
    return True  # 未识别的类型名：不拦，避免自定义关键字把合法调用挡在门外


def _validate_node(schema: Mapping[str, Any], value: Any, path: str) -> str:
    """递归校验一个节点，返回空串表示通过、否则是给人看的错误原因。"""
    expected = schema.get("type")
    if expected:
        options = expected if isinstance(expected, list) else [expected]
        if not any(_type_ok(option, value) for option in options):
            return f"{path} 类型应为 {expected}，实际是 {type(value).__name__}"

    enum = schema.get("enum")
    if isinstance(enum, list) and enum and value not in enum:
        return f"{path} 必须取 {enum} 之一"

    if isinstance(value, str):
        min_len = schema.get("minLength")
        max_len = schema.get("maxLength")
        if isinstance(min_len, int) and len(value) < min_len:
            return f"{path} 长度不能小于 {min_len}"
        if isinstance(max_len, int) and len(value) > max_len:
            return f"{path} 长度不能大于 {max_len}"
        pattern = schema.get("pattern")
        if isinstance(pattern, str) and pattern:
            try:
                if re.search(pattern, value) is None:
                    return f"{path} 不匹配 pattern {pattern!r}"
            except re.error:
                pass  # 定义里的正则写坏了，不该让调用失败

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        minimum = schema.get("minimum")
        maximum = schema.get("maximum")
        if isinstance(minimum, (int, float)) and value < minimum:
            return f"{path} 不能小于 {minimum}"
        if isinstance(maximum, (int, float)) and value > maximum:
            return f"{path} 不能大于 {maximum}"

    if isinstance(value, list):
        items = schema.get("items")
        min_items = schema.get("minItems")
        max_items = schema.get("maxItems")
        if isinstance(min_items, int) and len(value) < min_items:
            return f"{path} 元素不能少于 {min_items}"
        if isinstance(max_items, int) and len(value) > max_items:
            return f"{path} 元素不能多于 {max_items}"
        if isinstance(items, Mapping):
            for index, item in enumerate(value):
                problem = _validate_node(items, item, f"{path}[{index}]")
                if problem:
                    return problem

    if isinstance(value, dict):
        properties = schema.get("properties")
        props: Mapping[str, Any] = properties if isinstance(properties, Mapping) else {}
        required = schema.get("required")
        for key in required if isinstance(required, list) else []:
            if key not in value:
                return f"{path}.{key} 缺失（required）"
        additional = schema.get("additionalProperties", True)
        for key, item in value.items():
            child = props.get(key)
            if isinstance(child, Mapping):
                problem = _validate_node(child, item, f"{path}.{key}")
                if problem:
                    return problem
            elif additional is False:
                return f"{path}.{key} 不在 schema 允许的字段里"
            elif isinstance(additional, Mapping):
                problem = _validate_node(additional, item, f"{path}.{key}")
                if problem:
                    return problem
    return ""


def validate_args(schema: Any, args: Any) -> str:
    """校验调用参数：空串 = 通过。schema 为空视为「不校验」（薄壳工具）。"""
    if not isinstance(schema, Mapping) or not schema:
        return ""
    return _validate_node(schema, args, "args")


# ---------------------------------------------------------------- 渲染与子进程辅助

def _param_str(value: Any) -> str:
    """参数值 → 模板字符串。标量按自然形态，数组/对象给紧凑 JSON（同 ARTEX valToStr）。"""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return ""
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        # 整数值的浮点不带小数点：{port} 渲染成 80 而不是 80.0
        return str(int(value)) if value == int(value) else repr(value)
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def render_template(template: str, params: Mapping[str, Any]) -> str:
    """把 ``{name}`` 换成参数值。**不做**任何转义——转义策略由各执行器自己决定。"""
    out = str(template)
    for key, value in (params or {}).items():
        token = "{" + str(key) + "}"
        if token in out:
            out = out.replace(token, _param_str(value))
    return out


def _truncate(text: str, limit: int) -> tuple[str, bool]:
    """按**字节**上限截断，且不切坏 UTF-8 字符（先编码再按边界回退）。"""
    limit = max(1, int(limit))
    raw = text.encode("utf-8", errors="replace")
    if len(raw) <= limit:
        return text, False
    cut = raw[:limit]
    # 回退到完整的 UTF-8 序列边界，避免尾部半个汉字
    while cut and (cut[-1] & 0xC0) == 0x80:
        cut = cut[:-1]
    if cut and (cut[-1] & 0x80) and not (cut[-1] & 0x40):
        cut = cut[:-1]
    return cut.decode("utf-8", errors="replace"), True


def _child_env(params: Mapping[str, Any], name: str) -> dict[str, str]:
    """子进程环境：继承宿主 + 强制 UTF-8 + ``TOOL_<NAME>`` 镜像 + 工具名。

    ``PYTHONIOENCODING/PYTHONUTF8`` 是必要的：Windows 上管道默认用 GBK，脚本里
    ``print("中文")`` 会变乱码甚至 UnicodeEncodeError，而工具作者不该为此写兼容代码。
    """
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env["PYTHONUTF8"] = "1"
    env["AIAS_TOOL_NAME"] = str(name)
    for key, value in (params or {}).items():
        if isinstance(value, (str, int, float, bool)) or value is None:
            env_key = "TOOL_" + _ENV_KEY_RE.sub("_", str(key).upper())
            env[env_key] = _param_str(value)
    return env


def _timeout_seconds(timeout_ms: Any, kind: str) -> float:
    """毫秒 → 秒，按类型默认值与硬上限收敛（越界不报错，直接夹紧）。"""
    try:
        value = int(timeout_ms)
    except (TypeError, ValueError):
        value = DEFAULT_TIMEOUT_MS.get(kind, 60_000)
    if value <= 0:
        value = DEFAULT_TIMEOUT_MS.get(kind, 60_000)
    return max(MIN_TIMEOUT_MS, min(MAX_TIMEOUT_MS, value)) / 1000.0


def _decode(raw: bytes | None) -> str:
    return (raw or b"").decode("utf-8", errors="replace")


def _result(ok: bool, output: str = "", *, error: str = "", error_code: str = "",
            exit_code: int | None = None, truncated: bool = False,
            extra: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """执行器的统一内部结果（``run_custom_tool`` 再补 tool/kind/elapsed_ms）。"""
    body = {
        "ok": bool(ok),
        "output": output,
        "error": error,
        "error_code": error_code,
        "exit_code": exit_code,
        "truncated": bool(truncated),
    }
    if extra:
        body.update(dict(extra))
    return body


# ------------------------------------------------------------------ command 执行器

def run_command_executor(spec: Mapping[str, Any], params: Mapping[str, Any], *,
                         timeout_ms: int | None = None,
                         output_limit: int = DEFAULT_OUTPUT_LIMIT,
                         name: str = "command",
                         cwd: str | None = None) -> dict[str, Any]:
    """argv 数组执行：``shell=False``、整段占位符替换、超时/输出上限/退出码都有语义。

    关键点：**没有一条代码路径会经过 shell**。所以参数里写 ``; rm -rf /`` 时，它只是
    子进程 argv 里的一个字符串——这正是"argv 注入拒绝"的实现方式：不是去过滤危险字符
    （永远漏），而是根本不把参数交给解释器。
    """
    argv = spec.get("command")
    if isinstance(argv, str):
        return _result(False, error_code="invalid_exec",
                       error="command 必须是 argv 数组（不接受 shell 字符串，禁止拼接入 shell）")
    if not isinstance(argv, (list, tuple)) or not argv:
        return _result(False, error_code="invalid_exec", error="command 为空")
    if any(not isinstance(part, str) or not part for part in argv):
        return _result(False, error_code="invalid_exec",
                       error="command 的每个元素都必须是非空字符串")

    rendered = [render_template(part, params) for part in argv]
    limit = max(1, min(int(output_limit or DEFAULT_OUTPUT_LIMIT), MAX_OUTPUT_LIMIT))
    seconds = _timeout_seconds(timeout_ms if timeout_ms is not None else spec.get("timeout_ms"),
                               "command")
    started = time.perf_counter()
    try:
        proc = subprocess.run(  # noqa: S603 - argv 数组 + shell=False，见 docstring
            rendered,
            shell=False,
            capture_output=True,
            timeout=seconds,
            cwd=cwd or None,
            env=_child_env(params, name),
            stdin=subprocess.DEVNULL,
        )
    except FileNotFoundError as exc:
        return _result(False, error_code="executable_not_found",
                       error=f"可执行文件不存在: {rendered[0]}（{exc}）")
    except subprocess.TimeoutExpired as exc:
        # 超时也要把已产出的输出交回去：调试"为什么慢"时它比错误码更有用
        partial = _decode(exc.stdout) + _decode(exc.stderr)
        text, cut = _truncate(partial, limit)
        return _result(False, text, error_code="timeout",
                       error=f"命令超时（{seconds:g}s）被终止", truncated=cut,
                       extra={"duration_ms": round((time.perf_counter() - started) * 1000, 3)})
    except OSError as exc:
        return _result(False, error_code="spawn_failed", error=f"启动失败: {exc}")

    merged = _decode(proc.stdout) + _decode(proc.stderr)
    text, cut = _truncate(merged, limit)
    elapsed_ms = round((time.perf_counter() - started) * 1000, 3)
    if proc.returncode != 0:
        return _result(False, text, error_code="exit_code",
                       error=f"退出码 {proc.returncode}", exit_code=proc.returncode,
                       truncated=cut, extra={"duration_ms": elapsed_ms})
    return _result(True, text, exit_code=0, truncated=cut,
                   extra={"duration_ms": elapsed_ms})


# ------------------------------------------------------------------- script 执行器

def resolve_interpreter(name: str) -> str:
    """把白名单名字解析成可执行文件路径；解析不到返回空串（不抛）。"""
    key = str(name or "").strip().lower()
    if key not in INTERPRETERS:
        return ""
    if key in ("python", "python3"):
        # 用当前解释器：容器/venv 里 ``python`` 可能指向另一个版本，工具却依赖当前依赖树
        override = (os.getenv("AIAS_CUSTOM_TOOL_PYTHON") or "").strip()
        if override:
            return override
        found = shutil.which(key)
        return found or sys.executable
    return shutil.which(INTERPRETERS[key]) or ""


def run_script_executor(spec: Mapping[str, Any], params: Mapping[str, Any], *,
                        name: str = "script", timeout_ms: int | None = None,
                        output_limit: int = DEFAULT_OUTPUT_LIMIT) -> dict[str, Any]:
    """临时文件 + 白名单解释器执行；参数 JSON 走 stdin，标量镜像到 ``TOOL_*``。

    临时文件放在独立目录里、结束后整目录删除：脚本里 ``open(__file__)`` 这类相对路径
    的副作用不会污染工作区，两个并发调用也不会互相覆盖同名文件。
    """
    code = spec.get("code")
    if not isinstance(code, str) or not code.strip():
        return _result(False, error_code="invalid_exec", error="script code 为空")
    interpreter_name = str(spec.get("interpreter") or "python").strip().lower()
    if interpreter_name not in INTERPRETERS:
        return _result(False, error_code="interpreter_not_allowed",
                       error=f"解释器 {interpreter_name!r} 不在白名单 {sorted(INTERPRETERS)}")
    executable = resolve_interpreter(interpreter_name)
    if not executable:
        return _result(False, error_code="interpreter_not_found",
                       error=f"白名单解释器 {interpreter_name!r} 在本机不可用")

    limit = max(1, min(int(output_limit or DEFAULT_OUTPUT_LIMIT), MAX_OUTPUT_LIMIT))
    seconds = _timeout_seconds(timeout_ms if timeout_ms is not None else spec.get("timeout_ms"),
                               "script")
    workdir = tempfile.mkdtemp(prefix="aias-tool-")
    script_path = os.path.join(
        workdir, f"{NAME_RE.sub('_', str(name)) or 'script'}-{uuid.uuid4().hex[:8]}"
                 f"{_INTERP_SUFFIX.get(interpreter_name, '.txt')}")
    started = time.perf_counter()
    try:
        with open(script_path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(code)
        payload = json.dumps(params or {}, ensure_ascii=False).encode("utf-8")
        proc = subprocess.run(  # noqa: S603 - 白名单解释器 + 自写临时文件
            [executable, script_path],
            shell=False,
            input=payload,
            capture_output=True,
            timeout=seconds,
            cwd=workdir,
            env=_child_env(params, name),
        )
    except subprocess.TimeoutExpired as exc:
        partial = _decode(exc.stdout) + _decode(exc.stderr)
        text, cut = _truncate(partial, limit)
        return _result(False, text, error_code="timeout",
                       error=f"脚本超时（{seconds:g}s）被终止", truncated=cut,
                       extra={"duration_ms": round((time.perf_counter() - started) * 1000, 3)})
    except OSError as exc:
        return _result(False, error_code="spawn_failed", error=f"启动解释器失败: {exc}")
    finally:
        # mkdtemp 前缀 aias-tool-：前缀 + 临时目录之下 + 真实目录，三者同时成立才删。
        safe_rmtree(workdir, require_prefix=True, prefixes=("aias-tool-",),
                    must_be_under=(tempfile.gettempdir(),))

    merged = _decode(proc.stdout) + _decode(proc.stderr)
    text, cut = _truncate(merged, limit)
    elapsed_ms = round((time.perf_counter() - started) * 1000, 3)
    if proc.returncode != 0:
        return _result(False, text, error_code="exit_code",
                       error=f"脚本退出码 {proc.returncode}", exit_code=proc.returncode,
                       truncated=cut, extra={"duration_ms": elapsed_ms})
    return _result(True, text, exit_code=0, truncated=cut,
                   extra={"duration_ms": elapsed_ms})


# --------------------------------------------------------------------- http 执行器

def run_http_executor(spec: Mapping[str, Any], params: Mapping[str, Any], *,
                      timeout_ms: int | None = None,
                      response_limit: int = DEFAULT_RESPONSE_LIMIT) -> dict[str, Any]:
    """原生 HTTP：method/url/headers/body 都渲染占位符，响应按字节截断。

    4xx/5xx **不算**工具失败（``ok=True``）：请求跑完了、响应拿到了，是否算目标错误由
    调用方读 ``output`` 里的 status 判定。只有超时与连接错误才是 ``ok=False``。
    """
    method = str(spec.get("method") or "GET").strip().upper() or "GET"
    if method not in HTTP_METHODS:
        return _result(False, error_code="invalid_exec", error=f"不支持的方法 {method}")
    url = render_template(str(spec.get("url") or ""), params).strip()
    if not url:
        return _result(False, error_code="invalid_exec", error="http url 为空")
    if not url.lower().startswith(("http://", "https://")):
        return _result(False, error_code="invalid_exec",
                       error="http url 必须是 http(s) 绝对地址")

    raw_headers = spec.get("headers") or {}
    if not isinstance(raw_headers, Mapping):
        return _result(False, error_code="invalid_exec", error="headers 必须是对象")
    headers = {str(key): render_template(str(value), params)
               for key, value in raw_headers.items()}

    body_template = spec.get("body")
    body = render_template(str(body_template), params) if body_template else ""
    limit = max(1, min(int(response_limit or DEFAULT_RESPONSE_LIMIT), MAX_RESPONSE_LIMIT))
    seconds = _timeout_seconds(timeout_ms if timeout_ms is not None else spec.get("timeout_ms"),
                               "http")
    started = time.perf_counter()
    try:
        with httpx.Client(timeout=seconds,
                          follow_redirects=bool(spec.get("follow_redirects"))) as client:
            response = client.request(method, url, headers=headers,
                                      content=body.encode("utf-8") if body else None)
    except httpx.TimeoutException:
        return _result(False, error_code="timeout", error=f"请求超时（{seconds:g}s）",
                       extra={"duration_ms": round((time.perf_counter() - started) * 1000, 3)})
    except httpx.HTTPError as exc:
        return _result(False, error_code="http_error", error=f"请求失败: {exc}",
                       extra={"duration_ms": round((time.perf_counter() - started) * 1000, 3)})

    text, cut = _truncate(response.text, limit)
    # 把状态码/头也放进 output：LLM 看到的是这一段字符串，缺了状态码就没法判断成败
    head = [f"HTTP {response.status_code} {response.reason_phrase}",
            f"URL {response.request.method} {url}"]
    for key, value in response.headers.items():
        head.append(f"{key}: {value}")
    output = "\n".join(head) + "\n\n" + text
    return _result(True, output, truncated=cut,
                   extra={"status": response.status_code,
                          "duration_ms": round((time.perf_counter() - started) * 1000, 3)})


_EXECUTORS = {
    "command": run_command_executor,
    "script": run_script_executor,
    "http": run_http_executor,
}


# ------------------------------------------------------------------ 定义标准化

def _as_mapping(value: Any) -> tuple[Mapping[str, Any] | None, str]:
    """把定义里的 JSON 字段（可能是字符串）统一成 dict。"""
    if value is None:
        return {}, ""
    if isinstance(value, Mapping):
        return value, ""
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return {}, ""
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            return None, f"不是合法 JSON: {exc}"
        return (parsed, "") if isinstance(parsed, Mapping) else (None, "必须是 JSON 对象")
    return None, "必须是 JSON 对象"


def _clamp_int(value: Any, default: int, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return max(low, min(high, number))


def normalize_definition(payload: Any, *, now: float | None = None
                         ) -> tuple[dict[str, Any] | None, str, str]:
    """校验并标准化一条工具定义：返回 ``(定义, 错误码, 错误说明)``。

    这里是**唯一的**定义校验点：路由层（HTTP 入口）与直接调用（测试/脚本）都走它，
    所以「kind 写错」「script 没写 code」「http 没给 schema」这些规则只有一份实现。
    """
    if not isinstance(payload, Mapping):
        return None, "invalid_definition", "工具定义必须是对象"
    name = str(payload.get("name") or "").strip()
    if not NAME_RE.match(name):
        return None, "invalid_name", "name 需小写字母开头，仅含小写字母/数字/下划线，长度 2-48"

    kind = str(payload.get("kind") or "").strip().lower()
    if kind not in TOOL_KINDS:
        return None, "invalid_kind", f"kind 需为 {' / '.join(TOOL_KINDS)}"

    spec, problem = _as_mapping(payload.get("exec"))
    if problem:
        return None, "invalid_exec", f"exec {problem}"
    assert spec is not None
    spec = dict(spec)
    if not spec:
        return None, "invalid_exec", "exec 不能为空"

    if kind == "command":
        argv = spec.get("command")
        if isinstance(argv, str):
            return None, "invalid_exec", "command 必须是 argv 数组（禁止 shell 字符串）"
        if not isinstance(argv, (list, tuple)) or not argv:
            return None, "invalid_exec", "command 必须是非空字符串数组"
        if any(not isinstance(part, str) or not part for part in argv):
            return None, "invalid_exec", "command 的每个元素都必须是非空字符串"
        spec["command"] = list(argv)
    elif kind == "script":
        code = spec.get("code")
        if not isinstance(code, str) or not code.strip():
            return None, "invalid_exec", "script 缺少 code"
        interpreter = str(spec.get("interpreter") or "python").strip().lower()
        if interpreter not in INTERPRETERS:
            return None, "interpreter_not_allowed", \
                f"解释器 {interpreter!r} 不在白名单 {sorted(INTERPRETERS)}"
        spec["interpreter"] = interpreter
    else:  # http
        method = str(spec.get("method") or "GET").strip().upper() or "GET"
        if method not in HTTP_METHODS:
            return None, "invalid_exec", f"http method 需为 {HTTP_METHODS}"
        url = str(spec.get("url") or "").strip()
        if not url:
            return None, "invalid_exec", "http url 为空"
        if not url.lower().startswith(("http://", "https://")):
            return None, "invalid_exec", "http url 必须是 http(s) 绝对地址"
        headers, header_problem = _as_mapping(spec.get("headers"))
        if header_problem:
            return None, "invalid_exec", f"headers {header_problem}"
        spec["method"] = method
        spec["headers"] = {str(key): str(value) for key, value in (headers or {}).items()}

    schema, schema_problem = _as_mapping(
        payload.get("input_schema") if payload.get("input_schema") is not None
        else payload.get("schema"))
    if schema_problem:
        return None, "invalid_schema", f"input_schema {schema_problem}"
    schema = dict(schema or {})
    # http 工具必须自带参数 schema：URL/header/body 里的 {name} 占位符只有 schema 能命名，
    # 空 schema 的「薄壳 {args}」形态没法表达它们（ARTEX hasSchemaProps 的同一条规则）。
    if kind == "http" and not schema.get("properties"):
        return None, "invalid_schema", "http 工具必须提供参数 JSON Schema（不能留空）"

    risk = str(payload.get("risk") or ("high" if kind != "http" else "medium")).strip().lower()
    if risk not in RISK_LEVELS:
        return None, "invalid_risk", f"risk 需为 {' / '.join(RISK_LEVELS)}"
    side_effects = str(payload.get("side_effects") or ("read" if kind == "http" else "exec"))
    requires_approval = payload.get("requires_approval")
    if requires_approval is None:
        requires_approval = risk == "high"
    stamp = float(time.time() if now is None else now)
    definition = {
        "name": name,
        "description": str(payload.get("description") or "").strip(),
        "kind": kind,
        "exec": spec,
        "input_schema": schema,
        "enabled": bool(payload.get("enabled", True)),
        "risk": risk,
        "side_effects": side_effects,
        "requires_approval": bool(requires_approval),
        "timeout_ms": _clamp_int(payload.get("timeout_ms"),
                                 DEFAULT_TIMEOUT_MS[kind], MIN_TIMEOUT_MS, MAX_TIMEOUT_MS),
        "domains": _domains_for(kind),
        "created_at": stamp,
        "updated_at": stamp,
    }
    return definition, "", ""


def _domains_for(kind: str) -> list[str]:
    """给 ToolRouter 用的 domain 标签：自定义工具必须落在已有 capability 的域里，
    否则 ``CAPABILITY_DOMAINS`` 的域过滤会把它们整批挡在 top-k 之外。"""
    if kind == "http":
        return ["custom", "web"]
    return ["custom", "sandbox"]


# --------------------------------------------------------------------- 存储层

class CustomToolStore(ABC):
    """自定义工具定义的存储契约。两种实现的返回值都必须是快照。"""

    @abstractmethod
    def save(self, definition: Mapping[str, Any]) -> None:
        """按 name upsert 一条定义。"""

    @abstractmethod
    def get(self, name: str) -> dict[str, Any] | None:
        """按名取定义（不存在返回 None）。"""

    @abstractmethod
    def delete(self, name: str) -> bool:
        """删除；返回是否真的删掉了。"""

    @abstractmethod
    def list(self) -> list[dict[str, Any]]:
        """全部定义，按 name 升序（两种实现顺序必须一致）。"""

    def close(self) -> None:  # pragma: no cover - 内存版无需清理
        """释放资源。"""


class MemoryCustomToolStore(CustomToolStore):
    """进程内实现：单测/单进程用。进程一死定义就没了，所以不进生产链路。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._rows: dict[str, dict[str, Any]] = {}

    @staticmethod
    def _snapshot(definition: Mapping[str, Any]) -> dict[str, Any]:
        # json round-trip = 深拷贝：调用方改返回值不会改到注册表（与 SQLite 行拷贝对齐）
        return json.loads(json.dumps(dict(definition), ensure_ascii=False))

    def save(self, definition: Mapping[str, Any]) -> None:
        with self._lock:
            self._rows[str(definition["name"])] = self._snapshot(definition)

    def get(self, name: str) -> dict[str, Any] | None:
        with self._lock:
            stored = self._rows.get(str(name))
            return None if stored is None else self._snapshot(stored)

    def delete(self, name: str) -> bool:
        with self._lock:
            return self._rows.pop(str(name), None) is not None

    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            return [self._snapshot(self._rows[key]) for key in sorted(self._rows)]

    def close(self) -> None:
        with self._lock:
            self._rows.clear()


_SQLITE_DDL = """
CREATE TABLE IF NOT EXISTS custom_tools (
    name         TEXT PRIMARY KEY,
    description  TEXT NOT NULL DEFAULT '',
    kind         TEXT NOT NULL,
    exec_json    TEXT NOT NULL DEFAULT '{}',
    schema_json  TEXT NOT NULL DEFAULT '{}',
    enabled      INTEGER NOT NULL DEFAULT 1,
    risk         TEXT NOT NULL DEFAULT 'medium',
    side_effects TEXT NOT NULL DEFAULT 'exec',
    approval     INTEGER NOT NULL DEFAULT 0,
    timeout_ms   INTEGER NOT NULL DEFAULT 0,
    domains      TEXT NOT NULL DEFAULT '[]',
    created_at   REAL NOT NULL DEFAULT 0,
    updated_at   REAL NOT NULL DEFAULT 0
);
"""

_COLUMNS = ("name", "description", "kind", "exec_json", "schema_json", "enabled", "risk",
            "side_effects", "approval", "timeout_ms", "domains", "created_at", "updated_at")


class SQLiteCustomToolStore(CustomToolStore):
    """SQLite 实现：跨进程共享同一份定义表。

    用 ``isolation_level=None`` + 显式 ``BEGIN IMMEDIATE``：注册/注销都是
    「先读后写」的判定（重名冲突、存在性检查），DEFERRED 事务下两个进程能同时读到
    "不存在"再各自插入，其中一个会因主键冲突炸掉；IMMEDIATE 一开始就拿写锁。
    """

    def __init__(self, path: str = ":memory:", *, timeout: float = 10.0) -> None:
        self.path = path
        self._lock = threading.RLock()
        if path != ":memory:":
            directory = os.path.dirname(os.path.abspath(path))
            if directory:
                os.makedirs(directory, exist_ok=True)
        self._conn = sqlite3.connect(path, timeout=timeout, check_same_thread=False,
                                     isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.executescript(_SQLITE_DDL)

    def _write(self, sql: str, params: Iterable[Any]) -> sqlite3.Cursor:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("BEGIN IMMEDIATE")
            try:
                cur.execute(sql, tuple(params))
                cur.execute("COMMIT")
            except BaseException:
                cur.execute("ROLLBACK")
                raise
            return cur

    @staticmethod
    def _row_to_definition(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "name": row["name"],
            "description": row["description"],
            "kind": row["kind"],
            "exec": json.loads(row["exec_json"] or "{}"),
            "input_schema": json.loads(row["schema_json"] or "{}"),
            "enabled": bool(row["enabled"]),
            "risk": row["risk"],
            "side_effects": row["side_effects"],
            "requires_approval": bool(row["approval"]),
            "timeout_ms": int(row["timeout_ms"]),
            "domains": json.loads(row["domains"] or "[]"),
            "created_at": float(row["created_at"]),
            "updated_at": float(row["updated_at"]),
        }

    def save(self, definition: Mapping[str, Any]) -> None:
        record = (
            str(definition["name"]),
            str(definition.get("description") or ""),
            str(definition["kind"]),
            json.dumps(definition.get("exec") or {}, ensure_ascii=False),
            json.dumps(definition.get("input_schema") or {}, ensure_ascii=False),
            1 if definition.get("enabled", True) else 0,
            str(definition.get("risk") or "medium"),
            str(definition.get("side_effects") or "exec"),
            1 if definition.get("requires_approval") else 0,
            int(definition.get("timeout_ms") or 0),
            json.dumps(definition.get("domains") or [], ensure_ascii=False),
            float(definition.get("created_at") or 0.0),
            float(definition.get("updated_at") or 0.0),
        )
        placeholders = ",".join("?" for _ in _COLUMNS)
        updates = ",".join(f"{column}=excluded.{column}"
                           for column in _COLUMNS if column != "name")
        self._write(
            f"INSERT INTO custom_tools({', '.join(_COLUMNS)}) VALUES ({placeholders}) "
            f"ON CONFLICT(name) DO UPDATE SET {updates}",
            record,
        )

    def get(self, name: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM custom_tools WHERE name = ?",
                                     (str(name),)).fetchone()
        return None if row is None else self._row_to_definition(row)

    def delete(self, name: str) -> bool:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("BEGIN IMMEDIATE")
            try:
                cur.execute("DELETE FROM custom_tools WHERE name = ?", (str(name),))
                deleted = cur.rowcount > 0
                cur.execute("COMMIT")
            except BaseException:
                cur.execute("ROLLBACK")
                raise
        return bool(deleted)

    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM custom_tools ORDER BY name").fetchall()
        return [self._row_to_definition(row) for row in rows]

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:  # pragma: no cover
                pass


def open_custom_tool_store(path: str | None = None) -> CustomToolStore:
    """按路径开 store：``None`` / ``":memory:"`` → 内存版，否则 SQLite。"""
    if not path or path == ":memory:":
        return MemoryCustomToolStore()
    return SQLiteCustomToolStore(path)


# --------------------------------------------------------------------- 注册表

_LOCK = threading.RLock()
_STORE: CustomToolStore | None = None


def get_store() -> CustomToolStore:
    """取当前 store（惰性建；默认内存版，生产由 ``configure()`` 注入 SQLite）。"""
    global _STORE
    with _LOCK:
        if _STORE is None:
            path = (os.getenv("AIAS_CUSTOM_TOOL_DB") or "").strip()
            _STORE = open_custom_tool_store(path or None)
        return _STORE


def configure(*, store: CustomToolStore | None = None,
              path: str | None = None) -> CustomToolStore:
    """替换注册表存储（测试/灰度）。传 ``store`` 或 ``path``，都不传则重建默认。"""
    global _STORE
    with _LOCK:
        if _STORE is not None:
            _STORE.close()
        _STORE = store if store is not None else open_custom_tool_store(path)
        return _STORE


def reset_registry() -> CustomToolStore:
    """丢弃当前 store 并换成空的内存版（测试清理用）。"""
    return configure(store=MemoryCustomToolStore())


def builtin_tool_names() -> set[str]:
    """内核已注册的工具名。内核不可用时返回空集（不让冲突判定把注册表打死）。"""
    try:
        from app.kernel.registry import registered_names

        return set(registered_names())
    except Exception:  # noqa: BLE001 - 内核缺失/循环导入时退化为「不判冲突」
        return set()


def register_custom_tool(payload: Mapping[str, Any], *, replace: bool = False,
                         store: CustomToolStore | None = None) -> dict[str, Any]:
    """注册一条自定义工具定义。

    返回 ``{"ok": bool, "tool": 定义, "error": str, "error_code": str}``；**不抛异常**。
    冲突分两类、都必须拒：内置工具名（改名覆盖等于偷偷替换内核能力）、已存在的自定义
    工具名（除非 ``replace=True``，那时保留原 ``created_at``）。
    """
    definition, error_code, error = normalize_definition(payload)
    if definition is None:
        return {"ok": False, "tool": None, "error": error, "error_code": error_code}

    target = store or get_store()
    name = definition["name"]
    if name in builtin_tool_names():
        return {"ok": False, "tool": None, "error_code": "name_conflict",
                "error": f"{name} 与内置工具重名（内置工具不可被覆盖）"}
    existing = target.get(name)
    if existing is not None and not replace:
        return {"ok": False, "tool": None, "error_code": "duplicate_tool",
                "error": f"{name} 已存在（如需更新请用 replace=True）"}
    if existing is not None:
        definition["created_at"] = float(existing.get("created_at") or definition["created_at"])
    target.save(definition)
    return {"ok": True, "tool": target.get(name) or definition, "error": "", "error_code": ""}


def unregister_custom_tool(name: str, *, store: CustomToolStore | None = None) -> dict[str, Any]:
    """注销一条自定义工具定义。不存在的名字返回 ``unknown_tool``（幂等删除由调用方选）。"""
    key = str(name or "").strip()
    target = store or get_store()
    if not key or target.get(key) is None:
        return {"ok": False, "deleted": key, "error_code": "unknown_tool",
                "error": f"未注册的工具: {key}"}
    target.delete(key)
    return {"ok": True, "deleted": key, "error": "", "error_code": ""}


def get_custom_tool(name: str, *, store: CustomToolStore | None = None) -> dict[str, Any] | None:
    """按名取定义（不存在返回 None）。"""
    return (store or get_store()).get(str(name or "").strip())


def is_custom_tool(name: str, *, store: CustomToolStore | None = None) -> bool:
    """名字是否命中自定义工具（``execute_tool`` 用它做分流判定）。"""
    return get_custom_tool(name, store=store) is not None


def list_custom_tools(*, enabled_only: bool = False,
                      store: CustomToolStore | None = None) -> list[dict[str, Any]]:
    """列自定义工具（按 name 升序）。``enabled_only`` 供路由/manifest 侧使用。"""
    rows = (store or get_store()).list()
    if enabled_only:
        rows = [row for row in rows if row.get("enabled")]
    return rows


# --------------------------------------------------------------------- manifest

def custom_tool_manifest(definition: Mapping[str, Any]) -> dict[str, Any]:
    """一条定义 → ToolRouter 能吃的 manifest（字段与 ``app.agent.manifest`` 逐项对齐）。"""
    kind = str(definition.get("kind") or "")
    return {
        "name": str(definition.get("name") or ""),
        "description": str(definition.get("description") or "") or f"自定义工具（{kind}）",
        "risk": str(definition.get("risk") or "medium"),
        "side_effects": str(definition.get("side_effects") or "exec"),
        "requires_approval": bool(definition.get("requires_approval")),
        "domains": list(definition.get("domains") or _domains_for(kind)),
        "primitives": [],
        "input_schema": dict(definition.get("input_schema") or {}),
        "output_schema": {
            "type": "object",
            "properties": {
                "ok": {"type": "boolean"},
                "output": {"type": "string"},
                "error": {"type": "string"},
                "error_code": {"type": "string"},
                "elapsed_ms": {"type": "number"},
            },
            "additionalProperties": True,
        },
        "evidence_types": ["tool_result"],
        "preconditions": {},
        "failure_modes": ["timeout", "blocked", "invalid_args", "target_error"],
        # 两个自定义标记：路由层不读，审计层要能区分「内置 vs 自定义」
        "custom": True,
        "custom_kind": kind,
    }


def custom_tool_manifests(*, store: CustomToolStore | None = None,
                          enabled_only: bool = True) -> list[dict[str, Any]]:
    """全部启用中的自定义工具 → manifest 列表（按 name 升序）。

    ``all_manifests()`` 把它的结果拼在内置清单之后；默认注册表为空时返回 ``[]``，
    拼接结果与改造前逐位相同——这条是回归红线（tests/test_custom_tools.py 钉住）。
    """
    return [custom_tool_manifest(row)
            for row in list_custom_tools(enabled_only=enabled_only, store=store)]


# --------------------------------------------------------------------- 执行入口

def _fail(name: str, kind: str, error_code: str, error: str, started: float,
          **extra: Any) -> dict[str, Any]:
    body = {
        "ok": False,
        "tool": name,
        "kind": kind,
        "output": "",
        "error": error,
        "error_code": error_code,
        "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
        "truncated": False,
    }
    body.update(extra)
    return body


def run_custom_tool(name: str, args: Mapping[str, Any] | None = None, *,
                    store: CustomToolStore | None = None,
                    output_limit: int | None = None) -> dict[str, Any]:
    """按名执行自定义工具：查定义 → 校验参数 → 执行 → 统一结构返回。

    错误码（``error_code``）：
      ``unknown_tool`` 未注册 / ``tool_disabled`` 被停用 / ``invalid_args`` 参数不合法 /
      ``invalid_exec`` 定义里的 exec 坏了 / ``interpreter_not_allowed`` 解释器被拒 /
      ``timeout`` 超时 / ``exit_code`` 非零退出 / ``internal_error`` 未预期异常。

    这里是「错误不抛给调用方」的边界：executor 与 API 都只读返回结构。异常被收敛成
    ``internal_error`` 而不是向上冒，因为一次工具故障不该打断整轮 agent 推理。
    """
    started = time.perf_counter()
    key = str(name or "").strip()
    definition = get_custom_tool(key, store=store) if key else None
    if definition is None:
        return _fail(key, "", "unknown_tool", f"未注册的工具: {key}", started)
    kind = str(definition.get("kind") or "")
    if not definition.get("enabled", True):
        return _fail(key, kind, "tool_disabled", f"工具 {key} 已停用（enabled=false）", started)

    if args is None:
        params: dict[str, Any] = {}
    elif isinstance(args, Mapping):
        params = dict(args)
    else:
        return _fail(key, kind, "invalid_args", "参数必须是 JSON 对象", started)

    schema = definition.get("input_schema") or {}
    problem = validate_args(schema, params)
    if problem:
        return _fail(key, kind, "invalid_args", problem, started)

    executor = _EXECUTORS.get(kind)
    if executor is None:
        return _fail(key, kind, "invalid_exec", f"未知执行器类型: {kind}", started)

    spec = dict(definition.get("exec") or {})
    spec.setdefault("name", key)
    timeout_ms = int(definition.get("timeout_ms") or DEFAULT_TIMEOUT_MS.get(kind, 60_000))
    try:
        if kind == "http":
            outcome = executor(spec, params, timeout_ms=timeout_ms,
                               response_limit=DEFAULT_RESPONSE_LIMIT)
        else:
            outcome = executor(spec, params, timeout_ms=timeout_ms, name=key,
                               output_limit=output_limit or DEFAULT_OUTPUT_LIMIT)
    except Exception as exc:  # noqa: BLE001 - 执行器故障必须变成一条可读观察
        return _fail(key, kind, "internal_error", f"{type(exc).__name__}: {exc}", started)

    body = {
        "ok": bool(outcome.get("ok")),
        "tool": key,
        "kind": kind,
        "output": outcome.get("output") or "",
        "error": outcome.get("error") or "",
        "error_code": outcome.get("error_code") or "",
        "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
        "truncated": bool(outcome.get("truncated")),
        "exit_code": outcome.get("exit_code"),
    }
    if "status" in outcome:
        body["status"] = outcome["status"]
    return body


__all__ = [
    "CustomToolStore",
    "MemoryCustomToolStore",
    "SQLiteCustomToolStore",
    "TOOL_KINDS",
    "INTERPRETERS",
    "builtin_tool_names",
    "configure",
    "custom_tool_manifest",
    "custom_tool_manifests",
    "get_custom_tool",
    "get_store",
    "is_custom_tool",
    "list_custom_tools",
    "normalize_definition",
    "open_custom_tool_store",
    "register_custom_tool",
    "render_template",
    "reset_registry",
    "resolve_interpreter",
    "run_command_executor",
    "run_custom_tool",
    "run_http_executor",
    "run_script_executor",
    "unregister_custom_tool",
    "validate_args",
]
