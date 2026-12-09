#!/usr/bin/env python
"""旧栈 import 扫描（AST 级，替代纯字符串匹配）。

背景（B10）：`scripts/check-no-legacy.ps1` 原来对 `app.agents` 做纯字符串匹配，
注释/文档字符串里出现一次就红——已经误伤过一次（`app/agent/construct_tools.py`
的模块注释写着“不 import app.agents.*”，门禁会把这句话当成违规）。

本脚本只看**真实 import 语句**：
  * `import app.agents.x`
  * `from app.agents import y`
  * `from app.agents.x import y`
  * `importlib.import_module("app.agents...")`（动态导入也算）
注释、docstring、字符串常量（非动态导入调用）一律不算。

用法：
  python scripts/e2e/scan_legacy_imports.py --root ai-platform/app --exclude app/agents
  python scripts/e2e/scan_legacy_imports.py --root ai-platform/app --exclude app/agents --json

退出码：0 = 没有旧栈 import；1 = 有（同时打印 file:line: module）。
输出只用 ASCII 前缀（`[FAIL]` / `[ OK ]`），文件名允许非 ASCII。
"""
from __future__ import annotations

import argparse
import ast
import json
import pathlib
import sys

LEGACY_PREFIX = "app.agents"


def _dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value)
        return f"{base}.{node.attr}" if base else node.attr
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return ""


def scan_file(path: pathlib.Path) -> list[dict]:
    try:
        # utf-8-sig：仓库里有 BOM + CRLF 的空模块（app/collector/__init__.py），
        # 用 utf-8 读会留下 U+FEFF → SyntaxError；Python 自己 import 是按 utf-8-sig 处理的。
        source = path.read_text(encoding="utf-8-sig", errors="replace")
        tree = ast.parse(source, filename=str(path))
    except SyntaxError as exc:
        return [{"path": str(path), "line": getattr(exc, "lineno", 0) or 0,
                 "module": "<syntax error>", "kind": "syntax_error",
                 "detail": str(exc)}]
    hits: list[dict] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module == LEGACY_PREFIX or module.startswith(LEGACY_PREFIX + "."):
                hits.append({"path": str(path), "line": node.lineno, "module": module,
                             "kind": "from"})
            else:
                for alias in node.names:
                    full = f"{module}.{alias.name}" if module else alias.name
                    if full == LEGACY_PREFIX or full.startswith(LEGACY_PREFIX + "."):
                        hits.append({"path": str(path), "line": node.lineno, "module": full,
                                     "kind": "from-name"})
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == LEGACY_PREFIX or alias.name.startswith(LEGACY_PREFIX + "."):
                    hits.append({"path": str(path), "line": node.lineno, "module": alias.name,
                                 "kind": "import"})
        elif isinstance(node, ast.Call):
            name = _dotted(node.func)
            if name.endswith("import_module") or name.endswith("__import__"):
                arg = node.args[0] if node.args else None
                target = _dotted(arg) if arg is not None else ""
                if target == LEGACY_PREFIX or target.startswith(LEGACY_PREFIX + "."):
                    hits.append({"path": str(path), "line": node.lineno, "module": target,
                                 "kind": "dynamic"})
    return hits


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="ai-platform/app")
    ap.add_argument("--exclude", action="append", default=[],
                    help="相对 --root 的目录前缀，可重复（旧栈本体自己不算违规）")
    ap.add_argument("--allow", action="append", default=[],
                    help="允许的文件（相对 --root），可重复，用于已登记的旧残留")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    root = pathlib.Path(args.root)
    if not root.is_dir():
        print(f"[FAIL] root not found: {root}")
        return 1
    excludes = [e.replace("\\", "/").strip("/") for e in args.exclude if e.strip()]
    allows = {a.replace("\\", "/").strip("/") for a in args.allow if a.strip()}

    hits: list[dict] = []
    scanned = 0
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        if any(rel == e or rel.startswith(e + "/") for e in excludes):
            continue
        if rel in allows:
            continue
        scanned += 1
        hits.extend(scan_file(path))

    if args.json:
        print(json.dumps({"scanned": scanned, "hits": hits}, ensure_ascii=False, indent=2))
    if hits:
        for hit in hits:
            print(f"[FAIL] {hit['path']}:{hit['line']} {hit['kind']} {hit['module']}")
        print(f"FAIL={len(hits)} scanned={scanned}")
        return 1
    print(f"[ OK ] no legacy imports (scanned={scanned}, excludes={excludes or []})")
    print("FAIL=0")
    return 0


if __name__ == "__main__":
    sys.exit(main())
