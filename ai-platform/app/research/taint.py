"""Static source-to-sink taint analysis for JavaScript/TypeScript and Python.

This is a *lightweight, dependency-free* analyser built for triage, not a sound
whole-program analyser.  It deliberately favours explainability:

* every flow records the assignment chain (``trace``) that carried the taint;
* sanitizers downgrade instead of silently dropping a flow (so a reviewer can
  see "tainted but sanitized" and judge the sanitizer);
* SQL sinks understand placeholders: ``query("... ?", [id])`` is safe while
  ``query("..." + id)`` is a finding.

Known limits (tracked in docs/00-DEFECTS.md as capability gaps): no inter-procedural
analysis, no alias/field sensitivity, no path feasibility.  It is the static
half of the research loop; the dynamic oracle in ``oracle.py`` confirms.
"""
from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field, asdict
from typing import Any

# ---------------------------------------------------------------------------
# Shared vocabulary
# ---------------------------------------------------------------------------
SOURCE_LABELS = {
    "request.query": "HTTP query",
    "req.query": "HTTP query",
    "request.body": "HTTP body",
    "req.body": "HTTP body",
    "request.params": "HTTP path param",
    "req.params": "HTTP path param",
    "request.headers": "HTTP header",
    "req.headers": "HTTP header",
    "request.cookies": "HTTP cookie",
    "req.cookies": "HTTP cookie",
    "request.files": "uploaded file",
    "req.files": "uploaded file",
    "location.search": "browser URL",
    "location.hash": "browser URL",
    "location.href": "browser URL",
    "document.url": "browser URL",
    "document.referrer": "browser referrer",
    "window.name": "window name",
    "event.data": "postMessage",
    "request.args": "HTTP query",
    "request.form": "HTTP form",
    "request.json": "HTTP JSON",
    "request.values": "HTTP param",
    "request.data": "HTTP body",
}

JS_SANITIZERS = (
    "parseInt", "parseFloat", "Number(", "Math.", "encodeURIComponent", "encodeURI",
    "escapeHtml", "escapeHTML", "sanitizeHtml", "DOMPurify", "sanitize(", "validator.",
    "path.basename", "basename(", "isInt", "isUUID", "z.number", "z.string", "Joi.",
    "typeof ", "instanceof ",
)

JS_SINKS: list[tuple[re.Pattern, str, str, str, str]] = [
    (re.compile(r"\beval\s*\("), "eval", "CWE-95", "critical", "dynamic_code"),
    (re.compile(r"\bnew\s+Function\s*\("), "new Function", "CWE-95", "critical", "dynamic_code"),
    (re.compile(r"\b(?:child_process\.)?(exec|execSync|spawn|spawnSync|execFile|execFileSync)\s*\("),
     "child_process", "CWE-78", "critical", "command"),
    (re.compile(r"\b(?:db|conn|connection|pool|client|knex|sequelize|prisma)\.(query|execute|raw|"
                r"\$queryRawUnsafe|\$executeRawUnsafe)\s*\("),
     "db.query", "CWE-89", "critical", "sql"),
    (re.compile(r"\b(?:fs|fsPromises)\.(readFile|readFileSync|createReadStream|writeFile|"
                r"writeFileSync|appendFile|unlink|unlinkSync|rm|rmdir)\s*\("),
     "fs", "CWE-22", "high", "file"),
    (re.compile(r"\bres\.(sendFile|download|redirect)\s*\("), "res", "CWE-22", "high", "file"),
    (re.compile(r"\b(?:fetch|axios(?:\.\w+)?|request|http\.get|https\.get|got)\s*\("),
     "http-client", "CWE-918", "high", "ssrf"),
    (re.compile(r"\.innerHTML\s*=|document\.write\s*\(|insertAdjacentHTML\s*\("),
     "dom", "CWE-79", "high", "xss"),
    (re.compile(r"\bvm\.runIn(?:New|This)Context\s*\("), "vm", "CWE-95", "critical", "dynamic_code"),
    (re.compile(r"\b(?:require|import)\s*\(\s*[^'\"`]"), "require", "CWE-94", "high", "dynamic_code"),
    (re.compile(r"\b(?:unserialize|deserialize|nodeSerialize\.unserialize)\s*\("),
     "deserialize", "CWE-502", "high", "deserialize"),
    (re.compile(r"\b(?:setTimeout|setInterval)\s*\(\s*[`'\"][^`'\"]*[`'\"]?\s*\+"),
     "timer-string", "CWE-95", "medium", "dynamic_code"),
]

