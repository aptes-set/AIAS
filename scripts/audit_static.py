#!/usr/bin/env python3
"""Sentinel-X static audit helper.

This is intentionally dependency-free (Python stdlib only) so it can run on a
locked-down host or inside the AI/engine containers where ruff/bandit are not
installed.

Usage:
    python scripts/audit_static.py [--root .] [--json out.json] [--md out.md]

It is a *lead generator*, not a replacement for tests: every hit still needs a
human/targeted-test confirmation.  The report is written to ``reports/audit`` by
default.
"""
from __future__ import annotations

import argparse
import ast
import collections
import json
import os
import re
import sys
from datetime import datetime, timezone

SKIP_DIRS = {
    ".git", "node_modules", "__pycache__", ".pytest_cache", "target", "dist",
    ".venv", "venv", ".mypy_cache", ".ruff_cache", "certs", "data", "logs",
    "release", "migration",
}
CODE_EXT = {".py", ".java", ".vue", ".js", ".ts", ".sh", ".ps1", ".sql", ".yml", ".yaml"}

SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}


def iter_files(root: str):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            ext = os.path.splitext(name)[1].lower()
            if ext in CODE_EXT:
                yield os.path.join(dirpath, name)


def rel(root: str, path: str) -> str:
    return os.path.relpath(path, root).replace("\\", "/")


def add(found, root, path, line, rule, severity, message, snippet=""):
    found.append({
        "file": rel(root, path),
        "line": line,
        "rule": rule,
        "severity": severity,
        "message": message,
        "snippet": snippet.strip()[:220],
    })


# --------------------------------------------------------------------------
# Python AST rules
# --------------------------------------------------------------------------
class PyVisitor(ast.NodeVisitor):
    def __init__(self, root, path, src, found):
        self.root, self.path, self.src, self.found = root, path, src, found
        self.lines = src.splitlines()
        self.async_depth = 0
        self.func_stack = []

    def _snippet(self, node):
        try:
            return self.lines[node.lineno - 1]
        except Exception:
            return ""

    def _add(self, node, rule, severity, msg):
        add(self.found, self.root, self.path, getattr(node, "lineno", 0),
            rule, severity, msg, self._snippet(node))

    def visit_FunctionDef(self, node):
        self._visit_func(node)

    def visit_AsyncFunctionDef(self, node):
        self.async_depth += 1
        try:
            self._visit_func(node)
        finally:
            self.async_depth -= 1

    def _visit_func(self, node):
        self.func_stack.append(node.name)
        try:
            for d in node.args.defaults:
                if isinstance(d, (ast.List, ast.Dict, ast.Set)):
                    self._add(node, "py/mutable-default", "medium",
                              f"函数 {node.name} 使用可变默认参数（跨调用共享状态）")
            for n in ast.walk(node):
                if isinstance(n, ast.Call):
                    self._check_call(n, node)
            # complexity
            branches = sum(1 for n in ast.walk(node) if isinstance(
                n, (ast.If, ast.For, ast.While, ast.Try, ast.BoolOp)))
            if branches > 25:
                self._add(node, "py/high-complexity", "low",
                          f"函数 {node.name} 分支数 {branches}，建议拆分")
            self.generic_visit(node)
        finally:
            self.func_stack.pop()

    def _check_call(self, n, func):
        fn = n.func
        name = fn.attr if isinstance(fn, ast.Attribute) else (fn.id if isinstance(fn, ast.Name) else "")
        if name in ("eval", "exec"):
            self._add(n, "py/eval-exec", "high", f"使用 {name}() 动态执行")
        if name == "sleep" and self.async_depth and isinstance(fn, ast.Attribute):
            self._add(n, "py/blocking-sleep-async", "medium",
                      "async 函数内 time.sleep 会阻塞事件循环")
        if name in ("get", "post", "put", "delete", "request") and isinstance(fn, ast.Attribute) \
                and isinstance(fn.value, ast.Name) and fn.value.id == "requests" and self.async_depth:
            self._add(n, "py/blocking-http-async", "high",
                      "async 函数内使用同步 requests，阻塞事件循环")
        if name in ("run", "call", "Popen", "check_output") and isinstance(fn, ast.Attribute) \
                and isinstance(fn.value, ast.Name) and fn.value.id == "subprocess":
            for kw in n.keywords:
                if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                    self._add(n, "py/subprocess-shell", "high", "subprocess shell=True")

    def visit_ExceptHandler(self, node):
        if node.type is None:
            self._add(node, "py/bare-except", "medium", "裸 except 会吞掉 KeyboardInterrupt/SystemExit")
        if isinstance(node.type, ast.Name) and node.type.id == "Exception":
            if len(node.body) == 1 and isinstance(node.body[0], ast.Pass):
                self._add(node, "py/except-pass", "high", "except Exception: pass 静默吞异常")
            elif len(node.body) == 1 and isinstance(node.body[0], ast.Return):
                val = node.body[0].value
                if isinstance(val, ast.Constant) and val.value is None:
                    self._add(node, "py/except-return-none", "medium",
                              "异常被转成 None，调用方难以区分失败与空值")
        self.generic_visit(node)

    def visit_Assert(self, node):
        # asserts are stripped under python -O; only flag asserts used as
        # validation inside request handlers (heuristic: test attr absent).
        if getattr(node, "col_offset", 0) > 0:
            self._add(node, "py/assert-validation", "low",
                      "assert 在 -O 下会被移除，不应作为请求校验")


