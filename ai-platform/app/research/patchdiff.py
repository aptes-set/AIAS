"""Patch-diff vulnerability mining (CVE-less 1day / nday discovery).

Given a unified diff (or two source trees), find hunks where a security control
was **added** -- that implies the pre-patch code was exploitable.  This is how
unknown-vulnerability research works when no CVE/advisory exists yet: the patch
itself is the disclosure.

Output is a ranked list of *hypotheses*, each with the removed (vulnerable)
snippet, the added (fixed) snippet, the inferred CWE and a concrete pre-patch
probe idea.  It does not claim the target is vulnerable -- it tells the operator
exactly what to test against the older build.
"""
from __future__ import annotations

import difflib
import os
import re
from dataclasses import dataclass, field, asdict
from typing import Any, Iterable

# (name, regex, cwe, severity, direction)
DANGER_SIGNALS: list[tuple[str, re.Pattern, str, str]] = [
    ("sql_concat", re.compile(r"(SELECT|INSERT|UPDATE|DELETE)\b[^\n]*(?:\+|%|\$\{|\.format\()", re.I), "CWE-89", "critical"),
    ("command", re.compile(r"\b(os\.system|os\.popen|subprocess\.\w+|Runtime\.getRuntime\(\)\.exec|ProcessBuilder|child_process\.\w+)\b"), "CWE-78", "critical"),
    ("deserialization", re.compile(r"\b(pickle\.loads?|yaml\.load|marshal\.loads|ObjectInputStream|unserialize)\b"), "CWE-502", "critical"),
    ("path", re.compile(r"\b(open|readFile|readFileSync|send_file|sendFile|FileInputStream|File\()\s*\("), "CWE-22", "high"),
    ("ssrf", re.compile(r"\b(requests\.(get|post|request)|httpx\.(get|post)|urlopen|fetch|axios\.\w+)\s*\("), "CWE-918", "high"),
    ("xss", re.compile(r"(innerHTML\s*=|v-html|render_template_string|Markup\(|document\.write)"), "CWE-79", "high"),
    ("weak_crypto", re.compile(r"\b(md5|sha1|DES|ECB|Random\(\)|Math\.random)\b", re.I), "CWE-327", "medium"),
    ("dynamic_code", re.compile(r"\b(eval|exec|new Function|vm\.runIn(?:New|This)Context)\s*\("), "CWE-95", "critical"),
    ("open_redirect", re.compile(r"\b(redirect|Location:)\s*[\(:]"), "CWE-601", "medium"),
    ("hardcoded_secret", re.compile(r"(password|secret|api[_-]?key|token)\s*[:=]\s*['\"][^'\"]{8,}", re.I), "CWE-798", "critical"),
]

GUARD_SIGNALS: list[tuple[str, re.Pattern, str]] = [
    ("authz_check", re.compile(r"\b(if\s+not\s+(user|session|auth)|has_permission|is_admin|is_staff|authorize|"
                               r"check_permission|@PreAuthorize|@Secured|require_role|require_login|"
                               r"login_required|current_user)\b"), "CWE-862"),
    ("bounds_check", re.compile(r"\b(max|min|len\s*\(|size|length|clamp|bound|limit)\b[^\n]*(<|>|<=|>=|==)"), "CWE-20"),
    ("sanitize", re.compile(r"\b(escape|sanitize|htmlspecialchars|encodeURIComponent|quote|clean|"
                            r"basename|realpath|normpath|secure_filename|parameterized|prepare)\b"), "CWE-79"),
    ("validation", re.compile(r"\b(validate|is_valid|isdigit|isdecimal|isnumeric|isalnum|"
                              r"re\.(match|fullmatch|compile)|allowlist|whitelist|"
                              r"in\s+\(|startswith|endswith|isinstance)\b"), "CWE-20"),
    ("size_limit", re.compile(r"\b(max_|maxLength|max_size|MAX_|len\s*\([^)]*\)\s*[<>]|"
                              r"Content-Length|request\.content_length)\b"), "CWE-400"),
    ("safe_deser", re.compile(r"\b(safe_load|SafeLoader|allow_pickle\s*=\s*False|ObjectInputFilter)\b"), "CWE-502"),
    ("param_sql", re.compile(r"(execute|query)\s*\([^)]*\?|prepareStatement|:(\w+)|%\(", re.I), "CWE-89"),
]

CWE_TITLE = {
    "CWE-20": "输入校验不足", "CWE-22": "路径穿越", "CWE-78": "命令注入",
    "CWE-79": "XSS", "CWE-89": "SQL 注入", "CWE-327": "弱密码学",
    "CWE-400": "资源耗尽", "CWE-502": "不安全反序列化", "CWE-601": "开放重定向",
    "CWE-798": "硬编码凭据", "CWE-862": "缺失授权检查", "CWE-918": "SSRF",
}