PY_SANITIZERS = {
    "int", "float", "bool", "escape", "quote", "quote_plus", "secure_filename",
    "basename", "realpath", "normpath", "html.escape", "markupsafe.escape",
    "uuid.UUID", "validate", "is_safe_url", "safe_join",
}

PY_SINKS: dict[str, tuple[str, str, str]] = {
    "os.system": ("CWE-78", "critical", "command"),
    "os.popen": ("CWE-78", "critical", "command"),
    "subprocess.run": ("CWE-78", "critical", "command"),
    "subprocess.call": ("CWE-78", "critical", "command"),
    "subprocess.Popen": ("CWE-78", "critical", "command"),
    "subprocess.check_output": ("CWE-78", "critical", "command"),
    "subprocess.check_call": ("CWE-78", "critical", "command"),
    "eval": ("CWE-95", "critical", "dynamic_code"),
    "exec": ("CWE-95", "critical", "dynamic_code"),
    "compile": ("CWE-95", "high", "dynamic_code"),
    "pickle.loads": ("CWE-502", "critical", "deserialize"),
    "pickle.load": ("CWE-502", "critical", "deserialize"),
    "yaml.load": ("CWE-502", "high", "deserialize"),
    "marshal.loads": ("CWE-502", "high", "deserialize"),
    "cursor.execute": ("CWE-89", "critical", "sql"),
    "cursor.executemany": ("CWE-89", "critical", "sql"),
    "db.execute": ("CWE-89", "critical", "sql"),
    "session.execute": ("CWE-89", "critical", "sql"),
    "connection.execute": ("CWE-89", "critical", "sql"),
    "text": ("CWE-89", "high", "sql"),
    "open": ("CWE-22", "high", "file"),
    "send_file": ("CWE-22", "high", "file"),
    "send_from_directory": ("CWE-22", "high", "file"),
    "FileResponse": ("CWE-22", "high", "file"),
    "requests.get": ("CWE-918", "high", "ssrf"),
    "requests.post": ("CWE-918", "high", "ssrf"),
    "requests.request": ("CWE-918", "high", "ssrf"),
    "httpx.get": ("CWE-918", "high", "ssrf"),
    "httpx.post": ("CWE-918", "high", "ssrf"),
    "urllib.request.urlopen": ("CWE-918", "high", "ssrf"),
    "render_template_string": ("CWE-1336", "critical", "ssti"),
    "redirect": ("CWE-601", "medium", "redirect"),
}

PY_SOURCE_ATTRS = (
    "args", "form", "json", "values", "data", "headers", "cookies", "files",
    "query_params", "body", "path_params", "GET", "POST", "COOKIES", "META",
)
TAINTED_PARAM_NAMES = re.compile(
    r"^(id|uid|q|query|search|keyword|url|uri|path|file|filename|name|target|"
    r"cmd|command|template|tpl|data|payload|next|redirect|host|ip|port)$", re.I)


@dataclass
class Flow:
    sink: str
    cwe: str
    severity: str
    kind: str
    line: int
    code: str
    sources: list[str] = field(default_factory=list)
    trace: list[str] = field(default_factory=list)
    sanitized: bool = False
    confidence: int = 70
    rationale: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def _severity_rank(sev: str) -> int:
    return {"critical": 0, "high": 1, "medium": 2, "low": 3}.get(sev, 9)


