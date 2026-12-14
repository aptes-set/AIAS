"""S8-08 自定义工具 + 工具用量计量验收测试。

测试原则（与 tests/test_notify.py 同一套，理由也相同）：

1. **真的起子进程 / 真的发 HTTP**：command/script 用 ``sys.executable`` 跑真 Python，
   http 用 127.0.0.1 上的 ``http.server`` 收真请求。"断言我们调了某个 mock" 只能证明
   代码被 import 过，证明不了工具能跑。
2. **不打外网**：所有目标都是环回地址，机器断网也能跑。
3. **不等真实时间**：超时用例用 0.05s 级短超时（不是 sleep 5 秒等它自己超），
   用量记账用可注入时钟。这个文件里没有一次「等 3 秒」的用例。
4. **两种存储跑同一套断言**：``tool_store`` / ``usage_store`` 参数化 memory/sqlite，
   行为分叉立刻红。
5. **内置工具数量不变**：``all_manifests()`` 在注销自定义工具后必须与基线逐位相同，
   这条是接线（manifest.py / executor.py）的回归红线。
"""

from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.runtime.tool_custom import (  # noqa: E402
    INTERPRETERS,
    MemoryCustomToolStore,
    SQLiteCustomToolStore,
    custom_tool_manifests,
    get_custom_tool,
    is_custom_tool,
    list_custom_tools,
    normalize_definition,
    register_custom_tool,
    render_template,
    resolve_interpreter,
    run_command_executor,
    run_custom_tool,
    run_http_executor,
    run_script_executor,
    unregister_custom_tool,
    validate_args,
)
from app.runtime.tool_usage import (  # noqa: E402
    MemoryToolUsageStore,
    SQLiteToolUsageStore,
    tool_usage_record,
    tool_usage_rows,
    tool_usage_stats,
)

PYTHON = sys.executable


# ============================================================== 全局状态清理

@pytest.fixture(autouse=True)
def _clean_registries():
    """每个用例前后都把两套全局注册表换成空内存版。

    自定义工具注册表是**进程级**状态，用例之间泄漏会让"注销后消失"这类断言假绿；
    显式重置比依赖执行顺序可靠。
    """
    from app.runtime import tool_custom, tool_usage

    tool_custom.reset_registry()
    tool_usage.reset_usage()
    try:
        yield
    finally:
        tool_custom.reset_registry()
        tool_usage.reset_usage()


@pytest.fixture(params=["memory", "sqlite"])
def tool_store(request, tmp_path):
    """自定义工具定义存储的两个实现。"""
    if request.param == "memory":
        store = MemoryCustomToolStore()
    else:
        store = SQLiteCustomToolStore(str(tmp_path / "custom_tools.db"))
    try:
        yield store
    finally:
        store.close()


@pytest.fixture(params=["memory", "sqlite"])
def usage_store(request, tmp_path):
    """用量账本的两个实现。"""
    if request.param == "memory":
        store = MemoryToolUsageStore()
    else:
        store = SQLiteToolUsageStore(str(tmp_path / "tool_usage.db"))
    try:
        yield store
    finally:
        store.close()


class _Recorder(BaseHTTPRequestHandler):
    """本地 HTTP 接收端：把每次请求（方法/路径/头/体）原样记下来。"""

    server_version = "ToolHTTPFixture/1.0"

    def _handle(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length)
        record = {
            "method": self.command,
            "path": self.path,
            "headers": {key.lower(): value for key, value in self.headers.items()},
            "body": raw.decode("utf-8", errors="replace"),
        }
        self.server.records.append(record)  # type: ignore[attr-defined]
        code, payload = self.server.responder(record)  # type: ignore[attr-defined]
        body = payload if isinstance(payload, bytes) else payload.encode("utf-8")
        self.send_response(int(code))
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            # 超时用例里客户端会先断开，服务端这时写不进去是**预期**而不是错误；
            # 不接住它，http.server 会把堆栈打到 stderr，把 pytest 的干净输出弄脏。
            return

    do_GET = _handle  # noqa: N815 - BaseHTTPRequestHandler 的命名约定
    do_POST = _handle  # noqa: N815
    do_PUT = _handle  # noqa: N815

    def log_message(self, fmt, *args):  # noqa: A003 - 静音，别污染测试输出
        return