PROBE_HINTS = {
    "CWE-89": "对旧版本原参数注入 ' OR 1=1-- 与布尔/时间盲注对照，观察错误/长度/延时差异",
    "CWE-78": "在旧版本参数中注入 ;id 或 $(id)（只读命令），对比命令回显/延时",
    "CWE-22": "对旧版本参数使用 ../../ 与绝对路径读取已知文件，比较内容特征",
    "CWE-918": "让旧版本参数指向受控回连地址/内网元数据地址，观察服务端请求",
    "CWE-79": "在旧版本参数注入唯一标记 <svg/onload=...>，检查未转义反射",
    "CWE-502": "向旧版本提交序列化载荷（安全探测用无害对象），观察反序列化错误/回连",
    "CWE-601": "让旧版本跳转参数指向外部域，检查 302 Location",
    "CWE-862": "用低权限/匿名会话访问补丁新增校验的接口，比较旧版本是否放行",
    "CWE-327": "离线验证旧版本摘要/随机数是否可预测或碰撞",
    "CWE-798": "检查旧版本产物/镜像中是否残留该凭据",
}


@dataclass
class Candidate:
    file: str
    cwe: str
    severity: str
    confidence: int
    kind: str                    # fixed_vuln | introduced_risk | removed_guard | hardening
    old_code: list[str] = field(default_factory=list)
    new_code: list[str] = field(default_factory=list)
    signals: list[str] = field(default_factory=list)
    rationale: str = ""
    probe: str = ""
    old_start: int = 0
    new_start: int = 0

    def to_dict(self) -> dict:
        return asdict(self)


def _hits(lines: Iterable[str], table) -> list[tuple[str, str, str]]:
    out: list[tuple[str, str, str]] = []
    for line in lines:
        for item in table:
            name, rx = item[0], item[1]
            if rx.search(line):
                cwe = item[2]
                sev = item[3] if len(item) > 3 else "medium"
                out.append((name, cwe, sev))
    return out


def _uniq(seq):
    seen, out = set(), []
    for x in seq:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out


def _severity_max(sevs: Iterable[str]) -> str:
    order = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    return sorted(set(sevs), key=lambda s: order.get(s, 9))[0] if sevs else "medium"