def _finalise(flows: list[Flow], *, language: str, filename: str) -> dict:
    # de-duplicate by (sink, line, code)
    seen, unique = set(), []
    for f in flows:
        key = (f.sink, f.line, f.code.strip()[:120])
        if key in seen:
            continue
        seen.add(key)
        f.confidence = 55 if f.sanitized else f.confidence
        unique.append(f)
    unique.sort(key=lambda f: (_severity_rank(f.severity), f.line))
    by_sev: dict[str, int] = {}
    by_cwe: dict[str, int] = {}
    for f in unique:
        by_sev[f.severity] = by_sev.get(f.severity, 0) + 1
        by_cwe[f.cwe] = by_cwe.get(f.cwe, 0) + 1
    return {
        "language": language,
        "file": filename,
        "flows": [f.to_dict() for f in unique],
        "summary": {
            "flows": len(unique),
            "unsanitized": sum(1 for f in unique if not f.sanitized),
            "by_severity": by_sev,
            "by_cwe": by_cwe,
        },
        "limits": [
            "过程内分析：跨函数/跨文件的数据流不追踪",
            "不做路径可行性判定，sanitized=true 的流需人工复核消毒器是否正确",
        ],
    }


# ---------------------------------------------------------------------------
# JavaScript
# ---------------------------------------------------------------------------
def _split_js_args(text: str) -> list[str]:
    """Split a call argument list on top-level commas."""
    args, buf = [], []
    depth = 0
    quote: str | None = None
    i = 0
    while i < len(text):
        c = text[i]
        if quote:
            buf.append(c)
            if c == "\\" and i + 1 < len(text):
                buf.append(text[i + 1])
                i += 2
                continue
            if c == quote:
                quote = None
        elif c in "'\"`":
            quote = c
            buf.append(c)
        elif c in "([{":
            depth += 1
            buf.append(c)
        elif c in ")]}":
            depth -= 1
            buf.append(c)
        elif c == "," and depth == 0:
            args.append("".join(buf).strip())
            buf = []
        else:
            buf.append(c)
        i += 1
    if buf:
        args.append("".join(buf).strip())
    return args


def _iter_js_statements(code: str):
    """Yield (statement_text, start_line) ignoring strings/comments."""
    buf: list[str] = []
    line = 1
    stmt_line = 1
    depth = 0
    quote: str | None = None
    i, n = 0, len(code)
    in_line_comment = in_block_comment = False

    def flush():
        nonlocal buf, stmt_line
        text = "".join(buf).strip()
        y = (text, stmt_line)
        buf = []
        stmt_line = line
        return y

    while i < n:
        c = code[i]
        nxt = code[i + 1] if i + 1 < n else ""
        if in_line_comment:
            if c == "\n":
                in_line_comment = False
                out = flush()
                if out[0]:
                    yield out
            i += 1
            continue
        if in_block_comment:
            if c == "*" and nxt == "/":
                in_block_comment = False
                i += 2
                continue
            if c == "\n":
                line += 1
            i += 1
            continue
        if quote:
            buf.append(c)
            if c == "\\" and i + 1 < n:
                buf.append(code[i + 1])
                i += 2
                continue
            if c == quote:
                quote = None
            elif c == "\n":
                line += 1
            i += 1
            continue

        if c in "'\"`":
            quote = c
            buf.append(c)
            i += 1
            continue
        if c == "/" and nxt == "/":
            in_line_comment = True
            i += 2
            continue
        if c == "/" and nxt == "*":
            in_block_comment = True
            i += 2
            continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth = max(0, depth - 1)
        if c == "\n":
            line += 1
            if depth == 0:
                out = flush()
                if out[0]:
                    yield out
                i += 1
                continue
        if c == ";":
            out = flush()
            if out[0]:
                yield out
            i += 1
            continue
        buf.append(c)
        if buf and c not in " \t":
            # keep start line at first meaningful char
            pass
        i += 1
    out = flush()
    if out[0]:
        yield out


def _js_sources(text: str) -> list[str]:
    found: list[str] = []
    low = text.lower()
    for token, label in SOURCE_LABELS.items():
        if token in low:
            found.append(token)
    return found


def _has_js_sanitizer(text: str) -> bool:
    return any(s in text for s in JS_SANITIZERS)


_QUOTED_RE = re.compile(r"""(['"])(?:\\.|(?!\1).)*\1""", re.S)


def _mask_js_strings(stmt: str) -> str:
    """Blank out single/double-quoted literals before looking for assignments.

    Prevents a SQL literal such as ``"... WHERE id = ?"`` from being parsed as
    an assignment ``id = ...``.  Template literals are kept because ``${x}``
    inside them is a real taint propagator.
    """
    return _QUOTED_RE.sub(lambda m: m.group(1) + m.group(1), stmt)