@pytest.fixture
def http_sink():
    """127.0.0.1 上的一次性接收端（临时端口，不碰外网）。"""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Recorder)
    server.records = []  # type: ignore[attr-defined]
    server.responder = lambda record: (200, '{"ok":true}')  # type: ignore[attr-defined]
    thread = threading.Thread(target=server.serve_forever,
                              kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    holder = SimpleNamespace(
        base=f"http://127.0.0.1:{server.server_address[1]}",
        records=server.records,
        server=server,
        respond=lambda fn: setattr(server, "responder", fn),
    )
    try:
        yield holder
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


# ============================================================ 参数 Schema 校验

def test_validate_args_accepts_valid_shape():
    schema = {
        "type": "object",
        "properties": {
            "target": {"type": "string", "minLength": 1, "pattern": r"^[a-z0-9.\-]+$"},
            "port": {"type": "integer", "minimum": 1, "maximum": 65535},
            "tags": {"type": "array", "items": {"type": "string"}, "maxItems": 3},
            "mode": {"type": "string", "enum": ["fast", "full"]},
        },
        "required": ["target"],
        "additionalProperties": False,
    }
    assert validate_args(schema, {"target": "app.example.com", "port": 443,
                                  "tags": ["a", "b"], "mode": "fast"}) == ""


@pytest.mark.parametrize("args, needle", [
    ({}, "required"),
    ({"target": ""}, "长度"),
    ({"target": "UPPER CASE"}, "pattern"),
    ({"target": "ok", "port": 70000}, "不能大于"),
    ({"target": "ok", "port": "443"}, "类型"),
    ({"target": "ok", "mode": "turbo"}, "必须取"),
    ({"target": "ok", "tags": ["a", "b", "c", "d"]}, "不能多于"),
    ({"target": "ok", "extra": 1}, "不在 schema 允许"),
])
def test_validate_args_rejects_bad_shape(args, needle):
    schema = {
        "type": "object",
        "properties": {
            "target": {"type": "string", "minLength": 1, "pattern": r"^[a-z0-9.\-]+$"},
            "port": {"type": "integer", "minimum": 1, "maximum": 65535},
            "tags": {"type": "array", "items": {"type": "string"}, "maxItems": 3},
            "mode": {"type": "string", "enum": ["fast", "full"]},
        },
        "required": ["target"],
        "additionalProperties": False,
    }
    assert needle in validate_args(schema, args)


def test_validate_args_treats_empty_schema_as_no_constraint():
    assert validate_args({}, {"anything": 1}) == ""
    assert validate_args("not-a-schema", {"x": 1}) == ""


def test_render_template_handles_scalars_and_containers():
    params = {"host": "a.example.com", "port": 80, "ratio": 1.5, "flag": True,
              "none": None, "list": [1, 2]}
    assert render_template("{host}:{port}", params) == "a.example.com:80"
    assert render_template("{ratio}", params) == "1.5"
    assert render_template("{flag}", params) == "true"
    assert render_template("{none}", params) == ""
    assert render_template("{list}", params) == "[1,2]"
    assert render_template("{missing}", params) == "{missing}"


# ============================================================ command 执行器

def test_command_executor_runs_real_subprocess():
    """真起一个子进程，断言 stdout 是真 Python 打印的。"""
    out = run_command_executor(
        {"command": [PYTHON, "-c", "import sys;print('hello-from-child')", "{who}"]},
        {"who": "world"},
    )
    assert out["ok"] is True, out["error"]
    assert out["exit_code"] == 0
    assert "hello-from-child" in out["output"]


def test_command_executor_never_interprets_shell_metacharacters():
    """argv 注入拒绝：参数里的 ``;`` / ``&&`` 只是某个 argv 元素的普通字符。

    这不是"过滤危险字符"（永远漏），而是**根本不经过 shell**：子进程拿到几个独立的
    argv 元素，``echo INJECTED`` 从来不是一条命令。
    """
    hostile = "10.0.0.1; echo INJECTED"
    hostile2 = "a && echo INJECTED2"
    out = run_command_executor(
        {"command": [PYTHON, "-c", "import sys,json;print(json.dumps(sys.argv[1:]))",
                     "{target}", "{other}"]},
        {"target": hostile, "other": hostile2},
    )
    assert out["ok"] is True, out["error"]
    received = json.loads(out["output"].strip().splitlines()[-1])
    # 子进程看到的就是两个完整字符串，没有被切成「命令 + 参数」
    assert received == [hostile, hostile2]
    # 若被 shell 解释，输出里会多出独立的一行 INJECTED / INJECTED2
    lines = [line.strip() for line in out["output"].splitlines()]
    assert "INJECTED" not in lines
    assert "INJECTED2" not in lines


def test_command_executor_rejects_string_command():
    """字符串命令一律拒绝：允许它就只能靠引用做对，而引用做错是 RCE 级别。"""
    out = run_command_executor({"command": "nmap -p {ports} {target}"}, {"target": "x"})
    assert out["ok"] is False
    assert out["error_code"] == "invalid_exec"
    assert "argv" in out["error"]


def test_command_executor_reports_nonzero_exit_code():
    out = run_command_executor({"command": [PYTHON, "-c", "import sys;sys.exit(3)"]}, {})
    assert out["ok"] is False
    assert out["error_code"] == "exit_code"
    assert out["exit_code"] == 3


def test_command_executor_truncates_long_output():
    out = run_command_executor(
        {"command": [PYTHON, "-c", "print('x' * 5000)"]}, {}, output_limit=200)
    assert out["truncated"] is True
    assert len(out["output"].encode("utf-8")) <= 200


def test_command_executor_timeout_is_fast():
    """超时路径：0.05s 级超时 + 子进程 sleep 3s，断言整条路径没等 3 秒。"""
    out = run_command_executor(
        {"command": [PYTHON, "-c", "import time;time.sleep(3)"]}, {}, timeout_ms=50)
    assert out["ok"] is False
    assert out["error_code"] == "timeout"
    assert out["duration_ms"] < 2000, "超时没有真正打断子进程"


def test_command_executor_missing_executable():
    out = run_command_executor({"command": ["definitely-not-a-real-binary-xyz"]}, {})
    assert out["ok"] is False
    assert out["error_code"] == "executable_not_found"


# ============================================================= script 执行器

def test_script_executor_passes_params_on_stdin_and_env():
    code = (
        "import json, os, sys\n"
        "data = json.load(sys.stdin)\n"
        "print('stdin=' + data['target'])\n"
        "print('env=' + os.environ.get('TOOL_TARGET', ''))\n"
        "print('name=' + os.environ.get('AIAS_TOOL_NAME', ''))\n"
    )
    out = run_script_executor({"code": code, "interpreter": "python"},
                              {"target": "example.com"}, name="script_probe")
    assert out["ok"] is True, out["error"]
    assert "stdin=example.com" in out["output"]
    assert "env=example.com" in out["output"]
    assert "name=script_probe" in out["output"]


def test_script_executor_rejects_interpreter_outside_allowlist():
    """白名单是硬门槛：perl / 绝对路径 / ``sh -c`` 都不在表内。"""
    for hostile in ("perl", "/bin/sh", "sh -c", "python3.11 "):
        out = run_script_executor({"code": "print(1)", "interpreter": hostile}, {})
        assert out["ok"] is False, hostile
        assert out["error_code"] == "interpreter_not_allowed", hostile


def test_script_executor_rejects_empty_code():
    out = run_script_executor({"code": "   ", "interpreter": "python"}, {})
    assert out["ok"] is False
    assert out["error_code"] == "invalid_exec"


def test_script_executor_timeout_is_fast():
    code = "import time\ntime.sleep(3)\nprint('never')\n"
    out = run_script_executor({"code": code, "interpreter": "python"}, {}, timeout_ms=50)
    assert out["ok"] is False
    assert out["error_code"] == "timeout"
    assert out["duration_ms"] < 2000


def test_resolve_interpreter_returns_empty_for_unknown():
    assert resolve_interpreter("perl") == ""
    assert resolve_interpreter("python") != ""
    assert set(INTERPRETERS) == {"python", "python3", "node", "bash"}


# =============================================================== http 执行器

def test_http_executor_sends_real_request(http_sink):
    spec = {
        "method": "POST",
        "url": http_sink.base + "/submit?flag={flag}",
        "headers": {"Authorization": "Bearer {token}", "X-Static": "1"},
        "body": '{"flag":"{flag}"}',
    }
    out = run_http_executor(spec, {"flag": "CTF{x}", "token": "sekret"})

    assert out["ok"] is True, out["error"]
    assert out["status"] == 200
    assert len(http_sink.records) == 1
    record = http_sink.records[0]
    assert record["method"] == "POST"
    assert record["path"] == "/submit?flag=CTF{x}"
    assert record["headers"]["authorization"] == "Bearer sekret"
    assert record["headers"]["x-static"] == "1"
    assert record["body"] == '{"flag":"CTF{x}"}'
    assert "HTTP 200" in out["output"]


def test_http_executor_returns_status_for_error_response(http_sink):
    """4xx/5xx 不算工具失败：请求跑完了、响应拿到了，成败由调用方看 status。"""
    http_sink.respond(lambda record: (503, '{"error":"down"}'))
    out = run_http_executor({"method": "GET", "url": http_sink.base + "/x"}, {})
    assert out["ok"] is True
    assert out["status"] == 503
    assert "down" in out["output"]


def test_http_executor_truncates_response(http_sink):
    http_sink.respond(lambda record: (200, "y" * 40000))
    out = run_http_executor({"method": "GET", "url": http_sink.base + "/big"}, {},
                            response_limit=1000)
    assert out["ok"] is True
    assert out["truncated"] is True
    assert len(out["output"]) < 40000


def test_http_executor_times_out_fast(http_sink):
    def slow(record):
        import time as _time

        # 只要比客户端超时（80ms）长就够：0.4s 能让用例在 1s 内跑完，
        # 又不至于短到客户端还没超时就拿到响应（那会让用例偶发假绿）。
        _time.sleep(0.4)
        return 200, "late"

    http_sink.respond(slow)
    out = run_http_executor({"method": "GET", "url": http_sink.base + "/slow"},
                            {}, timeout_ms=80)
    assert out["ok"] is False
    assert out["error_code"] == "timeout"


def test_http_executor_rejects_bad_scheme_and_method():
    bad_scheme = run_http_executor({"method": "GET", "url": "file:///etc/passwd"}, {})
    assert bad_scheme["ok"] is False and bad_scheme["error_code"] == "invalid_exec"
    bad_method = run_http_executor({"method": "TRACE", "url": "http://127.0.0.1:1/x"}, {})
    assert bad_method["ok"] is False and bad_method["error_code"] == "invalid_exec"


def test_http_executor_reports_connection_error():
    out = run_http_executor({"method": "GET", "url": "http://127.0.0.1:1/nope"}, {},
                            timeout_ms=200)
    assert out["ok"] is False
    assert out["error_code"] in ("http_error", "timeout")


# ============================================================== 注册表与 manifest

def test_register_then_manifest_appears_and_unregister_removes_it(tool_store):
    """注册 → manifest 出现 → 注销后消失（同一 store，两条路径都真调用）。"""
    definition = {
        "name": "custom_echo",
        "description": "回显参数",
        "kind": "command",
        "exec": {"command": [PYTHON, "-c", "print('{value}')"]},
        "input_schema": {"type": "object", "properties": {"value": {"type": "string"}}},
    }
    assert custom_tool_manifests(store=tool_store) == []

    outcome = register_custom_tool(definition, store=tool_store)
    assert outcome["ok"] is True, outcome["error"]
    manifests = custom_tool_manifests(store=tool_store)
    assert [item["name"] for item in manifests] == ["custom_echo"]
    manifest = manifests[0]
    # 字段与 app.agent.manifest 的内置 manifest 对齐（缺字段会让 ToolRouter KeyError）
    for key in ("name", "description", "risk", "side_effects", "requires_approval",
                "domains", "primitives", "input_schema", "output_schema",
                "evidence_types", "preconditions", "failure_modes"):
        assert key in manifest, key
    assert manifest["custom"] is True and manifest["custom_kind"] == "command"
    assert manifest["input_schema"]["properties"]["value"]["type"] == "string"

    assert unregister_custom_tool("custom_echo", store=tool_store)["ok"] is True
    assert custom_tool_manifests(store=tool_store) == []
    assert get_custom_tool("custom_echo", store=tool_store) is None


def test_all_manifests_keeps_builtin_order_and_count():
    """接线红线：自定义工具只做**追加**，内置清单一位都不许动。"""
    from app.agent.manifest import all_manifests

    baseline = [item["name"] for item in all_manifests()]
    assert len(baseline) == len(set(baseline)), "内置 manifest 有重名，基线不可信"

    # 这里必须走全局注册表（manifest.py 读的就是它），不传 store
    registered = register_custom_tool({
        "name": "custom_after_builtin",
        "kind": "command",
        "exec": {"command": [PYTHON, "-c", "print(1)"]},
        "description": "追加在最后的自定义工具",
    })
    assert registered["ok"] is True, registered["error"]

    merged = [item["name"] for item in all_manifests()]
    assert merged[:len(baseline)] == baseline, "内置工具顺序被改变了"
    assert len(merged) == len(baseline) + 1
    assert merged[-1] == "custom_after_builtin"

    unregister_custom_tool("custom_after_builtin")
    assert [item["name"] for item in all_manifests()] == baseline, "注销后没有逐位还原"


def test_disabled_tool_is_not_in_manifests_but_can_be_listed():
    payload = {"name": "custom_off", "kind": "command", "enabled": False,
               "exec": {"command": [PYTHON, "-c", "print(1)"]}}
    assert register_custom_tool(payload)["ok"] is True
    assert custom_tool_manifests() == []
    assert [item["name"] for item in list_custom_tools()] == ["custom_off"]
    assert [item["name"] for item in list_custom_tools(enabled_only=True)] == []
    run = run_custom_tool("custom_off", {})
    assert run["ok"] is False and run["error_code"] == "tool_disabled"


def test_store_roundtrip_consistent_across_implementations(tool_store):
    payload = {
        "name": "custom_roundtrip",
        "description": "roundtrip",
        "kind": "script",
        "exec": {"code": "print('hi')", "interpreter": "python"},
        "input_schema": {"type": "object", "properties": {"x": {"type": "integer"}}},
        "risk": "high",
    }
    assert register_custom_tool(payload, store=tool_store)["ok"] is True
    stored = get_custom_tool("custom_roundtrip", store=tool_store)
    assert stored["kind"] == "script"
    assert stored["exec"]["interpreter"] == "python"
    assert stored["risk"] == "high"
    assert stored["requires_approval"] is True  # risk=high 默认需要审批
    assert stored["input_schema"]["properties"]["x"]["type"] == "integer"
    assert is_custom_tool("custom_roundtrip", store=tool_store) is True

    # 返回值是快照：改它不该改到存储
    stored["description"] = "mutated"
    assert get_custom_tool("custom_roundtrip", store=tool_store)["description"] == "roundtrip"

    assert unregister_custom_tool("custom_roundtrip", store=tool_store)["ok"] is True
    assert unregister_custom_tool("custom_roundtrip", store=tool_store)["ok"] is False


def test_replace_updates_definition_and_keeps_created_at(tool_store):
    base = {"name": "custom_replace", "description": "v1", "kind": "command",
            "exec": {"command": [PYTHON, "-c", "print(1)"]}}
    first = register_custom_tool(base, store=tool_store)
    assert first["ok"] is True
    created_at = first["tool"]["created_at"]

    duplicate = register_custom_tool(base, store=tool_store)
    assert duplicate["ok"] is False and duplicate["error_code"] == "duplicate_tool"

    updated = register_custom_tool({**base, "description": "v2"}, replace=True,
                                   store=tool_store)
    assert updated["ok"] is True
    assert updated["tool"]["description"] == "v2"
    assert updated["tool"]["created_at"] == pytest.approx(created_at)


def test_normalize_definition_rejects_bad_kinds_and_names():
    cases = [
        ({"name": "Bad Name", "kind": "command", "exec": {"command": [PYTHON]}},
         "invalid_name"),
        ({"name": "1starts_with_digit", "kind": "command",
          "exec": {"command": [PYTHON]}}, "invalid_name"),
        ({"name": "custom_kind", "kind": "shell", "exec": {"command": [PYTHON]}},
         "invalid_kind"),
        ({"name": "custom_empty", "kind": "command", "exec": {}}, "invalid_exec"),
        ({"name": "custom_script", "kind": "script", "exec": {"code": ""}}, "invalid_exec"),
        ({"name": "custom_http", "kind": "http", "exec": {"url": "http://x/y"}},
         "invalid_schema"),
        ({"name": "custom_scheme", "kind": "http",
          "exec": {"url": "ftp://x/y"}, "input_schema": {"properties": {"a": {}}}},
         "invalid_exec"),
        ({"name": "custom_risk", "kind": "command", "risk": "apocalyptic",
          "exec": {"command": [PYTHON]}}, "invalid_risk"),
    ]
    for payload, expected in cases:
        definition, code, _ = normalize_definition(payload)
        assert definition is None, payload
        assert code == expected, (payload, code)


# ================================================================ 执行入口

def test_run_custom_tool_end_to_end_command():
    register_custom_tool({
        "name": "custom_e2e",
        "kind": "command",
        "exec": {"command": [PYTHON, "-c", "print('value={value}')"]},
        "input_schema": {"type": "object",
                         "properties": {"value": {"type": "string"}},
                         "required": ["value"]},
    })
    result = run_custom_tool("custom_e2e", {"value": "42"})
    assert result["ok"] is True, result["error"]
    assert result["tool"] == "custom_e2e"
    assert result["kind"] == "command"
    assert "value=42" in result["output"]
    assert result["error"] == "" and result["error_code"] == ""
    assert result["elapsed_ms"] >= 0.0
    assert set(result) >= {"ok", "output", "error", "error_code", "elapsed_ms",
                           "tool", "kind"}


def test_run_custom_tool_unknown_tool():
    result = run_custom_tool("no_such_custom_tool", {})
    assert result["ok"] is False
    assert result["error_code"] == "unknown_tool"
    assert "no_such_custom_tool" in result["error"]


def test_run_custom_tool_invalid_args():
    register_custom_tool({
        "name": "custom_strict",
        "kind": "command",
        "exec": {"command": [PYTHON, "-c", "print(1)"]},
        "input_schema": {"type": "object",
                         "properties": {"port": {"type": "integer", "maximum": 65535}},
                         "required": ["port"]},
    })
    missing = run_custom_tool("custom_strict", {})
    assert missing["ok"] is False and missing["error_code"] == "invalid_args"
    assert "required" in missing["error"]

    out_of_range = run_custom_tool("custom_strict", {"port": 70000})
    assert out_of_range["ok"] is False
    assert out_of_range["error_code"] == "invalid_args"

    wrong_type = run_custom_tool("custom_strict", {"port": "443"})
    assert wrong_type["ok"] is False
    assert wrong_type["error_code"] == "invalid_args"

    assert run_custom_tool("custom_strict", {"port": 443})["ok"] is True


def test_run_custom_tool_rejects_non_mapping_args():
    register_custom_tool({"name": "custom_args", "kind": "command",
                          "exec": {"command": [PYTHON, "-c", "print(1)"]}})
    result = run_custom_tool("custom_args", ["not", "a", "dict"])  # type: ignore[arg-type]
    assert result["ok"] is False
    assert result["error_code"] == "invalid_args"


def test_run_custom_tool_timeout_path():
    register_custom_tool({
        "name": "custom_slow",
        "kind": "command",
        "timeout_ms": 50,
        "exec": {"command": [PYTHON, "-c", "import time;time.sleep(3)"]},
    })
    result = run_custom_tool("custom_slow", {})
    assert result["ok"] is False
    assert result["error_code"] == "timeout"
    assert result["elapsed_ms"] < 2000


def test_run_custom_tool_http_via_registry(http_sink):
    register_custom_tool({
        "name": "custom_http_probe",
        "kind": "http",
        "exec": {"method": "GET", "url": http_sink.base + "/probe?q={q}",
                 "headers": {"X-Token": "{token}"}},
        "input_schema": {"type": "object",
                         "properties": {"q": {"type": "string"},
                                        "token": {"type": "string"}},
                         "required": ["q"]},
    })
    result = run_custom_tool("custom_http_probe", {"q": "hello", "token": "t-1"})
    assert result["ok"] is True, result["error"]
    assert result["kind"] == "http"
    assert "HTTP 200" in result["output"]
    record = http_sink.records[-1]
    assert record["path"] == "/probe?q=hello"
    assert record["headers"]["x-token"] == "t-1"


def test_builtin_name_collision_is_rejected():
    from app.kernel.registry import registered_names

    builtin_name = sorted(registered_names())[0]
    outcome = register_custom_tool({
        "name": builtin_name,
        "kind": "command",
        "exec": {"command": [PYTHON, "-c", "print('hijacked')"]},
    })
    assert outcome["ok"] is False
    assert outcome["error_code"] == "name_conflict"
    assert builtin_name in outcome["error"]


# ============================================================== 用量计量

def test_tool_usage_record_and_four_facts(usage_store):
    """四类数字：调用次数 / 成功失败 / 累计与分位耗时 / 最后使用时间。"""
    for ok, elapsed, task in ((True, 10.0, "T-1"), (True, 30.0, "T-1"),
                              (False, 20.0, "T-2"), (False, 40.0, "T-2")):
        tool_usage_record("custom_meter", ok=ok, elapsed_ms=elapsed, task_id=task,
                          error="" if ok else "boom", at=1_000.0 + elapsed,
                          store=usage_store)

    stats = tool_usage_stats("custom_meter", store=usage_store)
    assert stats["found"] is True
    assert stats["calls"] == 4
    assert stats["ok"] == 2
    assert stats["failed"] == 2
    assert stats["ok_rate"] == pytest.approx(0.5)
    assert stats["elapsed_ms_total"] == pytest.approx(100.0)
    assert stats["elapsed_ms_avg"] == pytest.approx(25.0)
    # 最近秩法分位（排序后 10/20/30/40）
    assert stats["latency_ms"]["p50"] == 20.0
    assert stats["latency_ms"]["p90"] == 40.0
    assert stats["latency_ms"]["p95"] == 40.0
    assert stats["latency_ms"]["p99"] == 40.0
    assert stats["latency_ms"]["min"] == 10.0
    assert stats["latency_ms"]["max"] == 40.0
    # 最后使用时间取 max(at)，不是「最后写入的那条」
    assert stats["last_used_at"] == pytest.approx(1_040.0)
    assert stats["first_used_at"] == pytest.approx(1_010.0)
    # 按任务聚合
    assert set(stats["by_task"]) == {"T-1", "T-2"}
    assert stats["by_task"]["T-1"] == {"calls": 2, "ok": 2, "failed": 0,
                                       "elapsed_ms_total": 40.0,
                                       "last_used_at": pytest.approx(1_030.0),
                                       "elapsed_ms_avg": 20.0}
    assert stats["by_task"]["T-2"]["failed"] == 2
    assert stats["by_task"]["T-2"]["calls"] == 2


def test_tool_usage_stats_aggregates_all_tools(usage_store):
    tool_usage_record("custom_a", ok=True, elapsed_ms=5.0, task_id="T-9",
                      at=10.0, store=usage_store)
    tool_usage_record("custom_b", ok=False, elapsed_ms=7.0, task_id="T-9",
                      error="nope", at=11.0, store=usage_store)
    summary = tool_usage_stats(store=usage_store)
    assert summary["count"] == 2
    assert summary["total_calls"] == 2
    assert summary["total_failed"] == 1
    assert [item["tool"] for item in summary["tools"]] == ["custom_a", "custom_b"]
    # 单工具没被调用过：found=False 而不是抛错
    empty = tool_usage_stats("custom_never", store=usage_store)
    assert empty["found"] is False and empty["calls"] == 0
    assert empty["latency_ms"]["p50"] == 0.0


def test_tool_usage_stats_identical_across_stores(tmp_path):
    """两存储对同一批记录必须给出逐位相同的统计（分位自己算是为了这个）。"""
    memory = MemoryToolUsageStore()
    sqlite_store = SQLiteToolUsageStore(str(tmp_path / "usage.db"))
    try:
        rows = [(True, 3.0, "T-1"), (False, 9.0, "T-1"), (True, 12.0, "T-2"),
                (True, 0.5, "T-2"), (False, 30.0, "T-3")]
        for index, (ok, elapsed, task) in enumerate(rows):
            for store in (memory, sqlite_store):
                tool_usage_record("custom_same", ok=ok, elapsed_ms=elapsed,
                                  task_id=task, at=100.0 + index, store=store)
        assert tool_usage_stats("custom_same", store=memory) == \
            tool_usage_stats("custom_same", store=sqlite_store)
    finally:
        memory.close()
        sqlite_store.close()


def test_tool_usage_record_is_side_channel():
    """记账写不进去不能影响调用：坏 store 返回 written=False，绝不抛。"""
    class _Broken:
        def record(self, row):
            raise RuntimeError("ledger down")

        def rows(self, **kwargs):
            raise RuntimeError("ledger down")

        def tools(self):
            raise RuntimeError("ledger down")

        def close(self):
            return None

    broken = _Broken()
    written = tool_usage_record("custom_x", ok=True, elapsed_ms=1.0, store=broken)
    assert written["written"] is False
    assert tool_usage_stats("custom_x", store=broken)["calls"] == 0
    assert tool_usage_stats(store=broken)["count"] == 0


def test_tool_usage_rows_are_append_only(usage_store):
    for index in range(3):
        tool_usage_record("custom_append", ok=bool(index % 2), elapsed_ms=float(index),
                          task_id="T-a", at=float(index), store=usage_store)
    rows = tool_usage_rows(tool="custom_append", store=usage_store)
    assert len(rows) == 3
    assert [row["at"] for row in rows] == [0.0, 1.0, 2.0]
    assert tool_usage_rows(tool="custom_append", task_id="T-a",
                           store=usage_store)[0]["ok"] is False
    assert tool_usage_rows(tool="custom_append", task_id="T-zzz", store=usage_store) == []


# =================================================================== 接线

def test_execute_tool_routes_custom_tool_and_meters_usage():
    """executor 接线：命中自定义工具 → 走 run_custom_tool → 记一条用量。"""
    import asyncio

    from app.agent.executor import execute_tool

    register_custom_tool({
        "name": "custom_wired",
        "kind": "command",
        "exec": {"command": [PYTHON, "-c", "print('wired-ok')"]},
    })
    result = asyncio.run(execute_tool("custom_wired", {}, user_id=1, task_id="T-wire"))
    assert result["ok"] is True
    assert "wired-ok" in result["output"]

    stats = tool_usage_stats("custom_wired")
    assert stats["calls"] == 1 and stats["ok"] == 1
    assert stats["by_task"]["T-wire"]["calls"] == 1


def test_execute_tool_meters_failed_custom_tool():
    import asyncio

    from app.agent.executor import execute_tool

    register_custom_tool({
        "name": "custom_wired_fail",
        "kind": "command",
        "exec": {"command": [PYTHON, "-c", "import sys;sys.exit(2)"]},
    })
    result = asyncio.run(execute_tool("custom_wired_fail", {}, task_id="T-fail"))
    assert result["ok"] is False and result["error_code"] == "exit_code"
    stats = tool_usage_stats("custom_wired_fail")
    assert stats["calls"] == 1 and stats["failed"] == 1
    assert stats["by_task"]["T-fail"]["failed"] == 1


def test_api_custom_tool_lifecycle_and_usage():
    """APIRouter 全链路：注册 → 清单 → 执行（真实子进程）→ 用量 → 注销。"""
    from app.routers import customtool_api

    app = FastAPI()
    app.include_router(customtool_api.router)
    customtool_api.configure(tool_store=MemoryCustomToolStore(),
                             usage_store=MemoryToolUsageStore())
    client = TestClient(app)

    body = {
        "name": "custom_api_echo",
        "description": "API 注册的回显工具",
        "kind": "command",
        "exec": {"command": [PYTHON, "-c", "print('api={value}')"]},
        "input_schema": {"type": "object",
                         "properties": {"value": {"type": "string"}},
                         "required": ["value"]},
    }
    created = client.post("/custom-tools", json=body)
    assert created.status_code == 200, created.text
    assert created.json()["tool"]["name"] == "custom_api_echo"

    listed = client.get("/custom-tools")
    assert listed.status_code == 200
    assert [item["name"] for item in listed.json()["tools"]] == ["custom_api_echo"]

    ran = client.post("/custom-tools/custom_api_echo/run",
                      json={"args": {"value": "7"}, "task_id": "T-api"})
    assert ran.status_code == 200, ran.text
    assert "api=7" in ran.json()["output"]

    usage = client.get("/tool-usage")
    assert usage.status_code == 200
    assert usage.json()["total_calls"] == 1
    single = client.get("/tool-usage/custom_api_echo")
    assert single.status_code == 200
    assert single.json()["calls"] == 1
    assert single.json()["by_task"]["T-api"]["calls"] == 1

    deleted = client.delete("/custom-tools/custom_api_echo")
    assert deleted.status_code == 200
    assert client.get("/custom-tools").json()["count"] == 0
    assert client.delete("/custom-tools/custom_api_echo").status_code == 404


def test_api_rejects_bad_definition_and_unknown_run():
    from app.routers import customtool_api

    app = FastAPI()
    app.include_router(customtool_api.router)
    customtool_api.configure(tool_store=MemoryCustomToolStore(),
                             usage_store=MemoryToolUsageStore())
    client = TestClient(app)

    bad_name = client.post("/custom-tools", json={
        "name": "Bad-Name", "kind": "command", "exec": {"command": [PYTHON]}})
    assert bad_name.status_code == 422
    assert bad_name.json()["error_code"] == "invalid_name"

    bad_kind = client.post("/custom-tools", json={
        "name": "custom_api_kind", "kind": "shell", "exec": {"command": [PYTHON]}})
    assert bad_kind.status_code == 422
    assert bad_kind.json()["error_code"] == "invalid_kind"

    unknown_run = client.post("/custom-tools/nope/run", json={"args": {}})
    assert unknown_run.status_code == 404
    assert unknown_run.json()["error_code"] == "unknown_tool"

    # 参数不合法 → 422，但工具本身是注册成功的
    ok_body = {
        "name": "custom_api_strict", "kind": "command",
        "exec": {"command": [PYTHON, "-c", "print(1)"]},
        "input_schema": {"type": "object", "properties": {"n": {"type": "integer"}},
                         "required": ["n"]},
    }
    assert client.post("/custom-tools", json=ok_body).status_code == 200
    invalid = client.post("/custom-tools/custom_api_strict/run", json={"args": {}})
    assert invalid.status_code == 422
    assert invalid.json()["error_code"] == "invalid_args"