# --------------------------------------------------------------------------
# Text rules
# --------------------------------------------------------------------------
TEXT_RULES = [
    # (regex, rule, severity, message)
    (re.compile(r"\beval\s*\("), "js/eval", "high", "动态 eval"),
    (re.compile(r"\.innerHTML\s*="), "js/innerhtml", "medium", "innerHTML 赋值（XSS 风险，需 DOMPurify）"),
    (re.compile(r"v-html\s*="), "vue/v-html", "medium", "v-html 渲染（XSS 风险）"),
    (re.compile(r"localStorage\.setItem\([^)]*(token|key|secret)", re.I), "js/token-localstorage", "high",
     "令牌写入 localStorage（XSS 可窃取）"),
    (re.compile(r"printStackTrace\s*\("), "java/print-stacktrace", "low", "printStackTrace 泄露堆栈"),
    (re.compile(r"new\s+URL\s*\("), "java/url-open", "low", "URL 打开，确认 SSRF 白名单"),
    (re.compile(r"X509TrustManager"), "java/trust-all", "high", "自定义 TrustManager"),
    (re.compile(r"\bMD5\b|\"MD5\"", re.I), "java/weak-hash", "medium", "MD5 用于安全场景"),
    (re.compile(r"new\s+Random\s*\("), "java/weak-random", "medium", "java.util.Random 不适合令牌"),
    (re.compile(r"Runtime\.getRuntime\(\)\.exec|ProcessBuilder"), "java/exec", "medium", "命令执行，确认输入来源"),
    (re.compile(r"(SELECT|INSERT|UPDATE|DELETE)\b[^\n]*(\+|\$\{)", re.I), "sql/string-build", "high",
     "SQL 字符串拼接，确认是否参数化"),
    (re.compile(r"verify\s*=\s*False|InsecureSkipVerify\s*:\s*true|rejectUnauthorized\s*:\s*false"),
     "tls/verify-disabled", "high", "关闭 TLS 校验"),
    (re.compile(r"(password|passwd|secret|api[_-]?key|token)\s*[:=]\s*[\"'][^\"']{8,}[\"']", re.I),
     "secret/hardcoded", "critical", "疑似硬编码凭据"),
    (re.compile(r"TODO|FIXME|XXX|HACK\b"), "code/todo", "info", "待办标记"),
]