def _js_assignments(stmt: str) -> list[tuple[str, str]]:
    """Return [(lhs_var, rhs_text)] for simple and destructured assignments."""
    out: list[tuple[str, str]] = []
    stmt = _mask_js_strings(stmt)
    m = re.search(r"(?:const|let|var)\s*\{([^}]+)\}\s*=\s*(.+)$", stmt, re.S)
    if m:
        rhs = m.group(2)
        for part in m.group(1).split(","):
            name = part.split(":")[-1].strip().split("=")[0].strip()
            if re.fullmatch(r"[A-Za-z_$][\w$]*", name):
                out.append((name, rhs))
        return out
    m = re.search(r"(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=(?![=>])\s*(.+)$", stmt, re.S)
    if m:
        return [(m.group(1), m.group(2))]
    m = re.search(r"(?:^|[;{}\n])\s*([A-Za-z_$][\w$]*)\s*(\+=|=(?![=>]))\s*(.+)$", stmt, re.S)
    if m:
        if m.group(2) == "+=":
            return [(m.group(1), m.group(1) + " + " + m.group(3))]
        return [(m.group(1), m.group(3))]
    return out


def _js_sink_hits(stmt: str):
    for pattern, name, cwe, sev, kind in JS_SINKS:
        for m in pattern.finditer(stmt):
            # locate the argument list that follows the match
            open_idx = stmt.find("(", m.end() - 1)
            if open_idx < 0:
                args_text = ""
            else:
                depth, j = 0, open_idx
                while j < len(stmt):
                    if stmt[j] == "(":
                        depth += 1
                    elif stmt[j] == ")":
                        depth -= 1
                        if depth == 0:
                            break
                    j += 1
                args_text = stmt[open_idx + 1:j]
            yield name, cwe, sev, kind, args_text


def analyze_js(code: str, filename: str = "") -> dict[str, Any]:
    flows: list[Flow] = []
    env: dict[str, dict] = {}
    route_rx = re.compile(r"\b(?:app|router|server|api)\s*\.\s*(?:get|post|put|patch|delete|all|use)\s*\(")

    for stmt, line in _iter_js_statements(code):
        if not stmt:
            continue
        # new route handler -> reset flow environment (scope approximation)
        if route_rx.search(stmt):
            env = {}

        # propagate assignments
        for var, rhs in _js_assignments(stmt):
            src = _js_sources(rhs)
            inherited: set[str] = set()
            for name, taint in env.items():
                if re.search(rf"\b{re.escape(name)}\b", rhs):
                    inherited |= taint["sources"]
            if src or inherited:
                env[var] = {
                    "sources": sorted(set(src) | inherited),
                    "sanitized": _has_js_sanitizer(rhs),
                    "line": line,
                    "trace": stmt[:200],
                }

        # direct sink without assignment
        for name, cwe, sev, kind, args_text in _js_sink_hits(stmt):
            direct = _js_sources(args_text)
            tainted_vars = [v for v in env if re.search(rf"\b{re.escape(v)}\b", args_text)]
            if not direct and not tainted_vars:
                continue

            # parameterised SQL is safe only if taint is confined to bind args
            if kind == "sql" and tainted_vars:
                args = _split_js_args(args_text)
                first = _mask_js_strings(args[0]) if args else ""
                if not _js_sources(args[0] if args else "") and not any(
                        re.search(rf"\b{re.escape(v)}\b", first) for v in tainted_vars):
                    if len(args) > 1 and ("?" in args[0] or "$1" in args[0] or ":" in args[0]):
                        continue

            # XSS only matters when taint reaches an HTML sink; keep but mark
            sources = set(direct)
            trace: list[str] = []
            for v in tainted_vars:
                sources |= set(env[v]["sources"])
                trace.append(v)
            if not sources and direct:
                sources = set(direct)
            sanitized = _has_js_sanitizer(args_text) or (
                bool(tainted_vars) and all(env[v]["sanitized"] for v in tainted_vars))
            flows.append(Flow(
                sink=name, cwe=cwe, severity=sev, kind=kind, line=line,
                code=stmt[:300], sources=sorted(sources), trace=trace,
                sanitized=sanitized,
                confidence=78 if not sanitized else 45,
                rationale=f"{name} 接收未受信输入" + ("（存在消毒器，需复核）" if sanitized else ""),
            ))

    return _finalise(flows, language="javascript", filename=filename)


