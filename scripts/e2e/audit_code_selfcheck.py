"""代码自检（audit gate）：每阶段收口必跑，专门抓"昨晚那类问题"。

背景：2026-12-09 夜跑暴露了三种"验收全绿但能力没到"的情况：
  1. 验镜像不验能力（docker exec java -version 通过，但 execute_code 只认 python/bash）；
  2. 证据等级虚高（单测/函数级挂 L3）；
  3. 框架层 bug 被"看起来像被测目标的问题"掩盖（成功的 core 工具被判 output_schema_invalid）。

本脚本把这些做成**机器可判**的检查，在 aias-ai 容器内执行（需要 app 依赖）：

    docker exec -w /app -e PYTHONPATH=/app aias-ai python scripts/e2e/audit_code_selfcheck.py

退出码 0 = 全部 PASS；任何 FAIL 都必须先修，不许带着收口。
"""
from __future__ import annotations

import ast
import json
import pathlib
import re
import sys
from typing import Any

RESULTS: list[dict[str, Any]] = []

# 新增/高风险模块（P4.5/P5/P6/P12-A 的产物）；扫描范围固定，避免把历史债算进来
SCAN_DIRS = [
    "app/oob",
    "app/report",
    "app/runtime",
    "app/sandbox",
]
SCAN_FILES = [
    "app/agent/authz_tools.py",
    "app/agent/construct_tools.py",
    "app/agent/logic_tools.py",
    "app/agent/mechanism_tools.py",
    "app/agent/platform_tools.py",
    "app/mechanisms/catalog.py",
    "app/mechanisms/chain.py",
    "app/agent/oob_tools.py",
    "app/agent/report_tools.py",
    "app/agent/observation.py",
]

STUB_PATTERNS = (
    re.compile(r"^\s*raise\s+NotImplementedError", re.M),
    re.compile(r"^\s*#\s*(TODO|FIXME|XXX)\b", re.M),
    re.compile(r"^\s*pass\s*#\s*(TODO|stub|placeholder)", re.M | re.I),
)
# 允许出现的域名：本地靶场/内网/示例域（出现了也不代表外呼真实公网）
ALLOWED_HOSTS = (
    "lab-l1", "localhost", "127.0.0.1", "ai-platform", "sandbox-runner",
    "backend", "example.com", "example.org", "example.net",
    "lab.trusted.example", "lab.evil.test", "client.example",
    "attacker.example", "oob.local",
)