def scan_text(root, path, found):
    try:
        src = open(path, encoding="utf-8", errors="replace").read()
    except OSError:
        return
    lines = src.splitlines()
    for i, line in enumerate(lines, 1):
        stripped = line.strip()
        if stripped.startswith(("#", "//", "*", "--")) and "TODO" not in stripped.upper():
            continue
        for rx, rule, sev, msg in TEXT_RULES:
            if rx.search(line):
                # reduce noise: skip tests for secret/hardcoded and todo
                if "/tests/" in path.replace("\\", "/") and rule in ("secret/hardcoded", "code/todo"):
                    continue
                add(found, root, path, i, rule, sev, msg, line)


def scan_python(root, path, found):
    try:
        src = open(path, encoding="utf-8").read()
    except (OSError, UnicodeDecodeError):
        return
    try:
        tree = ast.parse(src)
    except SyntaxError as e:
        add(found, root, path, e.lineno or 0, "py/syntax-error", "critical",
            f"语法错误: {e.msg}", (e.text or ""))
        return
    PyVisitor(root, path, src, found).visit(tree)
    scan_text(root, path, found)


def summarize(found):
    by_rule = collections.Counter(f["rule"] for f in found)
    by_sev = collections.Counter(f["severity"] for f in found)
    by_file = collections.Counter(f["file"] for f in found)
    return {
        "total": len(found),
        "by_severity": dict(by_sev),
        "by_rule": dict(by_rule.most_common()),
        "top_files": by_file.most_common(25),
    }


def to_markdown(root, found, summary):
    lines = [
        "# Sentinel-X 静态审计报告（自动生成）",
        "",
        f"- 生成时间：{datetime.now(timezone.utc).astimezone().isoformat(timespec='seconds')}",
        f"- 扫描根目录：`{root}`",
        f"- 命中总数：**{summary['total']}**",
        "",
        "## 严重度分布",
        "",
        "| 严重度 | 数量 |",
        "|---|---|",
    ]
    for sev in ("critical", "high", "medium", "low", "info"):
        lines.append(f"| {sev} | {summary['by_severity'].get(sev, 0)} |")
    lines += ["", "## 规则分布", "", "| 规则 | 数量 |", "|---|---|"]
    for rule, count in summary["by_rule"].items():
        lines.append(f"| `{rule}` | {count} |")
    lines += ["", "## 命中明细（按严重度）", "",
              "| 严重度 | 规则 | 位置 | 说明 |", "|---|---|---|---|"]
    for f in sorted(found, key=lambda x: (SEVERITY_ORDER.get(x["severity"], 9), x["file"], x["line"])):
        loc = f"{f['file']}:{f['line']}"
        lines.append(f"| {f['severity']} | `{f['rule']}` | `{loc}` | {f['message']} |")
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".")
    ap.add_argument("--json", default="")
    ap.add_argument("--md", default="")
    args = ap.parse_args()
    root = os.path.abspath(args.root)
    found = []
    for path in iter_files(root):
        ext = os.path.splitext(path)[1].lower()
        if ext == ".py":
            scan_python(root, path, found)
        else:
            # skip huge generated data files
            try:
                if os.path.getsize(path) > 2_000_000:
                    continue
            except OSError:
                continue
            scan_text(root, path, found)
    summary = summarize(found)
    out_dir = os.path.join(root, "reports", "audit")
    os.makedirs(out_dir, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    json_path = args.json or os.path.join(out_dir, f"static-audit-{stamp}.json")
    md_path = args.md or os.path.join(out_dir, f"static-audit-{stamp}.md")
    with open(json_path, "w", encoding="utf-8") as fh:
        json.dump({"root": root, "summary": summary, "findings": found}, fh,
                  ensure_ascii=False, indent=2)
    with open(md_path, "w", encoding="utf-8") as fh:
        fh.write(to_markdown(root, found, summary))
    print(json.dumps({"json": json_path, "md": md_path, **summary}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