# ---------------------------------------------------------------------------
# Python
# ---------------------------------------------------------------------------
def _py_call_name(node: ast.Call) -> str:
    parts: list[str] = []
    cur = node.func
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        parts.append(cur.id)
    elif isinstance(cur, ast.Call):
        inner = _py_call_name(cur)
        if inner:
            parts.append(inner)
    return ".".join(reversed(parts))


def _py_is_source(node: ast.AST) -> list[str]:
    """Return source labels if node reads request-controlled data."""
    labels: list[str] = []
    for n in ast.walk(node):
        if isinstance(n, ast.Attribute):
            root = n
            while isinstance(root, ast.Attribute):
                root = root.value
            if isinstance(root, ast.Name) and root.id in ("request", "req", "flask_request"):
                if n.attr in PY_SOURCE_ATTRS:
                    labels.append(f"request.{n.attr}")
            if isinstance(root, ast.Name) and root.id in ("location", "document", "window"):
                labels.append(f"{root.id}.{n.attr}")
        if isinstance(n, ast.Subscript) and isinstance(n.value, ast.Attribute):
            if n.value.attr in PY_SOURCE_ATTRS:
                labels.append(f"request.{n.value.attr}")
    return sorted(set(labels))


def _py_uses_taint(node: ast.AST, env: dict[str, dict]) -> tuple[set[str], list[str]]:
    sources: set[str] = set()
    names: list[str] = []
    for n in ast.walk(node):
        if isinstance(n, ast.Name) and n.id in env:
            sources |= set(env[n.id]["sources"])
            names.append(n.id)
    return sources, names


def _py_sanitized(node: ast.AST) -> bool:
    for n in ast.walk(node):
        if isinstance(n, ast.Call) and _py_call_name(n) in PY_SANITIZERS:
            return True
    return False