def analyze_diff(diff_text: str, *, message: str = "") -> dict[str, Any]:
    """Analyse a unified diff and return ranked vulnerability hypotheses."""
    files: dict[str, list[dict]] = {}
    cur_file = ""
    cur: dict | None = None
    old_line = new_line = 0

    for raw in diff_text.splitlines():
        if raw.startswith("+++ b/"):
            cur_file = raw[6:].strip()
            files.setdefault(cur_file, [])
            cur = None
            continue
        if raw.startswith("+++ "):
            cur_file = raw[4:].strip()
            files.setdefault(cur_file, [])
            cur = None
            continue
        if raw.startswith("@@"):
            m = re.search(r"-(\d+)(?:,\d+)? \+(\d+)(?:,\d+)?", raw)
            old_line = int(m.group(1)) if m else 0
            new_line = int(m.group(2)) if m else 0
            cur = {"old_start": old_line, "new_start": new_line, "removed": [], "added": []}
            files.setdefault(cur_file or "(unknown)", []).append(cur)
            continue
        if cur is None:
            continue
        if raw.startswith("-") and not raw.startswith("---"):
            cur["removed"].append(raw[1:])
            old_line += 1
        elif raw.startswith("+") and not raw.startswith("+++"):
            cur["added"].append(raw[1:])
            new_line += 1
        else:
            old_line += 1
            new_line += 1

    candidates: list[Candidate] = []
    for file, hunks in files.items():
        for h in hunks:
            removed = [ln for ln in h["removed"] if ln.strip()]
            added = [ln for ln in h["added"] if ln.strip()]
            if not removed and not added:
                continue
            r_danger = _hits(removed, DANGER_SIGNALS)
            a_danger = _hits(added, DANGER_SIGNALS)
            a_guard = _hits(added, GUARD_SIGNALS)
            r_guard = _hits(removed, GUARD_SIGNALS)

            if r_danger and a_guard:
                for danger, cwe, sev in _uniq(r_danger):
                    candidates.append(Candidate(
                        file=file, cwe=cwe, severity=sev, confidence=82,
                        kind="fixed_vuln",
                        old_code=removed[:12], new_code=added[:12],
                        signals=[f"removed:{danger}", *[f"added:{g[0]}" for g in _uniq(a_guard)]],
                        rationale=(f"补丁删除了一段 {CWE_TITLE.get(cwe, cwe)} 相关代码（{danger}），"
                                   f"并新增了 {', '.join(sorted({g[0] for g in a_guard}))} 防护，"
                                   f"强烈提示旧版本可利用。"),
                        probe=PROBE_HINTS.get(cwe, "对旧版本该入口做差异化探测"),
                        old_start=h["old_start"], new_start=h["new_start"],
                    ))
            if a_danger and not r_danger:
                for danger, cwe, sev in _uniq(a_danger):
                    candidates.append(Candidate(
                        file=file, cwe=cwe, severity=sev, confidence=70,
                        kind="introduced_risk",
                        old_code=removed[:8], new_code=added[:12],
                        signals=[f"added:{danger}"],
                        rationale=f"补丁新引入了 {CWE_TITLE.get(cwe, cwe)} 风险模式（{danger}），需要人工复核。",
                        probe="审查新增代码的输入来源与信任边界",
                        old_start=h["old_start"], new_start=h["new_start"],
                    ))
            if a_guard and not a_danger and not r_danger:
                for guard, cwe, _ in _uniq(a_guard):
                    candidates.append(Candidate(
                        file=file, cwe=cwe, severity="medium", confidence=48,
                        kind="hardening",
                        old_code=removed[:8], new_code=added[:12],
                        signals=[f"added:{guard}"],
                        rationale=(f"补丁新增 {guard} 防护，未发现明显危险代码删除；"
                                   f"可能是静默修复，需对比旧版本行为。"),
                        probe=PROBE_HINTS.get(cwe, "对比新旧版本在边界输入下的行为"),
                        old_start=h["old_start"], new_start=h["new_start"],
                    ))
            if r_guard and not a_guard and not a_danger:
                for guard, cwe, _ in _uniq(r_guard):
                    candidates.append(Candidate(
                        file=file, cwe=cwe, severity="high", confidence=68,
                        kind="removed_guard",
                        old_code=removed[:12], new_code=added[:8],
                        signals=[f"removed:{guard}"],
                        rationale=f"补丁移除了 {guard} 防护且未新增替代检查，可能造成回归。",
                        probe=PROBE_HINTS.get(cwe, "验证被移除防护对应的攻击面是否重新暴露"),
                        old_start=h["old_start"], new_start=h["new_start"],
                    ))

    # merge same file+cwe+kind duplicates
    merged: dict[tuple, Candidate] = {}
    for c in candidates:
        key = (c.file, c.cwe, c.kind)
        if key in merged:
            m = merged[key]
            m.confidence = max(m.confidence, c.confidence)
            m.old_code = _uniq(m.old_code + c.old_code)[:16]
            m.new_code = _uniq(m.new_code + c.new_code)[:16]
            m.signals = _uniq(m.signals + c.signals)
        else:
            merged[key] = c
    result = list(merged.values())
    result.sort(key=lambda c: (-c.confidence, c.file))

    cve_refs = re.findall(r"CVE-\d{4}-\d{4,7}", message, re.I)
    return {
        "candidates": [c.to_dict() for c in result],
        "summary": {
            "files": len(files),
            "hunks": sum(len(v) for v in files.values()),
            "candidates": len(result),
            "fixed_vuln": sum(1 for c in result if c.kind == "fixed_vuln"),
            "introduced_risk": sum(1 for c in result if c.kind == "introduced_risk"),
            "cve_refs": sorted({x.upper() for x in cve_refs}),
            "by_severity": {s: sum(1 for c in result if c.severity == s)
                            for s in ("critical", "high", "medium")},
        },
        "method": "patch-diff: 删除危险模式 + 新增防护 ≈ 旧版本可利用（1day/nday）",
    }


_TREE_EXT = {".py", ".js", ".ts", ".java", ".go", ".php", ".rb", ".vue", ".jsp", ".xml", ".yml", ".yaml"}
_SKIP = {"node_modules", ".git", "__pycache__", "target", "dist", ".venv", "venv", "tests", "test"}


def analyze_trees(old_root: str, new_root: str, *, max_files: int = 400) -> dict[str, Any]:
    """Diff two source trees and mine security-relevant changes."""
    old_root, new_root = os.path.abspath(old_root), os.path.abspath(new_root)
    if not (os.path.isdir(old_root) and os.path.isdir(new_root)):
        return {"error": "old_root/new_root must be directories", "candidates": [], "summary": {}}

    diff_chunks: list[str] = []
    compared = 0
    for dirpath, dirnames, filenames in os.walk(new_root):
        dirnames[:] = [d for d in dirnames if d not in _SKIP]
        for name in filenames:
            if os.path.splitext(name)[1].lower() not in _TREE_EXT:
                continue
            new_path = os.path.join(dirpath, name)
            rel = os.path.relpath(new_path, new_root)
            old_path = os.path.join(old_root, rel)
            if not os.path.isfile(old_path):
                continue
            try:
                old_lines = open(old_path, encoding="utf-8", errors="replace").read().splitlines(True)
                new_lines = open(new_path, encoding="utf-8", errors="replace").read().splitlines(True)
            except OSError:
                continue
            if old_lines == new_lines:
                continue
            compared += 1
            diff_chunks.extend(difflib.unified_diff(
                old_lines, new_lines, fromfile=f"a/{rel}", tofile=f"b/{rel}", n=3))
            if compared >= max_files:
                break
        if compared >= max_files:
            break

    result = analyze_diff("".join(diff_chunks))
    result["summary"]["files_compared"] = compared
    result["summary"]["tree_changed"] = compared
    return result