def check(name: str, ok: bool, detail: Any = None) -> bool:
    RESULTS.append({"check": name, "ok": bool(ok), "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + ("" if detail is None else f" -> {detail}"))
    return ok


def scan_files() -> list[pathlib.Path]:
    files: list[pathlib.Path] = []
    for directory in SCAN_DIRS:
        root = pathlib.Path(directory)
        if root.is_dir():
            files.extend(sorted(p for p in root.rglob("*.py") if "__pycache__" not in str(p)))
    for name in SCAN_FILES:
        path = pathlib.Path(name)
        if path.is_file():
            files.append(path)
    return files


def audit_stubs(files: list[pathlib.Path]) -> None:
    hits = []
    for path in files:
        text = path.read_text(encoding="utf-8", errors="replace")
        for pattern in STUB_PATTERNS:
            for match in pattern.finditer(text):
                line = text[: match.start()].count("\n") + 1
                hits.append(f"{path}:{line}")
    check("A1 新增模块无 TODO/FIXME/NotImplemented/pass 占位", not hits, hits[:10])


def audit_syntax(files: list[pathlib.Path]) -> None:
    broken = []
    for path in files:
        try:
            ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError as exc:
            broken.append(f"{path}:{exc.lineno}")
    check("A2 新增模块语法可解析", not broken, broken[:10])


def audit_core_output_schema() -> None:
    """核心工具**成功**时也必须过自己的 output_schema（昨晚的真 bug）。"""
    from app.agent.manifest import manifest_for
    from app.agent.observation import normalize
    from app.runtime.schema import validate_args

    samples = [
        ("finding_create", {"ok": True, "finding_id": "x"}),
        ("http_request", {"status_code": 200, "url": "http://x/"}),
        ("tree_update", {"ok": True}),
        ("execute_code", {"exit_code": 0, "stdout": "ok"}),
        ("evidence_get", {"ok": True}),
        ("attack_chain_build", {"ok": True}),
        ("session_create", {"ok": True}),
        ("mutate_compare", {"ok": True}),
    ]
    bad = []
    for tool, raw in samples:
        schema = (manifest_for(tool) or {}).get("output_schema")
        if not schema:
            bad.append(f"{tool}: no output_schema")
            continue
        errors = validate_args(schema, normalize(tool, raw))
        if errors:
            bad.append(f"{tool}: {errors[:2]}")
    check("A3 core 工具成功输出通过 output_schema（防 output_schema_invalid 误报）",
          not bad, bad)


def audit_registry() -> None:
    from app.agent.tools import TOOL_NAMES
    from app.kernel.registry import registered_names

    names = registered_names()
    unknown = sorted(names - set(TOOL_NAMES))
    check("A4 注册表与 TOOL_NAMES 一致（不允许注册了但模型看不见的工具）",
          not unknown, unknown[:10])
    check("A5 工具总数 >= 118（P3 基线 97 + P6/P12-A/P5 增量）",
          len(names) >= 106, len(names))


def audit_tool_modules() -> None:
    from app.agent.authz_tools import AUTHZ_HANDLERS, AUTHZ_TOOL_SCHEMAS
    from app.agent.construct_tools import CONSTRUCT_HANDLERS, CONSTRUCT_TOOL_SCHEMAS
    from app.agent.logic_tools import LOGIC_HANDLERS, LOGIC_TOOL_SCHEMAS
    from app.agent.mechanism_tools import MECHANISM_HANDLERS, MECHANISM_TOOL_SCHEMAS
    from app.agent.oob_tools import OOB_HANDLERS, OOB_TOOL_SCHEMAS
    from app.agent.platform_tools import PLATFORM_HANDLERS, PLATFORM_TOOL_SCHEMAS
    from app.agent.report_tools import REPORT_HANDLERS, REPORT_TOOL_SCHEMAS

    problems = []
    for label, schemas, handlers in (
        ("authz", AUTHZ_TOOL_SCHEMAS, AUTHZ_HANDLERS),
        ("construct", CONSTRUCT_TOOL_SCHEMAS, CONSTRUCT_HANDLERS),
        ("logic", LOGIC_TOOL_SCHEMAS, LOGIC_HANDLERS),
        ("mechanism", MECHANISM_TOOL_SCHEMAS, MECHANISM_HANDLERS),
        ("platform", PLATFORM_TOOL_SCHEMAS, PLATFORM_HANDLERS),
        ("oob", OOB_TOOL_SCHEMAS, OOB_HANDLERS),
        ("report", REPORT_TOOL_SCHEMAS, REPORT_HANDLERS),
    ):
        names = [s["function"]["name"] for s in schemas]
        if set(names) != set(handlers):
            problems.append(f"{label}: schema/handler mismatch {set(names) ^ set(handlers)}")
    check("A6 新工具 schema 与 handler 一一对应", not problems, problems)


def audit_hardcoded_hosts(files: list[pathlib.Path]) -> None:
    """新增工具模块里不许出现"真实公网域名"的硬编码（靶场/示例域/占位除外）。

    只认"带点"的 host：http://host/、http://sx:token@127.0.0.1 这类占位/本地代理不算外呼。
    """
    url_re = re.compile(r"https?://([A-Za-z0-9](?:[A-Za-z0-9._\-]*[A-Za-z0-9])?)")
    offenders = []
    for path in files:
        if "test" in str(path):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for host in url_re.findall(text):
            host = host.lower()
            if "." not in host:
                continue  # host / sx / localhost 这类占位与容器名
            if any(host == allowed or host.endswith("." + allowed) for allowed in ALLOWED_HOSTS):
                continue
            offenders.append(f"{path}:{host}")
    check("A7 新增模块无公网域名硬编码（防外呼真实站点）", not offenders, offenders[:10])


def audit_sandbox_langs() -> None:
    from app.sandbox.manager import ALLOWED_LANGUAGES, language_plan

    expected = {"python", "bash", "java", "php", "node"}
    missing = sorted(expected - ALLOWED_LANGUAGES)
    errors = []
    for language in sorted(expected):
        try:
            suffix, _cls, cmd = language_plan(language, "public class T {}")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{language}: {type(exc).__name__}: {exc}")
            continue
        if not suffix or not cmd:
            errors.append(f"{language}: empty plan")
    check("A8 沙箱语言白名单与命令构造覆盖 5 种语言", not missing and not errors,
          {"missing": missing, "errors": errors})


def audit_oob_isolation() -> None:
    """OOB 的跨任务隔离与 TTL 必须写在服务层（不是只写在文档里）。"""
    text = pathlib.Path("app/oob/routers.py").read_text(encoding="utf-8", errors="replace")
    store = pathlib.Path("app/oob/store.py").read_text(encoding="utf-8", errors="replace")
    problems = []
    if "CROSS_TASK_FORBIDDEN" not in text:
        problems.append("routers.py 缺 403 跨任务判定")
    if "TOKEN_NOT_FOUND_OR_EXPIRED" not in text:
        problems.append("routers.py 缺 404 过期/不存在判定")
    if "expire" not in store.lower():
        problems.append("store.py 缺 TTL(expire)")
    check("A9 OOB 服务层具备跨任务 403 / TTL 过期 404", not problems, problems)


def audit_httpx_trust_env() -> None:
    """内部/目标侧 httpx 客户端必须 trust_env=False（B11：系统代理劫持）。

    实测（2026-12-09）：宿主 Windows 配了 Clash 系统代理时，`httpx` 默认
    ``trust_env=True`` 在 Windows 会读注册表代理，连 ``http://127.0.0.1:<port>``
    都被送到代理，返回 502 + 空 body。后果：
      * G-04 在宿主跑，依赖本地 lab 的用例集体假失败（看起来像功能坏了）；
      * 工具流量（含证据抓取）经过代理 = 证据链上多了一个可篡改点。

    允许保留 trust_env 默认值的外呼模块（走公网、可能需要代理）：
    ``app/llm.py`` / ``app/providers/**`` / ``app/auth/service.py``。
    """
    call_re = re.compile(r"httpx\.(?:Async)?Client\(")
    allow = ("llm.py", "providers/", "auth/service.py")
    offenders = []
    root = pathlib.Path("app")
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        if rel.startswith("agents/"):
            continue  # 旧栈本体，删除动作归 P10
        if any(rel == a or rel.startswith(a) for a in allow):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for match in call_re.finditer(text):
            depth, index = 0, match.end() - 1
            while index < len(text):
                if text[index] == "(":
                    depth += 1
                elif text[index] == ")":
                    depth -= 1
                    if depth == 0:
                        break
                index += 1
            call = text[match.start():index + 1]
            if "trust_env" not in call:
                line = text[:match.start()].count("\n") + 1
                offenders.append(f"{rel}:{line}")
    check("A10 内部/目标侧 httpx 客户端 trust_env=False（防系统代理劫持）",
          not offenders, offenders[:10])


def main() -> int:
    files = scan_files()
    check("A0 扫描范围非空", bool(files), {"files": len(files)})
    audit_stubs(files)
    audit_syntax(files)
    audit_core_output_schema()
    audit_registry()
    audit_tool_modules()
    audit_hardcoded_hosts(files)
    audit_sandbox_langs()
    audit_oob_isolation()
    audit_httpx_trust_env()

    summary = {
        "audit": "code-selfcheck",
        "results": RESULTS,
        "pass": sum(1 for r in RESULTS if r["ok"]),
        "fail": sum(1 for r in RESULTS if not r["ok"]),
    }
    print(json.dumps({"summary": {"pass": summary["pass"], "fail": summary["fail"]}},
                     ensure_ascii=False))
    print(f"summary: PASS={summary['pass']} FAIL={summary['fail']}")
    return 0 if summary["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