def analyze_python(code: str, filename: str = "") -> dict[str, Any]:
    flows: list[Flow] = []
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return {
            "language": "python", "file": filename, "flows": [],
            "summary": {"flows": 0, "unsanitized": 0, "by_severity": {}, "by_cwe": {}},
            "error": f"SyntaxError: {e.msg} at line {e.lineno}",
        }

    class Visitor(ast.NodeVisitor):
        def __init__(self):
            self.env: dict[str, dict] = {}
            self.depth = 0

        def visit_FunctionDef(self, node):
            self._func(node)

        def visit_AsyncFunctionDef(self, node):
            self._func(node)

        def _func(self, node):
            saved = self.env
            self.env = {}
            # FastAPI/Flask handler params are attacker-influenced by convention
            args = [a.arg for a in node.args.args if a.arg not in ("self", "cls", "request", "db", "session")]
            for name in args:
                if TAINTED_PARAM_NAMES.match(name):
                    self.env[name] = {"sources": [f"param:{name}"], "sanitized": False,
                                      "line": node.lineno, "trace": f"def {node.name}({name})"}
            for stmt in node.body:
                self.visit(stmt)
            self.env = saved

        def visit_Assign(self, node):
            src = _py_is_source(node.value)
            inherited, used = _py_uses_taint(node.value, self.env)
            if src or inherited:
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        self.env[target.id] = {
                            "sources": sorted(set(src) | inherited),
                            "sanitized": _py_sanitized(node.value),
                            "line": node.lineno,
                            "trace": ast.get_source_segment(code, node) or "",
                        }
            self.generic_visit(node)

        def visit_AnnAssign(self, node):
            if node.value is not None:
                src = _py_is_source(node.value)
                inherited, _ = _py_uses_taint(node.value, self.env)
                if (src or inherited) and isinstance(node.target, ast.Name):
                    self.env[node.target.id] = {
                        "sources": sorted(set(src) | inherited),
                        "sanitized": _py_sanitized(node.value),
                        "line": node.lineno,
                        "trace": ast.get_source_segment(code, node) or "",
                    }
            self.generic_visit(node)

        def visit_AugAssign(self, node):
            src = _py_is_source(node.value)
            inherited, _ = _py_uses_taint(node.value, self.env)
            if (src or inherited) and isinstance(node.target, ast.Name):
                self.env[node.target.id] = {
                    "sources": sorted(set(src) | inherited),
                    "sanitized": False,
                    "line": node.lineno,
                    "trace": ast.get_source_segment(code, node) or "",
                }
            self.generic_visit(node)

        def visit_Call(self, node):
            name = _py_call_name(node)
            short = name.split(".")[-1]
            if name not in PY_SINKS and short in PY_SINKS:
                name = short
            entry = PY_SINKS.get(name)
            if entry:
                cwe, sev, kind = entry
                # check all args for taint
                arg_sources: set[str] = set()
                tainted_args: list[int] = []
                for idx, arg in enumerate(node.args):
                    src = _py_is_source(arg)
                    inherited, _ = _py_uses_taint(arg, self.env)
                    if src or inherited:
                        arg_sources |= set(src) | inherited
                        tainted_args.append(idx)
                # kwargs (shell=True, template=...) count too
                for kw in node.keywords:
                    src = _py_is_source(kw.value)
                    inherited, _ = _py_uses_taint(kw.value, self.env)
                    if src or inherited:
                        arg_sources |= set(src) | inherited
                        tainted_args.append(-1)

                if arg_sources:
                    # parameterised SQL: execute("... %s", (x,)) is safe
                    safe_sql = False
                    if kind == "sql" and node.args and 0 not in tainted_args:
                        first = node.args[0]
                        if isinstance(first, ast.Constant) and isinstance(first.value, str) \
                                and len(node.args) > 1:
                            safe_sql = True
                    # subprocess list form without shell=True is not command injection
                    safe_exec = False
                    if kind == "command" and name.startswith("subprocess."):
                        shell = any(k.arg == "shell" and isinstance(k.value, ast.Constant)
                                    and k.value.value is True for k in node.keywords)
                        if not shell and len(node.args) >= 1 and isinstance(node.args[0], (ast.List, ast.Tuple)):
                            safe_exec = True
                    # yaml.safe_load is not the sink
                    if safe_sql or safe_exec:
                        self.generic_visit(node)
                        return

                    trace = []
                    san_flags: list[bool] = []
                    for idx in tainted_args:
                        if idx >= 0 and idx < len(node.args):
                            for n in ast.walk(node.args[idx]):
                                if isinstance(n, ast.Name) and n.id in self.env:
                                    trace.append(self.env[n.id]["trace"])
                                    san_flags.append(bool(self.env[n.id]["sanitized"]))
                    sanitized = _py_sanitized(node) or (bool(san_flags) and all(san_flags))
                    flows.append(Flow(
                        sink=name, cwe=cwe, severity=sev, kind=kind,
                        line=node.lineno,
                        code=(ast.get_source_segment(code, node) or "")[:300],
                        sources=sorted(arg_sources),
                        trace=[t for t in trace if t][:4],
                        sanitized=sanitized,
                        confidence=82 if not sanitized else 45,
                        rationale=f"{name} 接收未受信输入",
                    ))
            self.generic_visit(node)

    Visitor().visit(tree)
    return _finalise(flows, language="python", filename=filename)


def analyze_source(code: str, language: str = "auto", filename: str = "") -> dict[str, Any]:
    """Analyse a snippet, auto-detecting the language when needed."""
    if language in ("auto", "", None):
        py_score = 0
        js_score = 0
        if re.search(r"^\s*(def|class|import|from)\s+\w", code, re.M):
            py_score += 3
        if "request.args" in code or "request.form" in code:
            py_score += 2
        if re.search(r"\b(function|const|let|var)\b|=>", code):
            js_score += 3
        if "req." in code or "document." in code:
            js_score += 2
        language = "python" if py_score > js_score else "javascript"
    if language in ("js", "javascript", "ts", "typescript", "node"):
        return analyze_js(code, filename)
    if language in ("py", "python"):
        return analyze_python(code, filename)
    return {"language": language, "file": filename, "flows": [],
            "summary": {"flows": 0, "unsanitized": 0, "by_severity": {}, "by_cwe": {}},
            "error": f"unsupported language: {language}"}
