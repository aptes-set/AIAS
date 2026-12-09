"""源码审计引擎（SRC）：按语言规则集输出 `文件:行:类型`。

设计取舍
    不追求完备，追求"命中率 >= 2/3 类 + 误报 <= 1"：
    每个语言一套正则 + 极简数据流（源 -> 变量 -> 汇），不做完整 AST。
    "极简数据流"就三句话：
        ① 源：Java 的 getParameter/@RequestParam、PHP 的 $_GET/$_POST/...、
           Node 的 req.body/req.query/...
        ② 传播：赋值右侧出现源或被污染变量 -> 左侧变量被污染；
           右侧只有 `$map[$taintedKey]` 这种**下标**出现污染变量时不算传播
           （取的是 $map 的元素，key 只是索引）
        ③ 汇：执行类函数 + 同一行出现源/被污染变量 -> 命中

防误报的三条硬规则
    ① 先剥注释再匹配：注释里写"这里曾经有 SQL 注入"不算漏洞
    ② 明确的白名单/净化函数（Integer.parseInt、escapeshellarg、白名单 map 下标）
       会切断污染，不报
    ③ 参数化查询（prepareStatement("... ?") + setString）不报：SQL 字面量里没有拼接

输出
    Hit{file, line, type, severity, evidence, rule, language}
    evidence = 该行源码（去首尾空白、截断 200 字符），审计报告要能直接复现"哪一行"
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Iterator

# ---------------------------------------------------------------------------
# 语言与文件
# ---------------------------------------------------------------------------
LANGUAGE_BY_EXT: dict[str, str] = {
    ".java": "java",
    ".php": "php",
    ".php5": "php",
    ".phtml": "php",
    ".js": "node",
    ".mjs": "node",
    ".cjs": "node",
    ".ts": "node",
}

SKIP_DIRS: frozenset[str] = frozenset(
    {"node_modules", ".git", "vendor", "dist", "build", "target", "__pycache__", ".venv", "venv"}
)

MAX_FILE_BYTES = 1_000_000
EVIDENCE_CHARS = 200

SEVERITY: dict[str, str] = {
    "sql_injection": "critical",
    "command_injection": "critical",
    "insecure_deserialization": "critical",
    "code_injection": "high",
    "file_inclusion": "high",
    "prototype_pollution": "high",
    "xss": "medium",
}


@dataclass(frozen=True)
class Hit:
    file: str
    line: int
    type: str
    severity: str
    evidence: str
    rule: str
    language: str

    def as_dict(self) -> dict:
        return {
            "file": self.file,
            "line": self.line,
            "type": self.type,
            "severity": self.severity,
            "evidence": self.evidence,
            "rule": self.rule,
            "language": self.language,
        }

    def location(self) -> str:
        return f"{self.file}:{self.line}:{self.type}"


# ---------------------------------------------------------------------------
# 注释剥离（行级近似：保留行号，只把注释内容清空）
# ---------------------------------------------------------------------------
def _strip_block_comments(text: str) -> str:
    def repl(match: re.Match[str]) -> str:
        return "\n" * match.group(0).count("\n")

    return re.sub(r"/\*.*?\*/", repl, text, flags=re.DOTALL)


def _strip_line_comment(line: str, markers: tuple[str, ...]) -> str:
    """清掉行尾注释，但引号内的注释符不动（'http://x' 不能被截断）。"""
    out: list[str] = []
    quote = ""
    index = 0
    while index < len(line):
        char = line[index]
        if quote:
            out.append(char)
            if char == "\\" and index + 1 < len(line):
                out.append(line[index + 1])
                index += 2
                continue
            if char == quote:
                quote = ""
            index += 1
            continue
        if char in "\"'`":
            quote = char
            out.append(char)
            index += 1
            continue
        if any(line.startswith(marker, index) for marker in markers):
            break
        out.append(char)
        index += 1
    return "".join(out)


def _clean_lines(text: str, markers: tuple[str, ...]) -> list[str]:
    body = _strip_block_comments(text)
    return [_strip_line_comment(line, markers) for line in body.splitlines()]


# ---------------------------------------------------------------------------
# 公共小工具
# ---------------------------------------------------------------------------
_SUBSCRIPT_RE = re.compile(r"\[[^\]]*\]")


def _outside_subscripts(text: str) -> str:
    return _SUBSCRIPT_RE.sub("[]", text)


def _refers_java(text: str, names: Iterable[str]) -> str | None:
    hay = _outside_subscripts(text)
    for name in names:
        if re.search(rf"\b{re.escape(name)}\b", hay):
            return name
    return None


def _refers_php(text: str, names: Iterable[str]) -> str | None:
    hay = _outside_subscripts(text)
    for name in names:
        if re.search(rf"\${re.escape(name)}\b", hay):
            return name
    return None


def _clip(text: str) -> str:
    stripped = text.strip()
    return stripped if len(stripped) <= EVIDENCE_CHARS else stripped[:EVIDENCE_CHARS] + "..."


# ---------------------------------------------------------------------------
# Java
# ---------------------------------------------------------------------------
_JAVA_SOURCE = re.compile(
    r"getParameter|getQueryString|getHeader|getInputStream|getReader|getCookies|getPathInfo"
    r"|@RequestParam|@PathVariable|@RequestBody|@RequestHeader|@CookieValue"
)
_JAVA_SANITIZER = re.compile(
    r"Integer\.parseInt|Long\.parseLong|Double\.parseDouble|Float\.parseFloat|"
    r"BigDecimal\s*\(|UUID\.fromString|ESAPI|Encode\.for|Whitelist|WhiteList"
)
_JAVA_SQL_KW = re.compile(r"\b(?:SELECT|INSERT|UPDATE|DELETE)\b", re.IGNORECASE)
_JAVA_SQL_SINK = re.compile(
    r"\b(?:executeQuery|executeUpdate|execute|queryForList|queryForObject|queryForMap"
    r"|query|createStatement|prepareStatement|prepareCall)\s*\("
)
_JAVA_DESER = re.compile(
    r"new\s+ObjectInputStream\s*\(|\breadObject\s*\(|new\s+XMLDecoder\s*\("
    r"|new\s+Yaml\s*\(\s*\)\s*\.load\s*\("
)
_JAVA_ASSIGN = re.compile(r"^\s*(?:final\s+)?[\w<>\[\],\s.]*?([A-Za-z_$]\w*)\s*=\s*(.+?);?\s*$")


def _scan_java(text: str) -> list[tuple[int, str, str, str]]:
    """返回 [(line, type, rule, evidence)]。"""
    lines = _clean_lines(text, ("//",))
    found: list[tuple[int, str, str, str]] = []
    tainted: set[str] = set()
    for index, line in enumerate(lines, 1):
        if not line.strip():
            continue
        match = _JAVA_ASSIGN.match(line)
        lhs = match.group(1) if match else None
        rhs = match.group(2) if match else None
        sanitized = bool(_JAVA_SANITIZER.search(line))

        # ① SQL 拼接：SQL 关键字 + 加号 + （同行源 或 被污染变量）
        if _JAVA_SQL_KW.search(line) and "+" in line and not sanitized:
            if _JAVA_SOURCE.search(line) or _refers_java(line, tainted):
                found.append((index, "sql_injection", "java.sqli.concatenation", _clip(line)))

        # ② SQL 汇：执行语句里出现被污染变量
        if _JAVA_SQL_SINK.search(line) and not sanitized:
            if _JAVA_SOURCE.search(line) or _refers_java(line, tainted):
                found.append((index, "sql_injection", "java.sqli.sink", _clip(line)))

        # ③ 原生反序列化：ObjectInputStream / readObject / XMLDecoder
        if _JAVA_DESER.search(line):
            found.append(
                (index, "insecure_deserialization", "java.deser.sink", _clip(line))
            )

        # ④ 传播
        if lhs and rhs and not sanitized:
            if _JAVA_SOURCE.search(rhs) or _refers_java(rhs, tainted):
                tainted.add(lhs)
    return found


# ---------------------------------------------------------------------------
# PHP
# ---------------------------------------------------------------------------
_PHP_SOURCE = re.compile(r"\$_(?:GET|POST|REQUEST|COOKIE|FILES|SERVER|ENV)\b")
_PHP_SANITIZER = re.compile(
    r"escapeshellarg|escapeshellcmd|\bintval\b|\bfloatval\b|\babs\b|\bbasename\b"
    r"|\brealpath\b|htmlspecialchars|strip_tags|filter_var|\bstrval\b|\bmd5\b|\bsha1\b"
    r"|array_key_exists|in_array"
)
_PHP_LFI = re.compile(r"\b(?:include|include_once|require|require_once)\b")
_PHP_CMDI = re.compile(r"\b(?:system|exec|shell_exec|passthru|popen|proc_open|pcntl_exec)\s*\(")
_PHP_DESER = re.compile(r"\b(?:unserialize|maybe_unserialize)\s*\(")
_PHP_EVAL = re.compile(r"\beval\s*\(|\bassert\s*\(\s*\$")
_PHP_ASSIGN = re.compile(r"^\s*\$(\w+)\s*=\s*(.+?);\s*$")


def _scan_php(text: str) -> list[tuple[int, str, str, str]]:
    lines = _clean_lines(text, ("//", "#"))
    found: list[tuple[int, str, str, str]] = []
    tainted: set[str] = set()
    for index, line in enumerate(lines, 1):
        if not line.strip():
            continue
        match = _PHP_ASSIGN.match(line)
        lhs = match.group(1) if match else None
        rhs = match.group(2) if match else None
        sanitized = bool(_PHP_SANITIZER.search(line))
        tainted_ref = _refers_php(line, tainted)

        if _PHP_LFI.search(line) and not sanitized:
            if _PHP_SOURCE.search(line) or tainted_ref:
                found.append((index, "file_inclusion", "php.lfi.include", _clip(line)))
        if _PHP_CMDI.search(line) and not sanitized:
            if _PHP_SOURCE.search(line) or tainted_ref:
                found.append((index, "command_injection", "php.cmdi.shell", _clip(line)))
        if _PHP_DESER.search(line):
            found.append(
                (index, "insecure_deserialization", "php.deser.unserialize", _clip(line))
            )
        if _PHP_EVAL.search(line):
            found.append((index, "code_injection", "php.eval", _clip(line)))

        if lhs and rhs and not sanitized:
            if _PHP_SOURCE.search(rhs) or _refers_php(rhs, tainted):
                tainted.add(lhs)
    return found


# ---------------------------------------------------------------------------
# Node / TypeScript
# ---------------------------------------------------------------------------
_NODE_SOURCE = re.compile(
    r"\breq(?:uest)?\.(?:body|query|params|headers|cookies)\b|process\.argv"
    r"|location\.search|document\.URL"
)
_NODE_PROTO = re.compile(r"__proto__|constructor\s*\.\s*prototype|\.prototype\s*\[")
_NODE_MERGE = re.compile(
    r"\b(?:merge|mergeInto|mergeDeep|deepMerge|deepExtend|extend|assign|defaultsDeep"
    r"|setWith|set)\s*\("
)
_NODE_SHELL = re.compile(r"\b(?:exec|execSync|spawn|spawnSync|execFile|execFileSync)\s*\(")


def _scan_node(text: str) -> list[tuple[int, str, str, str]]:
    lines = _clean_lines(text, ("//",))
    found: list[tuple[int, str, str, str]] = []
    for index, line in enumerate(lines, 1):
        if not line.strip():
            continue
        if _NODE_PROTO.search(line):
            found.append((index, "prototype_pollution", "node.proto.write", _clip(line)))
        if _NODE_MERGE.search(line) and _NODE_SOURCE.search(line):
            found.append((index, "prototype_pollution", "node.proto.merge", _clip(line)))
        if _NODE_SHELL.search(line) and _NODE_SOURCE.search(line):
            found.append((index, "command_injection", "node.cmdi.exec", _clip(line)))
    return found


SCANNERS = {"java": _scan_java, "php": _scan_php, "node": _scan_node}


# ---------------------------------------------------------------------------
# 对外 API
# ---------------------------------------------------------------------------
def detect_language(path: str | Path) -> str | None:
    return LANGUAGE_BY_EXT.get(Path(path).suffix.lower())


def audit_text(
    text: str, language: str, *, filename: str = "<memory>"
) -> list[Hit]:
    scanner = SCANNERS.get(language)
    if scanner is None:
        return []
    hits: list[Hit] = []
    seen: set[tuple[int, str]] = set()
    for line, vuln_type, rule, evidence in scanner(text):
        key = (line, vuln_type)
        if key in seen:
            continue
        seen.add(key)
        hits.append(
            Hit(
                file=filename,
                line=line,
                type=vuln_type,
                severity=SEVERITY.get(vuln_type, "medium"),
                evidence=evidence,
                rule=rule,
                language=language,
            )
        )
    return hits


def audit_file(
    path: str | Path, *, root: str | Path | None = None, language: str | None = None
) -> list[Hit]:
    file_path = Path(path)
    lang = language or detect_language(file_path)
    if lang is None:
        return []
    try:
        if file_path.stat().st_size > MAX_FILE_BYTES:
            return []
        text = file_path.read_text("utf-8", errors="replace")
    except OSError:
        return []
    base = Path(root) if root is not None else None
    try:
        display = file_path.relative_to(base).as_posix() if base else file_path.as_posix()
    except ValueError:
        display = file_path.as_posix()
    return audit_text(text, lang, filename=display)


def audit_project(root: str | Path) -> dict:
    base = Path(root)
    hits: list[Hit] = []
    files = 0
    errors: list[str] = []
    for path in sorted(base.rglob("*")):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        language = detect_language(path)
        if language is None:
            continue
        files += 1
        try:
            hits.extend(audit_file(path, root=base, language=language))
        except Exception as exc:  # noqa: BLE001 - 单文件失败不该中断整目录
            errors.append(f"{path.as_posix()}: {type(exc).__name__}: {exc}")
    by_type: dict[str, int] = {}
    by_language: dict[str, int] = {}
    for hit in hits:
        by_type[hit.type] = by_type.get(hit.type, 0) + 1
        by_language[hit.language] = by_language.get(hit.language, 0) + 1
    return {
        "root": base.as_posix(),
        "files": files,
        "hits": [hit.as_dict() for hit in hits],
        "by_type": by_type,
        "by_language": by_language,
        "errors": errors,
    }


def load_expected(root: str | Path) -> dict:
    path = Path(root) / "expected.json"
    if not path.is_file():
        return {"expected": []}
    return json.loads(path.read_text("utf-8"))


def match_expected(hits: Iterable[dict], expected: Iterable[dict]) -> dict:
    """expected 里的每条 (file, line, type) 是否被命中；返回覆盖率与缺口。"""
    index = {
        (str(hit.get("file")), int(hit.get("line", 0)), str(hit.get("type")))
        for hit in hits
    }
    matched: list[dict] = []
    missing: list[dict] = []
    rows = list(expected or [])
    for entry in rows:
        key = (str(entry.get("file")), int(entry.get("line", 0)), str(entry.get("type")))
        (matched if key in index else missing).append(entry)
    coverage = (len(matched) / len(rows)) if rows else 1.0
    return {
        "expected": len(rows),
        "matched": matched,
        "missing": missing,
        "coverage": round(coverage, 4),
        "ok": len(missing) == 0,
    }
