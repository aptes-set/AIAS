#!/usr/bin/env python
"""CALL-SITE audit for the AIAS reasoning runtime.

The script is deliberately static and dependency-free.  It builds a Python
call graph from ``ai-platform/app`` and ``ai-platform/tests``, seeds the real
reasoning-runtime entry points, and classifies every public class/function/
method as one of:

    R1  reachable from the worker/reasoner/tool-runtime entry chain
    R2  reachable only from HTTP routes / data pipelines
    R3  reachable only from tests
    R4  no production or test caller found

Dynamic dispatch is handled explicitly.  Registered ToolSpec handlers are
seeded as R1 because ``invoke_tool`` dispatches through the kernel registry;
policy ``check`` implementations are seeded because ``invoke_tool`` calls them
through the policy chain.  FastAPI route handlers and startup dependencies are
seeded as R2.  The generated JSON is the machine-readable evidence used by
``docs/AUDIT-CALLSITE-2026-12-15.md``.

Usage:
    python scripts/audit_callsite.py
    python scripts/audit_callsite.py --print-summary
    python scripts/audit_callsite.py --no-report --json reports/audit-callsite.json

No-side-effect programmatic entry point:
    from audit_callsite import analyze
    result = analyze()          # never writes any report file

By default it writes:
    reports/audit-callsite-2026-12-15.json
    reports/audit-callsite-2026-12-15-symbols.md
    docs/AUDIT-CALLSITE-2026-12-15.md
"""
from __future__ import annotations

import argparse
import ast
import dataclasses
import json
import pathlib
import re
import subprocess
import sys
from collections import Counter, defaultdict, deque
from typing import Any, Iterable, cast

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT = pathlib.Path(__file__).resolve().parents[1]
AI_ROOT = ROOT / "ai-platform"
APP_ROOT = AI_ROOT / "app"
TEST_ROOT = AI_ROOT / "tests"
DEFAULT_JSON = ROOT / "reports" / "audit-callsite-2026-12-15.json"
DEFAULT_REPORT = ROOT / "docs" / "AUDIT-CALLSITE-2026-12-15.md"
DEFAULT_APPENDIX = ROOT / "reports" / "audit-callsite-2026-12-15-symbols.md"
CHECKLIST = ROOT / "docs" / "ARTEX-COVERAGE-CHECKLIST.md"

ROW_NAMES = {
    "A1": "引擎核心", "A2": "任务执行", "A3": "归档恢复", "A4": "人工干预",
    "A5": "资产发现", "A6": "通知", "A7": "LLM 工具", "A8": "旁路会话",
    "A9": "平台其他", "B1": "db", "B2": "agent", "B3": "traffic",
    "B4": "notify", "B5": "intercept", "B6": "selfupdate",
    "B7": "sidequestion", "B8": "mcphttp", "B9": "llmrec", "B10": "llmpool",
    "B11": "evidence", "B12": "report", "B13": "enrich", "B14": "guard",
    "B15": "config", "B16": "web", "B17": "skills",
}

ROUTE_DECORATORS = {
    "get", "post", "put", "patch", "delete", "head", "options",
    "websocket", "api_route", "on_event",
}


@dataclasses.dataclass(frozen=True)
class Ref:
    kind: str          # "node" or "module"
    value: str


@dataclasses.dataclass
class DefNode:
    id: str
    module: str
    qualname: str
    name: str
    kind: str          # class | function | method
    lineno: int
    end_lineno: int
    public: bool
    ast_node: ast.AST
    class_id: str | None = None
    is_test: bool = False

    @property
    def file(self) -> str:
        return MODULES[self.module].rel

    @property
    def file_line(self) -> str:
        return f"{self.file}:{self.lineno}"


@dataclasses.dataclass
class ImportBinding:
    local: str
    module: str
    name: str | None = None
    raw: str = ""

    @property
    def dotted(self) -> str:
        return f"{self.module}.{self.name}" if self.name else self.module


@dataclasses.dataclass
class ModuleInfo:
    name: str
    path: pathlib.Path
    rel: str
    is_package: bool
    tree: ast.Module
    imports: dict[str, ImportBinding] = dataclasses.field(default_factory=dict)
    star_imports: list[str] = dataclasses.field(default_factory=list)
    defs: dict[str, str] = dataclasses.field(default_factory=dict)
    nodes: list[str] = dataclasses.field(default_factory=list)
    is_test: bool = False


@dataclasses.dataclass
class Edge:
    src: str
    dst: str
    line: int
    kind: str = "call"
    note: str = ""


MODULES: dict[str, ModuleInfo] = {}
NODES: dict[str, DefNode] = {}
CLASS_METHODS: dict[str, list[str]] = defaultdict(list)
CLASS_BASES: dict[str, list[str]] = defaultdict(list)
METHODS_BY_NAME: dict[str, list[str]] = defaultdict(list)
MODULE_TOKENS: dict[str, set[str]] = {}
EDGES: list[Edge] = []
EDGE_INDEX: dict[str, list[Edge]] = defaultdict(list)
INCOMING_INDEX: dict[str, list[Edge]] = defaultdict(list)
DYNAMIC_EDGES: list[Edge] = []


def _is_public(name: str) -> bool:
    return not name.startswith("_")


def _module_name(path: pathlib.Path, base: pathlib.Path) -> tuple[str, bool]:
    rel = path.relative_to(base)
    parts = list(rel.with_suffix("").parts)
    is_package = parts[-1] == "__init__"
    if is_package:
        parts = parts[:-1]
    return ".".join(parts), is_package


def _parse_file(path: pathlib.Path, base: pathlib.Path, is_test: bool) -> None:
    rel = path.relative_to(ROOT).as_posix()
    name, is_package = _module_name(path, base)
    try:
        tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
    except Exception as exc:  # pragma: no cover - surfaced in the report
        print(f"WARN parse failed {rel}: {exc}", file=sys.stderr)
        return
    mod = ModuleInfo(name=name, path=path, rel=rel, is_package=is_package,
                     tree=tree, is_test=is_test)
    MODULES[name] = mod

    for item in tree.body:
        if isinstance(item, ast.ClassDef):
            node_id = f"{name}.{item.name}"
            node = DefNode(
                id=node_id, module=name, qualname=item.name, name=item.name,
                kind="class", lineno=item.lineno, end_lineno=item.end_lineno or item.lineno,
                public=_is_public(item.name), ast_node=item, is_test=is_test,
            )
            NODES[node_id] = node
            mod.defs[item.name] = node_id
            mod.nodes.append(node_id)
            for method in item.body:
                if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    method_id = f"{name}.{item.name}.{method.name}"
                    mnode = DefNode(
                        id=method_id, module=name, qualname=f"{item.name}.{method.name}",
                        name=method.name, kind="method",
                        lineno=method.lineno, end_lineno=method.end_lineno or method.lineno,
                        public=_is_public(method.name), ast_node=method,
                        class_id=node_id, is_test=is_test,
                    )
                    NODES[method_id] = mnode
                    mod.nodes.append(method_id)
                    CLASS_METHODS[node_id].append(method_id)
        elif isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
            node_id = f"{name}.{item.name}"
            node = DefNode(
                id=node_id, module=name, qualname=item.name, name=item.name,
                kind="function", lineno=item.lineno,
                end_lineno=item.end_lineno or item.lineno,
                public=_is_public(item.name), ast_node=item, is_test=is_test,
            )
            NODES[node_id] = node
            mod.defs[item.name] = node_id
            mod.nodes.append(node_id)


def _walk_scope(stmt: ast.AST) -> Iterable[ast.AST]:
    """Yield nodes in the current lexical scope, not nested defs/classes."""
    stack: list[ast.AST] = [stmt]
    while stack:
        node = stack.pop()
        yield node
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef,
                                  ast.Lambda)):
                continue
            stack.append(child)


def _relative_base(current: str, is_package: bool, level: int) -> str:
    parts = current.split(".")
    if not is_package:
        parts = parts[:-1]
    if level > 1:
        parts = parts[: max(0, len(parts) - (level - 1))]
    return ".".join(parts)


def _import_bindings(node: ast.Import | ast.ImportFrom, current: str,
                     is_package: bool) -> tuple[list[ImportBinding], list[str]]:
    out: list[ImportBinding] = []
    stars: list[str] = []
    if isinstance(node, ast.Import):
        for alias in node.names:
            if alias.asname:
                out.append(ImportBinding(local=alias.asname, module=alias.name,
                                         name=None, raw=alias.name))
            else:
                # ``import app.x.y`` binds ``app``; resolve the longest prefix
                # that is a local package when it is used as a value.
                first = alias.name.split(".")[0]
                if first in MODULES or alias.name in MODULES:
                    out.append(ImportBinding(local=first, module=first,
                                             name=None, raw=alias.name))
        return out, stars

    base = node.module or ""
    if node.level:
        parent = _relative_base(current, is_package, node.level)
        base = f"{parent}.{base}" if base else parent
    if base.startswith("."):
        base = base.lstrip(".")
    for alias in node.names:
        if alias.name == "*":
            stars.append(base)
            continue
        out.append(ImportBinding(
            local=alias.asname or alias.name, module=base, name=alias.name,
            raw=f"{'.' * node.level}{node.module or ''}:{alias.name}",
        ))
    return out, stars


def _collect_imports(tree: ast.AST, current: str, is_package: bool,
                     top_level: bool) -> tuple[dict[str, ImportBinding], list[str]]:
    imports: dict[str, ImportBinding] = {}
    stars: list[str] = []
    for stmt in tree.body if hasattr(tree, "body") else []:
        if top_level:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            if isinstance(stmt, (ast.Import, ast.ImportFrom)):
                bindings, star = _import_bindings(stmt, current, is_package)
                imports.update({b.local: b for b in bindings})
                stars.extend(star)
                continue
            for sub in _walk_scope(stmt):
                if isinstance(sub, (ast.Import, ast.ImportFrom)):
                    bindings, star = _import_bindings(sub, current, is_package)
                    imports.update({b.local: b for b in bindings})
                    stars.extend(star)
        else:
            for sub in _walk_scope(tree):
                if isinstance(sub, (ast.Import, ast.ImportFrom)):
                    bindings, star = _import_bindings(sub, current, is_package)
                    imports.update({b.local: b for b in bindings})
                    stars.extend(star)
    return imports, stars


def _build_imports() -> None:
    for name, mod in MODULES.items():
        imports, stars = _collect_imports(mod.tree, name, mod.is_package, True)
        mod.imports = imports
        mod.star_imports = stars

    # Class bases need the import table, so resolve them after imports exist.
    for node in NODES.values():
        if node.kind != "class":
            continue
        cls = cast(ast.ClassDef, node.ast_node)
        for base in cls.bases:
            for ref in _refs_from_expr(base, _root_ctx(node)):
                if ref.kind == "node" and NODES[ref.value].kind == "class":
                    CLASS_BASES[node.id].append(ref.value)


@dataclasses.dataclass
class Ctx:
    node: DefNode
    local_imports: dict[str, ImportBinding] = dataclasses.field(default_factory=dict)
    param_types: dict[str, set[str]] = dataclasses.field(default_factory=dict)
    local_types: dict[str, set[str]] = dataclasses.field(default_factory=dict)
    local_refs: dict[str, set[Ref]] = dataclasses.field(default_factory=dict)
    local_names: dict[str, str] = dataclasses.field(default_factory=dict)


_CTX_CACHE: dict[str, Ctx] = {}


def _root_ctx(node: DefNode) -> Ctx:
    key = f"@root:{node.module}"
    if key not in _CTX_CACHE:
        _CTX_CACHE[key] = Ctx(node=node)
    return _CTX_CACHE[key]


def _module_imports_for(node: DefNode) -> dict[str, ImportBinding]:
    return MODULES[node.module].imports


def _ctx_for(node: DefNode) -> Ctx:
    if node.id in _CTX_CACHE:
        return _CTX_CACHE[node.id]
    ctx = Ctx(node=node)
    ctx.local_imports = _collect_imports(
        node.ast_node, node.module, MODULES[node.module].is_package, False
    )[0]
    fn = cast(ast.FunctionDef | ast.AsyncFunctionDef, node.ast_node)
    args = [*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs]
    for arg in args:
        ctx.param_types[arg.arg] = _annotation_types(arg.annotation, ctx)
    if fn.args.vararg:
        ctx.param_types[fn.args.vararg.arg] = _annotation_types(
            fn.args.vararg.annotation, ctx)
    if fn.args.kwarg:
        ctx.param_types[fn.args.kwarg.arg] = _annotation_types(
            fn.args.kwarg.annotation, ctx)
    for name, types in ctx.param_types.items():
        if types:
            ctx.local_types[name] = set(types)
    _CTX_CACHE[node.id] = ctx
    _populate_assignments(ctx)
    return ctx


def _annotation_types(annotation: ast.AST | None, ctx: Ctx) -> set[str]:
    if annotation is None:
        return set()
    candidates: list[ast.AST] = []
    if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
        try:
            parsed = ast.parse(annotation.value, mode="eval").body
            candidates.append(parsed)
        except SyntaxError:
            return set()
    else:
        candidates.append(annotation)
    out: set[str] = set()
    for candidate in candidates:
        for sub in ast.walk(candidate):
            if isinstance(sub, ast.Name):
                for ref in _resolve_ref_name(sub.id, ctx):
                    if ref.kind == "node" and NODES[ref.value].kind == "class":
                        out.add(ref.value)
        for sub in ast.walk(candidate):
            if isinstance(sub, ast.Name):
                continue
    return out


def _iter_simple_assigns(fn: ast.AST) -> Iterable[tuple[str, ast.AST | None, ast.AST | None]]:
    """Yield (target name, value, annotation) for Name targets in one scope."""
    for sub in _walk_scope(fn):
        if isinstance(sub, ast.Assign):
            for target in sub.targets:
                if isinstance(target, ast.Name):
                    yield target.id, sub.value, None
                elif (isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name)
                      and target.value.id == "self"):
                    yield f"self.{target.attr}", sub.value, None
        elif isinstance(sub, ast.AnnAssign) and isinstance(sub.target, ast.Name):
            yield sub.target.id, sub.value, sub.annotation
        elif (isinstance(sub, ast.AnnAssign) and isinstance(sub.target, ast.Attribute)
              and isinstance(sub.target.value, ast.Name)
              and sub.target.value.id == "self"):
            yield f"self.{sub.target.attr}", sub.value, sub.annotation
        elif isinstance(sub, (ast.For, ast.AsyncFor)):
            target = sub.target
            if isinstance(target, ast.Name):
                yield target.id, sub.iter, None


def _populate_assignments(ctx: Ctx) -> None:
    fn = ctx.node.ast_node
    for _ in range(3):
        changed = False
        for name, value, annotation in _iter_simple_assigns(fn):
            refs = _infer_refs(value, ctx) if value is not None else set()
            types: set[str] = set()
            if annotation is not None:
                types |= _annotation_types(annotation, ctx)
            if value is not None:
                types |= _infer_types(value, ctx)
            if name in ctx.local_types:
                before = len(ctx.local_types[name])
                ctx.local_types[name] |= types
                changed |= len(ctx.local_types[name]) != before
            elif types:
                ctx.local_types[name] = set(types)
                changed = True
            if refs:
                before = len(ctx.local_refs.get(name, set()))
                ctx.local_refs.setdefault(name, set()).update(refs)
                changed |= len(ctx.local_refs[name]) != before
        if not changed:
            break


def _class_attr_types(class_id: str) -> dict[str, set[str]]:
    attrs: dict[str, set[str]] = defaultdict(set)
    for method_id in CLASS_METHODS.get(class_id, []):
        method = NODES[method_id]
        ctx = _ctx_for(method)
        for name, value, annotation in _iter_simple_assigns(method.ast_node):
            if not name.startswith("self.") or value is None:
                continue
            types = _infer_types(value, ctx)
            if annotation is not None:
                types |= _annotation_types(annotation, ctx)
            if types:
                attrs[name[5:]] |= types
    return attrs


_CLASS_ATTR_CACHE: dict[str, dict[str, set[str]]] = {}
_CLASS_ATTR_BUILDING: set[str] = set()


def _get_class_attrs(class_id: str) -> dict[str, set[str]]:
    if class_id in _CLASS_ATTR_CACHE:
        return _CLASS_ATTR_CACHE[class_id]
    if class_id in _CLASS_ATTR_BUILDING:
        # Recursive reference (self.attr.method inside an __init__ RHS while
        # that class is being inferred): return the partial empty view.
        return {}
    _CLASS_ATTR_BUILDING.add(class_id)
    try:
        _CLASS_ATTR_CACHE[class_id] = _class_attr_types(class_id)
    finally:
        _CLASS_ATTR_BUILDING.discard(class_id)
    return _CLASS_ATTR_CACHE[class_id]


def _resolve_module_attr(module: str, name: str, seen: set[str] | None = None) -> set[Ref]:
    seen = seen or set()
    key = f"{module}.{name}"
    if key in seen:
        return set()
    seen.add(key)
    mod = MODULES.get(module)
    if mod is None:
        return set()
    submodule = f"{module}.{name}" if module else name
    out: set[Ref] = set()
    if submodule in MODULES:
        out.add(Ref("module", submodule))
    if name in mod.defs:
        out.add(Ref("node", mod.defs[name]))
    binding = mod.imports.get(name)
    if binding is not None:
        if binding.name is None:
            if binding.module in MODULES:
                out.add(Ref("module", binding.module))
        else:
            out |= _resolve_binding(binding, seen)
    if not out:
        for star in mod.star_imports:
            out |= _resolve_module_attr(star, name, seen)
    return out


def _resolve_binding(binding: ImportBinding, seen: set[str] | None = None) -> set[Ref]:
    if binding.name is None:
        if binding.module in MODULES:
            return {Ref("module", binding.module)}
        return set()
    return _resolve_module_attr(binding.module, binding.name, seen)


def _resolve_ref_name(name: str, ctx: Ctx) -> set[Ref]:
    # Parameter/local value that holds a function or method.
    if name in ctx.local_refs:
        return set(ctx.local_refs[name])
    binding = ctx.local_imports.get(name) or _module_imports_for(ctx.node).get(name)
    if binding is not None:
        return _resolve_binding(binding)
    node = ctx.node
    mod = MODULES[node.module]
    if name in mod.defs:
        return {Ref("node", mod.defs[name])}
    # If this is a class scope reference, allow sibling methods by bare name.
    if node.class_id:
        hit = _lookup_method(node.class_id, name)
        if hit:
            return {Ref("node", hit)}
    return set()


def _lookup_method(class_id: str, name: str, seen: set[str] | None = None) -> str | None:
    seen = seen or set()
    if class_id in seen:
        return None
    seen.add(class_id)
    for method_id in CLASS_METHODS.get(class_id, []):
        if NODES[method_id].name == name:
            return method_id
    for base in CLASS_BASES.get(class_id, []):
        hit = _lookup_method(base, name, seen)
        if hit:
            return hit
    return None


def _module_path_ref(dotted: str) -> set[Ref]:
    """Resolve a dotted module path (``app.runtime.service``)."""
    parts = dotted.split(".")
    for i in range(len(parts), 0, -1):
        mod = ".".join(parts[:i])
        if mod in MODULES:
            refs: set[Ref] = {Ref("module", mod)}
            for attr in parts[i:]:
                nxt: set[Ref] = set()
                for ref in refs:
                    if ref.kind == "module":
                        nxt |= _resolve_module_attr(ref.value, attr)
                refs = nxt
            return refs
    return set()


def _refs_from_expr(expr: ast.AST | None, ctx: Ctx) -> set[Ref]:
    """Resolve an expression to callable/class/module references.

    This is intentionally not a full type checker.  It covers module aliases,
    imports, ``getattr`` with a literal attribute, local method references and
    instance attributes/parameters whose classes are visible in the file.
    """
    if expr is None:
        return set()
    if isinstance(expr, ast.Name):
        return _resolve_ref_name(expr.id, ctx)
    if isinstance(expr, ast.Attribute):
        # Long dotted module paths.
        dotted = _dotted_name(expr)
        if dotted:
            mixed = _module_path_ref(dotted)
            if any(ref.kind == "module" for ref in mixed):
                return mixed
        # self.x / cls.x
        if isinstance(expr.value, ast.Name) and expr.value.id in ("self", "cls"):
            if ctx.node.class_id:
                attrs = _get_class_attrs(ctx.node.class_id)
                if expr.attr in attrs:
                    # An attribute may hold a class object itself
                    # (self._graph_factory = ExplorationGraph) or an instance
                    # (self.reasoner = Reasoner()).  For reference resolution
                    # both are represented by the class node: callers either
                    # call it or look up a method on it.
                    return {Ref("node", class_id)
                            for class_id in attrs[expr.attr]}
                hit = _lookup_method(ctx.node.class_id, expr.attr)
                if hit:
                    return {Ref("node", hit)}
                return set()
        base_refs = _refs_from_expr(expr.value, ctx)
        out: set[Ref] = set()
        for ref in base_refs:
            if ref.kind == "module":
                out |= _resolve_module_attr(ref.value, expr.attr)
            elif ref.kind == "node" and NODES[ref.value].kind == "class":
                hit = _lookup_method(ref.value, expr.attr)
                if hit:
                    out.add(Ref("node", hit))
        if out:
            return out
        base_types = _infer_types(expr.value, ctx)
        for class_id in base_types:
            hit = _lookup_method(class_id, expr.attr)
            if hit:
                out.add(Ref("node", hit))
        # self.<attr>.<method>
        if isinstance(expr.value, ast.Attribute) and isinstance(expr.value.value, ast.Name) \
                and expr.value.value.id in ("self", "cls") and ctx.node.class_id:
            for cid in _get_class_attrs(ctx.node.class_id).get(expr.value.attr, set()):
                hit = _lookup_method(cid, expr.attr)
                if hit:
                    out.add(Ref("node", hit))
        if not out:
            # Last-resort receiver inference: a method name defined by exactly
            # one application class is almost certainly that class.  This
            # recovers calls on values retrieved from untyped dicts
            # (service.py: exploration.get("graph").activity_open(...)).
            unique = METHODS_BY_NAME.get(expr.attr) or []
            if len(unique) == 1:
                owner = NODES[unique[0]].class_id
                owner_name = NODES[owner].name if owner and owner in NODES else ""
                # Restrict the last-resort rule to modules that mention the
                # defining class.  Without this guard an unrelated external
                # object method (e.g. cryptography key.verify()) is falsely
                # bound to the one app class that happens to define "verify".
                if owner_name and owner_name in MODULE_TOKENS.get(ctx.node.module, set()):
                    out.add(Ref("node", unique[0]))
        return out
    if isinstance(expr, ast.Call):
        # getattr(obj, "method", default)
        fn = expr.func
        if isinstance(fn, ast.Name) and fn.id == "getattr" and len(expr.args) >= 2:
            attr = expr.args[1]
            if isinstance(attr, ast.Constant) and isinstance(attr.value, str):
                obj = expr.args[0]
                out = _refs_from_expr(obj, ctx)
                out2: set[Ref] = set()
                for ref in out:
                    if ref.kind == "module":
                        out2 |= _resolve_module_attr(ref.value, attr.value)
                    elif ref.kind == "node" and NODES[ref.value].kind == "class":
                        hit = _lookup_method(ref.value, attr.value)
                        if hit:
                            out2.add(Ref("node", hit))
                for class_id in _infer_types(obj, ctx):
                    hit = _lookup_method(class_id, attr.value)
                    if hit:
                        out2.add(Ref("node", hit))
                return out2
        # Lazy module getter: ``def _pivot(): from ... import pivot as m; return m``
        # then ``_pivot().exec_channel(...)``.  Resolve the module returned by
        # the callee so attribute access continues into that module.
        module_out: set[Ref] = set()
        for ref in _refs_from_expr(fn, ctx):
            if ref.kind == "node":
                module_out |= _return_module_refs(ref.value)
        if module_out:
            return module_out
        # A call normally returns a value, not a reference.  However, when the
        # call is used as a receiver, its class is inferred elsewhere.
        return set()
    if isinstance(expr, ast.Await):
        return _refs_from_expr(expr.value, ctx)
    if isinstance(expr, ast.IfExp):
        return _refs_from_expr(expr.body, ctx) | _refs_from_expr(expr.orelse, ctx)
    if isinstance(expr, ast.BoolOp):
        out: set[Ref] = set()
        for value in expr.values:
            out |= _refs_from_expr(value, ctx)
        return out
    return set()


def _dotted_name(expr: ast.AST) -> str:
    parts: list[str] = []
    cur = expr
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        parts.append(cur.id)
        return ".".join(reversed(parts))
    return ""


def _infer_refs(expr: ast.AST | None, ctx: Ctx) -> set[Ref]:
    return _refs_from_expr(expr, ctx)


_RETURN_TYPE_CACHE: dict[str, set[str]] = {}
_RETURN_TYPE_BUILDING: set[str] = set()
_RETURN_MODULE_CACHE: dict[str, set[Ref]] = {}
_RETURN_MODULE_BUILDING: set[str] = set()


def _return_module_refs(node_id: str) -> set[Ref]:
    node = NODES.get(node_id)
    if node is None or node.kind == "class":
        return set()
    if node_id in _RETURN_MODULE_CACHE:
        return set(_RETURN_MODULE_CACHE[node_id])
    if node_id in _RETURN_MODULE_BUILDING:
        return set()
    _RETURN_MODULE_BUILDING.add(node_id)
    out: set[Ref] = set()
    try:
        fn = node.ast_node
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            ctx = _ctx_for(node)
            for sub in _walk_scope(fn):
                if isinstance(sub, ast.Return) and sub.value is not None:
                    refs = _refs_from_expr(sub.value, ctx)
                    out |= {ref for ref in refs if ref.kind == "module"}
    finally:
        _RETURN_MODULE_BUILDING.discard(node_id)
    _RETURN_MODULE_CACHE[node_id] = set(out)
    return out


def _return_types(node_id: str) -> set[str]:
    node = NODES.get(node_id)
    if node is None or node.kind == "class":
        return set()
    if node_id in _RETURN_TYPE_CACHE:
        return set(_RETURN_TYPE_CACHE[node_id])
    if node_id in _RETURN_TYPE_BUILDING:
        return set()
    _RETURN_TYPE_BUILDING.add(node_id)
    fn = node.ast_node
    out: set[str] = set()
    try:
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out |= _annotation_types(fn.returns, _ctx_for(node))
            for sub in _walk_scope(fn):
                if isinstance(sub, ast.Return) and sub.value is not None:
                    out |= _infer_types(sub.value, _ctx_for(node))
    finally:
        _RETURN_TYPE_BUILDING.discard(node_id)
    _RETURN_TYPE_CACHE[node_id] = set(out)
    return out


def _infer_types(expr: ast.AST | None, ctx: Ctx) -> set[str]:
    if expr is None:
        return set()
    if isinstance(expr, ast.Name):
        if expr.id in ctx.local_types:
            return set(ctx.local_types[expr.id])
        if expr.id == "self" and ctx.node.class_id:
            return {ctx.node.class_id}
        refs = _resolve_ref_name(expr.id, ctx)
        return {ref.value for ref in refs
                if ref.kind == "node" and NODES[ref.value].kind == "class"}
    if isinstance(expr, ast.Await):
        return _infer_types(expr.value, ctx)
    if isinstance(expr, ast.IfExp):
        return _infer_types(expr.body, ctx) | _infer_types(expr.orelse, ctx)
    if isinstance(expr, ast.BoolOp):
        out: set[str] = set()
        for value in expr.values:
            out |= _infer_types(value, ctx)
        return out
    if isinstance(expr, ast.Call):
        callee = _refs_from_expr(expr.func, ctx)
        out: set[str] = set()
        for ref in callee:
            if ref.kind != "node":
                continue
            node = NODES.get(ref.value)
            if node is None:
                continue
            if node.kind == "class":
                out.add(node.id)
            else:
                out |= _return_types(ref.value)
        return out
    if isinstance(expr, ast.Attribute):
        if isinstance(expr.value, ast.Name) and expr.value.id in ("self", "cls") \
                and ctx.node.class_id:
            if expr.attr in ctx.local_types:
                return set(ctx.local_types[expr.attr])
            return set(_get_class_attrs(ctx.node.class_id).get(expr.attr, set()))
        if isinstance(expr.value, ast.Attribute) and isinstance(expr.value.value, ast.Name) \
                and expr.value.value.id in ("self", "cls") and ctx.node.class_id:
            return set(_get_class_attrs(ctx.node.class_id).get(expr.value.attr, set()))
        refs = _refs_from_expr(expr, ctx)
        return {ref.value for ref in refs
                if ref.kind == "node" and NODES[ref.value].kind == "class"}
    return set()


def _param_names(node: DefNode) -> list[str]:
    if node.kind == "class":
        return []
    fn = node.ast_node
    if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return []
    names = [a.arg for a in [*fn.args.posonlyargs, *fn.args.args]]
    names.extend(a.arg for a in fn.args.kwonlyargs)
    return names


def _call_param_names(node: DefNode) -> list[str]:
    names = _param_names(node)
    if node.kind == "method" and names and names[0] in ("self", "cls"):
        names = names[1:]
    return names


def _propagate_param_types() -> bool:
    """Flow concrete class types from call arguments into callee parameters.

    This is what connects ``service.step_many -> merge_results(graph=...) ->
    _write_dedupe_fact(graph) -> SerializedGraph.add_fact -> IntentWriter -> ...
    `` without a full type checker.  It is repeated to a small fixpoint.
    """
    changed = False
    for caller in list(NODES.values()):
        if caller.kind == "class":
            continue
        ctx = _ctx_for(caller)
        for call in _iter_calls_all(caller.ast_node):
            arg_types: list[tuple[str | None, set[str]]] = []
            for index, arg in enumerate(call.args):
                if isinstance(arg, ast.Starred):
                    continue
                arg_types.append((None, _infer_types(arg, ctx)))
            for kw in call.keywords:
                if kw.arg:
                    arg_types.append((kw.arg, _infer_types(kw.value, ctx)))
            if not any(types for _, types in arg_types):
                continue
            for target_id in _call_targets(call, ctx):
                target = NODES.get(target_id)
                if target is None or target.kind == "class" or target.is_test:
                    continue
                names = _call_param_names(target)
                callee_ctx = _ctx_for(target)
                pos = 0
                for explicit_name, types in arg_types:
                    if not types:
                        pos += 1 if explicit_name is None else 0
                        continue
                    if explicit_name is None:
                        if pos >= len(names):
                            pos += 1
                            continue
                        pname = names[pos]
                        pos += 1
                    else:
                        pname = explicit_name
                    if pname in ("self", "cls"):
                        continue
                    before = callee_ctx.local_types.get(pname, set())
                    merged = before | types
                    if len(merged) != len(before):
                        callee_ctx.local_types[pname] = merged
                        callee_ctx.param_types[pname] = merged
                        changed = True
    return changed


def _iter_calls(root: ast.AST) -> Iterable[ast.Call]:
    for sub in _walk_scope(root):
        if isinstance(sub, ast.Call):
            yield sub


def _iter_calls_all(root: ast.AST) -> Iterable[ast.Call]:
    """Calls in the whole subtree, including nested test helpers/closures.

    The nested function inherits the enclosing module imports and (for a
    closure) ``self``; attributing those calls to the enclosing reachable node
    is a deliberate conservative edge.  Unreachable helper bodies do not make
    their containing function reachable by themselves; they only contribute
    edges once the containing function is reachable.
    """
    for sub in ast.walk(root):
        if isinstance(sub, ast.Call):
            yield sub


def _call_targets(call: ast.Call, ctx: Ctx) -> set[str]:
    func = call.func
    refs = _refs_from_expr(func, ctx)
    targets: set[str] = set()
    for ref in refs:
        if ref.kind != "node":
            continue
        node = NODES.get(ref.value)
        if node is None:
            continue
        if node.kind == "class":
            targets.add(node.id)
            init = _lookup_method(node.id, "__init__")
            if init:
                targets.add(init)
        else:
            targets.add(node.id)
    # ``method = getattr(self, "x"); method()``: local_refs already carry the
    # target.  A direct ``getattr(obj, "x")()`` is handled by _refs_from_expr.
    if isinstance(func, ast.Name) and func.id in ctx.local_refs:
        targets.update(ref.value for ref in ctx.local_refs[func.id] if ref.kind == "node")
    return targets


def _build_local_names(ctx: Ctx) -> None:
    """Map bare names in a method body to own-class methods."""
    if not ctx.node.class_id:
        return
    for method_id in CLASS_METHODS.get(ctx.node.class_id, []):
        method = NODES[method_id]
        ctx.local_names.setdefault(method.name, method_id)


def _build_edges() -> None:
    for node in list(NODES.values()):
        if node.kind == "class":
            for base_id in CLASS_BASES.get(node.id, []):
                EDGES.append(Edge(node.id, base_id, node.lineno, kind="class-base"))
            continue
        ctx = _ctx_for(node)
        _build_local_names(ctx)
        fn = cast(ast.FunctionDef | ast.AsyncFunctionDef, node.ast_node)
        annotations: list[ast.AST | None] = [fn.returns]
        annotations += [a.annotation for a in [
            *fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs]]
        if fn.args.vararg:
            annotations.append(fn.args.vararg.annotation)
        if fn.args.kwarg:
            annotations.append(fn.args.kwarg.annotation)
        for annotation in annotations:
            for class_id in _annotation_types(annotation, ctx):
                EDGES.append(Edge(node.id, class_id, getattr(annotation, "lineno", node.lineno),
                                  kind="type-annotation"))
        for sub in _walk_scope(fn):
            if isinstance(sub, ast.AnnAssign) and sub.annotation is not None:
                for class_id in _annotation_types(sub.annotation, ctx):
                    EDGES.append(Edge(node.id, class_id, sub.lineno,
                                      kind="type-annotation"))
        for call in _iter_calls_all(node.ast_node):
            for target in _call_targets(call, ctx):
                EDGES.append(Edge(node.id, target, call.lineno))
            # Callback / dependency injection: passing an application
            # function or class as an argument counts as a real reference
            # from the calling path.  Examples: FastAPI middleware hooks,
            # ``Depends(func)``, executor callbacks, scheduler run-functions.
            for arg in [*call.args, *(kw.value for kw in call.keywords)]:
                for ref in _refs_from_expr(arg, ctx):
                    if ref.kind == "node" and ref.value in NODES:
                        EDGES.append(Edge(node.id, ref.value, call.lineno,
                                          kind="callback-ref"))
    # Inline nested functions are already covered because _walk_scope does not
    # descend into them; an enclosing function that defines a closure gets no
    # false edge unless the closure is used directly.  Dynamic callbacks are
    # seeded explicitly below.
    _build_dynamic_edges()


def _build_dynamic_edges() -> None:
    """Explicit duck-typed dispatch edges confirmed by reading both sides.

    These are not name guesses: the source calls ``getattr(graph, "<method>")``
    and the only object supplied by the runtime path is a SerializedGraph
    wrapping the ExplorationGraph created by service._graph_for().
    """
    specs = [
        ("app.runtime.fanout_merge._write_dedupe_fact",
         "app.runtime.exploration.ExplorationGraph.add_fact", 310,
         "getattr(graph, 'add_fact') <- SerializedGraph -> IntentWriter -> ExplorationGraph"),
        ("app.runtime.fanout_merge._spend_tokens",
         "app.runtime.exploration.ExplorationGraph.token_spend", 266,
         "getattr(graph, 'token_spend') <- SerializedGraph -> IntentWriter -> ExplorationGraph"),
        ("app.runtime.intent_parallel.IntentWriter.add_fact",
         "app.runtime.exploration.ExplorationGraph.add_fact", 605,
         "duck-typed getattr(add_fact) on the injected ExplorationGraph"),
        ("app.runtime.intent_parallel.IntentWriter.spend_tokens",
         "app.runtime.exploration.ExplorationGraph.token_spend", 616,
         "duck-typed getattr(token_spend) on the injected ExplorationGraph"),
        ("app.runtime.service.ReasoningRuntime._exploration_record_evidence",
         "app.runtime.exploration.ExplorationGraph.add_evidence", 1595,
         "graph.add_evidence on the per-task ExplorationGraph created by _graph_for"),
        ("app.runtime.matrix_runtime.TaskMatrixRuntime.claim_next",
         "app.runtime.attack_matrix.MatrixLedger.next_cell", 516,
         "ledger.next_cell() in the real TaskMatrixRuntime claim path"),
        ("app.runtime.matrix_runtime.TaskMatrixRuntime.record_outcome",
         "app.runtime.attack_matrix.MatrixLedger.mark_done", 581,
         "ledger.mark_done() only when backend evidence ids exist"),
        ("app.runtime.matrix_runtime.TaskMatrixRuntime.record_outcome",
         "app.runtime.attack_matrix.MatrixLedger.mark_blocked", 588,
         "ledger.mark_blocked() on failed/timeout/evidence-less outcomes"),
        ("app.runtime.matrix_runtime.TaskMatrixRuntime.record_outcome",
         "app.runtime.attack_matrix.MatrixLedger.mark_abandoned", 575,
         "ledger.mark_abandoned() for explicit negative outcomes"),
    ]
    for src, dst, line, note in specs:
        if src in NODES and dst in NODES:
            edge = Edge(src, dst, line, kind="dynamic", note=note)
            EDGES.append(edge)
            DYNAMIC_EDGES.append(edge)


def _rebuild_index() -> None:
    EDGE_INDEX.clear()
    INCOMING_INDEX.clear()
    for edge in EDGES:
        EDGE_INDEX[edge.src].append(edge)
        INCOMING_INDEX[edge.dst].append(edge)


def _is_route_handler(node: DefNode) -> bool:
    if node.kind == "class":
        return False
    fn = node.ast_node
    if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return False
    for dec in fn.decorator_list:
        target = dec.func if isinstance(dec, ast.Call) else dec
        if isinstance(target, ast.Attribute) and target.attr in ROUTE_DECORATORS:
            return True
    return False


def _is_test_root(node: DefNode) -> bool:
    if not node.is_test or node.kind == "class":
        return False
    if node.name.startswith("test"):
        return True
    fn = node.ast_node
    if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return False
    for dec in fn.decorator_list:
        target = dec.func if isinstance(dec, ast.Call) else dec
        dotted = _dotted_name(target)
        if target is not None and (
            "fixture" in dotted or dotted.endswith(".fixture")
        ):
            return True
    return False


def _handler_nodes() -> set[str]:
    """Resolve the handlers actually passed to ToolSpec/utility dispatch.

    Rather than parsing generated comprehensions, collect dictionary values
    from the handler tables imported by ``app.agent.executor`` and the literal
    ``ToolSpec(...)`` handlers in that module.  Every such table is consumed by
    ``_TOOL_SPECS`` in the checked-out revision; the audit test below verifies
    the table names.
    """
    out: set[str] = set()
    executor = MODULES.get("app.agent.executor")
    if executor is None:
        return out
    # Direct ToolSpec("name", handler, ...) / ToolSpec("name", _handler,...)
    for call in _iter_calls(executor.tree):
        if isinstance(call.func, ast.Name) and call.func.id == "ToolSpec" \
                and len(call.args) >= 2:
            for ref in _refs_from_expr(
                call.args[1], _root_ctx(NODES[executor.nodes[0]])
            ):
                if ref.kind == "node":
                    out.add(ref.value)
    # Handler dictionaries imported by executor.
    for binding in executor.imports.values():
        if binding.name is None:
            continue
        if not (_is_handler_table_name(binding.name) or binding.name == "dispatch"):
            continue
        mod = MODULES.get(binding.module)
        if mod is not None and _is_handler_table_name(binding.name):
            # Handler tables are module-level dicts, not DefNodes.  Read the
            # dict literal and resolve each value to its handler function.
            out |= _dict_values_from_module(mod, binding.name)
        refs = _resolve_binding(binding)
        for ref in refs:
            if ref.kind != "node":
                continue
            target = NODES.get(ref.value)
            if target is not None and target.kind == "function":
                out.add(target.id)
    # Tools registered from app.agent.tools (authz_compare).
    tools_mod = MODULES.get("app.agent.tools")
    if tools_mod is not None:
        out |= _dict_values_from_module(tools_mod, "TOOL_HANDLERS")
    # Utility dispatch name string -> function mapping.
    utility = MODULES.get("app.agent.utility_tools")
    if utility is not None:
        # ``tree_update`` is deliberately excluded from _UTILITY_TOOL_SPECS
        # and gets a separate ToolSpec with _dispatch_tree_update.  The
        # utility_tools.tree_update handler is therefore not a registered
        # runtime target.
        out |= _dict_values_from_module(utility, "UTILITY_HANDLERS",
                                        skip_keys={"tree_update"})
    return out


def _is_handler_table_name(name: str) -> bool:
    return name.endswith("_HANDLERS") or name in {
        "HANDLERS", "CTF_HANDLERS", "WEB_HANDLERS", "BINARY_HANDLERS",
    }


def _dict_values_from_module(mod: ModuleInfo, variable: str,
                             skip_keys: set[str] | None = None) -> set[str]:
    values: set[str] = set()
    for stmt in mod.tree.body:
        targets: list[ast.AST] = []
        value: ast.AST | None = None
        if isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.Dict):
            targets = stmt.targets
            value = stmt.value
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.value, ast.Dict):
            targets = [stmt.target]
            value = stmt.value
        if not any(isinstance(t, ast.Name) and t.id == variable for t in targets):
            continue
        assert isinstance(value, ast.Dict)
        ctx = (_root_ctx(NODES[mod.nodes[0]]) if mod.nodes else Ctx(node=DefNode(
            "", mod.name, "", "", "function", 0, 0, False, mod.tree)))
        skip_keys = skip_keys or set()
        for key, val in zip(value.keys, value.values):
            if isinstance(key, ast.Constant) and key.value in skip_keys:
                continue
            for ref in _refs_from_expr(val, ctx):
                if ref.kind == "node":
                    values.add(ref.value)
    return values


def _policy_check_nodes() -> set[str]:
    out: set[str] = set()
    for node in NODES.values():
        if node.module == "app.kernel.policy" and node.kind == "method" \
                and node.name == "check":
            out.add(node.id)
    return out


def _class_nodes(names: Iterable[str]) -> set[str]:
    out: set[str] = set()
    for name in names:
        if name in NODES:
            out.add(name)
    return out


def _find_node(module: str, qualname: str) -> str | None:
    for node in NODES.values():
        if node.module == module and node.qualname == qualname:
            return node.id
    return None


def _r1_seeds() -> tuple[set[str], dict[str, str]]:
    reasons: dict[str, str] = {}
    out: set[str] = set()
    entries = [
        ("app.runtime.worker", "RuntimeWorker.tick", "worker.tick"),
        ("app.runtime.worker", "RuntimeWorker.run_forever", "worker.run_forever"),
        ("app.runtime.worker", "RuntimeWorker.start", "worker.start"),
        ("app.runtime.worker", "RuntimeWorker.__init__", "worker.__init__"),
        ("app.runtime.worker", "RuntimeWorker._process_task", "worker._process_task"),
        ("app.runtime.service", "ReasoningRuntime.__init__", "service.__init__"),
        ("app.runtime.service", "ReasoningRuntime.step", "service.step"),
        ("app.runtime.service", "ReasoningRuntime.step_many", "service.step_many"),
        ("app.runtime.reasoner", "Reasoner.decide", "reasoner.decide"),
        ("app.runtime.tool_router", "ToolRouter.route_detailed", "tool_router.route_detailed"),
    ]
    for module, qual, label in entries:
        node_id = _find_node(module, qual)
        if node_id:
            out.add(node_id)
            reasons[node_id] = label
    handlers = _handler_nodes()
    for node_id in handlers:
        out.add(node_id)
        reasons[node_id] = "kernel.ToolSpec handler (registry dispatch)"
    for node_id in _policy_check_nodes():
        out.add(node_id)
        reasons[node_id] = "kernel policy chain check"
    return out, reasons


def _r2_seeds() -> tuple[set[str], dict[str, str]]:
    reasons: dict[str, str] = {}
    out: set[str] = set()
    for node in NODES.values():
        if node.is_test or node.kind == "class":
            continue
        if _is_route_handler(node):
            out.add(node.id)
            reasons[node.id] = "FastAPI route handler"
    for module, qual, label in [
        ("app.main", "lifespan", "main.lifespan"),
        ("app.main", "_init_ai_components", "main._init_ai_components"),
        ("app.main", "create_app", "main.create_app"),
        ("app.main", "_register_routers", "main._register_routers"),
        ("app.traffic.traffic_boot", "start_traffic_recorder", "traffic.start"),
    ]:
        node_id = _find_node(module, qual)
        if node_id:
            out.add(node_id)
            reasons[node_id] = label
    # FastAPI dependency functions are referenced by Depends(func), not called
    # directly by the route body.
    for node in NODES.values():
        if node.kind == "class" or node.is_test:
            continue
        ctx = _ctx_for(node)
        for call in _iter_calls(node.ast_node):
            if isinstance(call.func, ast.Name) and call.func.id == "Depends" \
                    and call.args:
                for ref in _refs_from_expr(call.args[0], ctx):
                    if ref.kind == "node":
                        out.add(ref.value)
                        reasons[ref.value] = "FastAPI Depends"
    return out, reasons


def _test_seeds() -> tuple[set[str], dict[str, str]]:
    reasons: dict[str, str] = {}
    out: set[str] = set()
    for node in NODES.values():
        if _is_test_root(node):
            out.add(node.id)
            reasons[node.id] = "pytest test/fixture"
    return out, reasons


def _bfs(seeds: set[str]) -> tuple[set[str], dict[str, str | None], dict[str, tuple[str, int, str]]]:
    seen: set[str] = set(seeds)
    parent: dict[str, str | None] = {s: None for s in seeds}
    via: dict[str, tuple[str, int, str]] = {}
    q = deque(sorted(seeds))
    while q:
        cur = q.popleft()
        for edge in EDGE_INDEX.get(cur, []):
            if edge.dst not in NODES:
                continue
            if edge.dst not in seen:
                seen.add(edge.dst)
                parent[edge.dst] = cur
                via[edge.dst] = (cur, edge.line, edge.kind)
                q.append(edge.dst)
    return seen, parent, via


def _path_to(node_id: str, parent: dict[str, str | None]) -> list[str]:
    out: list[str] = []
    cur: str | None = node_id
    guard = 0
    while cur is not None and guard < 80:
        out.append(cur)
        cur = parent.get(cur)
        guard += 1
    return list(reversed(out))


def _test_call_lines(node_id: str) -> list[str]:
    out: list[str] = []
    for edge in EDGE_INDEX.get(node_id, []):
        src = NODES.get(edge.src)
        if src is not None and src.is_test:
            out.append(f"{src.file}:{edge.line}")
    # Incoming edges are stored under the source; collect direct test callers
    # separately for a useful evidence column.
    for edge in EDGES:
        if edge.dst == node_id and edge.src in NODES and NODES[edge.src].is_test:
            out.append(f"{NODES[edge.src].file}:{edge.line}")
    return sorted(set(out))[:8]


def _incoming(node_id: str) -> list[Edge]:
    return INCOMING_INDEX.get(node_id, [])


def _build_test_file_stats() -> dict[str, dict[str, int]]:
    """Count textual references (not used as a reachability substitute)."""
    wanted = {node.name for node in NODES.values()
              if node.public and node.kind != "class"}
    totals_prod: dict[str, int] = defaultdict(int)
    totals_test: dict[str, int] = defaultdict(int)
    token = re.compile(r"\b[A-Za-z_]\w*\b")
    for mod in MODULES.values():
        text = mod.path.read_text(encoding="utf-8-sig", errors="replace")
        counts = defaultdict(int)
        for name in token.findall(text):
            if name in wanted:
                counts[name] += 1
        target = totals_test if mod.is_test else totals_prod
        for name, count in counts.items():
            target[name] += count
    out: dict[str, dict[str, int]] = {}
    for node in NODES.values():
        if not node.public or node.kind == "class":
            continue
        out[node.id] = {
            "prod_text_refs": totals_prod.get(node.name, 0),
            "test_text_refs": totals_test.get(node.name, 0),
        }
    return out


def build() -> dict[str, Any]:
    MODULES.clear()
    NODES.clear()
    CLASS_METHODS.clear()
    CLASS_BASES.clear()
    METHODS_BY_NAME.clear()
    MODULE_TOKENS.clear()
    EDGES.clear()
    DYNAMIC_EDGES.clear()
    _CTX_CACHE.clear()
    _CLASS_ATTR_CACHE.clear()
    _CLASS_ATTR_BUILDING.clear()
    _RETURN_TYPE_CACHE.clear()
    _RETURN_TYPE_BUILDING.clear()
    _RETURN_MODULE_CACHE.clear()
    _RETURN_MODULE_BUILDING.clear()

    for path in sorted(APP_ROOT.rglob("*.py")):
        _parse_file(path, AI_ROOT, is_test=False)
    for path in sorted(TEST_ROOT.rglob("*.py")):
        _parse_file(path, AI_ROOT, is_test=True)
    for node in NODES.values():
        if node.kind == "method" and not node.is_test:
            METHODS_BY_NAME[node.name].append(node.id)
    for mod in MODULES.values():
        if mod.is_test:
            continue
        tokens: set[str] = set()
        for sub in ast.walk(mod.tree):
            if isinstance(sub, ast.Name):
                tokens.add(sub.id)
            elif isinstance(sub, ast.Attribute):
                tokens.add(sub.attr)
        MODULE_TOKENS[mod.name] = tokens
    _build_imports()
    # Ensure all contexts exist before class-attribute inference.
    for node in list(NODES.values()):
        if node.kind != "class":
            _ctx_for(node)
    # Class attributes (self.reasoner = Reasoner(), etc.) are inferred from
    # method assignments.  Contexts above may have triggered a partial build;
    # clear and rebuild now that every local context exists.
    _CLASS_ATTR_CACHE.clear()
    _CLASS_ATTR_BUILDING.clear()
    for node in list(NODES.values()):
        if node.kind == "class":
            _get_class_attrs(node.id)
    # Re-run local assignment population after class attrs exist.
    for node in list(NODES.values()):
        if node.kind != "class":
            _populate_assignments(_ctx_for(node))
    # Return inference depends on the now-populated local types.
    _RETURN_TYPE_CACHE.clear()
    _RETURN_TYPE_BUILDING.clear()
    for node in list(NODES.values()):
        if node.kind != "class":
            _return_types(node.id)
    # A further assignment pass consumes inferred return types (e.g. a method
    # that returns self._graph_factory(...)).
    for node in list(NODES.values()):
        if node.kind != "class":
            _populate_assignments(_ctx_for(node))
    _build_edges()
    _rebuild_index()
    # Context-sensitive parameter type propagation: constructors and callbacks
    # receive concrete classes only at call sites (e.g. merge_results(graph=...)).
    for _ in range(5):
        if not _propagate_param_types():
            break
        _CLASS_ATTR_CACHE.clear()
        _CLASS_ATTR_BUILDING.clear()
        for node in list(NODES.values()):
            if node.kind == "class":
                _get_class_attrs(node.id)
        for node in list(NODES.values()):
            if node.kind != "class":
                _populate_assignments(_ctx_for(node))
        EDGES.clear()
        DYNAMIC_EDGES.clear()
        _build_edges()
        _rebuild_index()

    r1_seeds, r1_reasons = _r1_seeds()
    r2_seeds, r2_reasons = _r2_seeds()
    t_seeds, t_reasons = _test_seeds()
    r1, r1_parent, r1_via = _bfs(r1_seeds)
    r2, r2_parent, r2_via = _bfs(r2_seeds)
    tests, t_parent, t_via = _bfs(t_seeds)
    text_stats = _build_test_file_stats()

    symbols: list[dict[str, Any]] = []
    for node in NODES.values():
        if node.is_test:
            continue
        if not node.public:
            continue
        if node.kind == "method":
            # Methods under private classes are not public symbols.
            if node.class_id and not NODES[node.class_id].public:
                continue
        # Ranks for methods.  A class's rank is the best rank of its methods
        # or its own node; it is not a raw call target unless constructed.
        if node.kind == "class" and node.id not in r1 and node.id not in r2 \
                and node.id not in tests:
            ranks = []
            for method_id in CLASS_METHODS.get(node.id, []):
                if method_id in r1:
                    ranks.append((0, method_id, "R1"))
                elif method_id in r2:
                    ranks.append((1, method_id, "R2"))
                elif method_id in tests:
                    ranks.append((2, method_id, "R3"))
            if ranks:
                ranks.sort()
                verdict = ranks[0][2]
                if verdict == "R1":
                    r1.add(node.id)
                    r1_parent[node.id] = r1_parent.get(ranks[0][1])
                elif verdict == "R2":
                    r2.add(node.id)
                    r2_parent[node.id] = r2_parent.get(ranks[0][1])
                else:
                    tests.add(node.id)
                    t_parent[node.id] = t_parent.get(ranks[0][1])
        if node.id in r1:
            verdict = "R1"
            parent = r1_parent
        elif node.id in r2:
            verdict = "R2"
            parent = r2_parent
        elif node.id in tests:
            verdict = "R3"
            parent = t_parent
        else:
            verdict = "R4"
            parent = {}
        direct = _incoming(node.id)
        prod_callers = []
        test_callers = []
        for edge in direct:
            src = NODES.get(edge.src)
            if src is None:
                continue
            label = f"{src.file}:{edge.line}"
            if src.is_test:
                test_callers.append(label)
            else:
                prod_callers.append(label)
        prod_callers_set = set(prod_callers)
        test_callers_set = set(test_callers)
        path = _path_to(node.id, parent) if verdict != "R4" else []
        symbols.append({
            "id": node.id,
            "module": node.module,
            "file": node.file,
            "symbol": node.qualname,
            "name": node.name,
            "kind": node.kind,
            "line": node.lineno,
            "end_line": node.end_lineno,
            "public": node.public,
            "verdict": verdict,
            "callers_prod": sorted(prod_callers_set)[:8],
            "callers_test": sorted(test_callers_set)[:8],
            "direct_prod_count": len(prod_callers_set),
            "direct_test_count": len(test_callers_set),
            "strict_isolated": verdict == "R4" and not prod_callers_set
            and not test_callers_set,
            "path": path,
            "r1_seed_reason": r1_reasons.get(node.id, ""),
            "r2_seed_reason": r2_reasons.get(node.id, ""),
            "test_text_refs": text_stats.get(node.id, {}).get("test_text_refs", 0),
            "prod_text_refs": text_stats.get(node.id, {}).get("prod_text_refs", 0),
            "attrs": {k: None for k in ()},
        })

    # Counts by unit: public classes/functions/methods in the whole app.
    counts = defaultdict(int)
    for sym in symbols:
        counts[sym["verdict"]] += 1
    result = {
        "repo": str(ROOT),
        "head": _git("rev-parse", "--short", "HEAD") or "unknown",
        "tag": _git("describe", "--tags", "--always") or "unknown",
        "modules": len([m for m in MODULES.values() if not m.is_test]),
        "test_modules": len([m for m in MODULES.values() if m.is_test]),
        "nodes": len(NODES),
        "edges": len(EDGES),
        "dynamic_edges": [
            {"src": e.src, "dst": e.dst, "line": e.line, "note": e.note}
            for e in DYNAMIC_EDGES
        ],
        "symbols_total": len(symbols),
        "counts": {k: counts.get(k, 0) for k in ("R1", "R2", "R3", "R4")},
        "r1_seeds": sorted(r1_seeds),
        "r2_seeds": sorted(r2_seeds),
        "test_seeds": len(t_seeds),
        "symbols": symbols,
        "routes": len([n for n in NODES.values() if not n.is_test and _is_route_handler(n)]),
    }
    rows, completion = _row_stats(result)
    result["rows"] = rows
    result["completion"] = completion
    return result


def analyze() -> dict[str, Any]:
    """Run the static call-site analysis and return the result.

    This is the importable, side-effect-free entry point used by the
    acceptance gate (``c_CALLSITE``) and by tests.  It only reads the
    ``ai-platform`` tree and git metadata.  Report writing lives exclusively
    in :func:`main` / :func:`write_markdown`.
    """
    return build()


def _git(*args: str) -> str:
    try:
        proc = subprocess.run(["git", *args], cwd=ROOT, capture_output=True,
                              text=True, encoding="utf-8", errors="replace",
                              timeout=30)
        return (proc.stdout or proc.stderr or "").strip().splitlines()[0] if proc.returncode == 0 else ""
    except Exception:
        return ""


def _summary(result: dict[str, Any]) -> str:
    c = result["counts"]
    lines = [
        f"modules={result['modules']} test_modules={result['test_modules']} "
        f"nodes={result['nodes']} edges={result['edges']}",
        f"public_symbols={result['symbols_total']} "
        f"R1={c['R1']} R2={c['R2']} R3={c['R3']} R4={c['R4']}",
        f"weighted_completion={result['completion']['weighted_completion']:.4f} "
        f"({result['completion']['weighted_points']:.2f}/"
        f"{result['completion']['total_weight']})",
    ]
    for node_id in [
        "app.runtime.exploration.ExplorationGraph.add_asset",
        "app.runtime.asset_graph.MatrixBridge",
        "app.runtime.attack_matrix.MatrixLedger",
        "app.agent.planner.run_agent",
        "app.runtime.tool_custom.run_custom_tool",
    ]:
        row = next((s for s in result["symbols"] if s["id"] == node_id), None)
        if row:
            lines.append(f"{node_id}: {row['verdict']} callers={row['callers_prod'][:3]} "
                         f"test_callers={row['callers_test'][:3]}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# ARTEX 26-row mapping
# ---------------------------------------------------------------------------

INTERCEPT_MODULES = {
    "app.kernel.policy", "app.runtime.task_intercept_rules",
    "app.routers.approval_api", "app.routers.asset_intercept_api",
    "app.routers.intent_intervention_api", "app.routers.intercept_api",
    "app.routers.intercept_gate_api", "app.routers.intercept_rules_api",
}
NOTIFY_MODULES = {"app.routers.notify_api"}
SIDE_MODULES = {"app.routers.sidequestion_api", "app.routers.chat"}
SELFUPDATE_MODULES = {"app.routers.update_api"}
REPORT_MODULES = {
    "app.agent.report", "app.agent.report_tools", "app.routers.report_internal",
}
EVIDENCE_MODULES = {
    "app.services.evidence_adapter", "app.services.evidence_schema",
    "app.runtime.critic", "app.runtime.verifier",
}
DB_MODULES = {
    "app.auth.session_vault", "app.routers.b1_tables_api",
    "app.routers.company_api", "app.routers.findings_api",
    "app.routers.auth_session_api", "app.runtime.intent_session",
    "app.runtime.intent_rollup", "app.runtime.optimistic",
    "app.runtime.proto_once",
}
A2_MODULES = {
    "app.conversations", "app.routers.intent", "app.routers.conversations_api",
    "app.routers.taskmeta_api", "app.routers.plan",
    "app.runtime.task_assets", "app.runtime.task_control",
    "app.runtime.task_goals", "app.runtime.task_llm",
}
A5_MODULES = {"app.routers.assets", "app.routers.retest_api"}
A7_RUNTIME_MODULES = {
    "app.runtime.arg_hints", "app.runtime.compile_args",
    "app.runtime.executor", "app.runtime.placeholder",
    "app.runtime.tool_custom", "app.runtime.tool_router",
    "app.runtime.tool_usage", "app.kernel",
}
A7_AGENT_MODULES = {"app.agent.platform_tools"}
B2_RUNTIME_MODULES = {
    "app.runtime.fanout", "app.runtime.fanout_merge",
    "app.runtime.intent_parallel", "app.runtime.topology",
    "app.runtime.compaction", "app.runtime.coldgraph",
}
RUNTIME_PRIMARY = {
    "action_memory": "A1", "agent_registry": "A1", "authz_compare": "A1",
    "authz_hint": "A1", "business_rules": "A1", "client": "A1",
    "dispatch": "A1", "engine_control": "A1", "engine_timeout": "A1",
    "exploration": "A1", "graph_registry": "A1", "hypotheses": "A1",
    "intent_lease": "A1", "llm_config": "A1", "llm_errors": "A1",
    "models": "A1", "pause": "A1", "projection": "A1",
    "prompt_registry": "A1", "reasoner": "A1", "rerun": "A1",
    "runtime_settings": "A1", "scheduler": "A1", "schema": "A1",
    "scope": "A1", "service": "A1", "stagnation": "A1",
    "step_history": "A1", "target_model": "A1", "task_orchestrator": "A1",
    "task_views": "A1", "tree_feedback": "A1", "worker": "A1",
    "arg_hints": "A7", "compile_args": "A7", "executor": "A7",
    "placeholder": "A7", "tool_custom": "A7", "tool_router": "A7",
    "tool_usage": "A7", "asset_dsl": "A5", "asset_graph": "A5",
    "asset_service": "A5", "attack_matrix": "A5", "payload_index": "A5",
    "fanout": "B2", "fanout_merge": "B2", "intent_parallel": "B2",
    "topology": "B2", "compaction": "B2", "coldgraph": "B2",
    "task_assets": "A2", "task_control": "A2", "task_goals": "A2",
    "task_llm": "A2", "task_constraints": "A9", "local_login": "A9",
    "pivot": "A9", "trivy_db": "A9", "usage_views": "A9",
    "critic": "B11", "verifier": "B11",
    "intent_session": "B1", "intent_rollup": "B1", "optimistic": "B1",
    "proto_once": "B1",
}
ROUTER_PRIMARY = {
    "agent_admin_api": "A1", "ai_security": "B14", "analyze": "A9",
    "approval_api": "A4", "archive_api": "A3", "artifact": "A9",
    "asset_intercept_api": "A4", "assets": "A5", "auth": "A9",
    "auth_session_api": "B1", "b1_tables_api": "B1", "batch": "A9",
    "chat": "A8", "company_api": "B1", "contribution": "A9",
    "conversations_api": "A2", "ctf": "A9", "customtool_api": "A7",
    "cve": "A9", "dataflow": "A9", "dev_mindset": "A9", "domains": "A9",
    "expert_signal": "A9", "findings_api": "B1", "health": "A9",
    "intel": "A9", "intent": "A2", "intent_intervention_api": "A4",
    "intercept_api": "A4", "intercept_gate_api": "A4",
    "intercept_rules_api": "A4", "knowledge": "A9", "mcp_tools_api": "B8",
    "models": "A9", "notify_api": "A6", "observability_api": "A9",
    "plan": "A9", "psychology": "A9", "report_internal": "B12",
    "research": "A9", "retest_api": "A5", "runtime": "A1",
    "scopesentry_api": "A9", "search": "A9", "sidequestion_api": "A8",
    "skillpkg_api": "A9", "taskmeta_api": "A2", "traffic_api": "B3",
    "trigger_api": "A9", "update_api": "A9", "usage_api": "A9",
    "workspace_api": "A9",
}


def _primary_row(module: str) -> str:
    if module == "app.main":
        return "A1"
    if module.startswith("app.selfupdate") or module in SELFUPDATE_MODULES:
        return "A9"
    if module.startswith("app.intercept") or module in INTERCEPT_MODULES:
        return "A4"
    if module.startswith("app.notify") or module in NOTIFY_MODULES:
        return "A6"
    if module.startswith("app.sidequestion") or module in SIDE_MODULES:
        return "A8"
    if module.startswith("app.archive") or module == "app.routers.archive_api":
        return "A3"
    if module.startswith("app.traffic"):
        return "B3"
    if module.startswith("app.enrich"):
        return "B13"
    if module.startswith("app.security") or module == "app.guard":
        return "B14"
    if module in {"app.config", "app.config_loader"}:
        return "B15"
    if module.startswith("app.llmrec"):
        return "A7"
    if module.startswith("app.providers") or module == "app.llm":
        return "A7"
    if module.startswith("app.mcp"):
        return "B8"
    if module in REPORT_MODULES or module.startswith("app.report"):
        return "B12"
    if module.startswith("app.agent"):
        return "B2"
    if module.startswith("app.services.evidence") or module in EVIDENCE_MODULES:
        return "B11"
    if (module.startswith("app.db") or module.startswith("app.company")
            or module.startswith("app.findings") or module in DB_MODULES):
        return "B1"
    if module.startswith("app.runtime"):
        rest = module[len("app.runtime."):]
        if rest in RUNTIME_PRIMARY:
            return RUNTIME_PRIMARY[rest]
        return "A1"
    if module.startswith("app.intent") or module.startswith("app.taskmeta") \
            or module in A2_MODULES:
        return "A2"
    if module.startswith("app.collector") or module.startswith("app.retest") \
            or module in A5_MODULES or module == "app.services.finding_rules":
        return "A5"
    if module.startswith("app.kernel"):
        return "A7"
    if module.startswith("app.routers."):
        return ROUTER_PRIMARY.get(module[len("app.routers."):], "A9")
    if module.startswith("app.services"):
        return "A9"
    if module.startswith("app.auth"):
        return "A9"
    return "A9"


def _rows_for_module(module: str) -> set[str]:
    """Primary row plus checklist rows that explicitly alias the same modules."""
    rows = {_primary_row(module)}
    if module.startswith("app.notify") or module in NOTIFY_MODULES:
        rows.add("B4")
    if module.startswith("app.intercept") or module in INTERCEPT_MODULES:
        rows.add("B5")
    if module.startswith("app.selfupdate") or module in SELFUPDATE_MODULES:
        rows.add("B6")
    if module.startswith("app.sidequestion") or module in SIDE_MODULES:
        rows.add("B7")
    if module.startswith("app.llmrec"):
        rows.add("B9")
    if module.startswith("app.providers"):
        rows.add("B10")
    if module.startswith("app.traffic") or module.startswith("app.enrich"):
        rows.add("A5")
    if module == "app.mcp.discover" or module in A7_RUNTIME_MODULES \
            or module in A7_AGENT_MODULES:
        rows.add("A7")
    if module.startswith("app.agent") or module.startswith("app.planner"):
        rows.add("B2")
    if module.startswith("app.mcp"):
        rows.add("B8")
    return rows


def _parse_checklist() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not CHECKLIST.exists():
        return rows
    seen: set[str] = set()
    for line in CHECKLIST.read_text(encoding="utf-8-sig").splitlines():
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.split("|")]
        if len(cells) < 8:
            continue
        rid = cells[1].strip("* ")
        if rid not in ROW_NAMES or rid in seen:
            continue
        completion_cell = cells[6]
        if "%" not in completion_cell:
            continue
        raw_weight = re.sub(r"[^0-9]", "", cells[3])
        weight = int(raw_weight) if raw_weight else 0
        raw_pct = re.findall(r"\d+(?:\.\d+)?", completion_cell.replace("**", ""))
        coverage = float(raw_pct[0]) / 100.0 if raw_pct else 0.0
        rows.append({
            "id": rid, "name": ROW_NAMES[rid], "weight": weight,
            "coverage": coverage,
        })
        seen.add(rid)
    order = [f"A{i}" for i in range(1, 10)] + [f"B{i}" for i in range(1, 18)]
    rows.sort(key=lambda r: order.index(r["id"]))
    return rows


def _row_stats(result: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    checklist = {r["id"]: r for r in _parse_checklist()}
    by_row: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for sym in result["symbols"]:
        for row in _rows_for_module(sym["module"]):
            by_row[row].append(sym)
    out: list[dict[str, Any]] = []
    for rid in [f"A{i}" for i in range(1, 10)] + [f"B{i}" for i in range(1, 18)]:
        meta = checklist.get(rid, {"name": ROW_NAMES[rid], "weight": 0,
                                   "coverage": 0.0})
        syms = by_row.get(rid, [])
        counts = {v: sum(1 for s in syms if s["verdict"] == v)
                  for v in ("R1", "R2", "R3", "R4")}
        total = len(syms)
        # B17 is a skills package, not ai-platform/app code; no Python call
        # site was found in the worker/runtime chain, so its runtime rate is 0.
        rate = (counts["R1"] / total) if total else 0.0
        coverage = float(meta.get("coverage") or 0.0)
        weight = int(meta.get("weight") or 0)
        out.append({
            "id": rid, "name": meta["name"], "weight": weight,
            "coverage": coverage, "symbols": total,
            "modules": len({s["module"] for s in syms}),
            "counts": counts, "runtime_rate": round(rate, 6),
            "coverage_x_reachability": round(coverage * rate, 6),
            "weighted_points": round(weight * coverage * rate, 2),
        })
    total_weight = sum(r["weight"] for r in out)
    weighted = (sum(r["weighted_points"] for r in out) / total_weight
                if total_weight else 0.0)
    no_b17_weight = sum(r["weight"] for r in out if r["id"] != "B17")
    no_b17 = (sum(r["weighted_points"] for r in out if r["id"] != "B17")
              / no_b17_weight if no_b17_weight else 0.0)
    return out, {
        "total_weight": total_weight,
        "weighted_completion": round(weighted, 6),
        "weighted_points": round(sum(r["weighted_points"] for r in out), 2),
        "no_b17_weight": no_b17_weight,
        "weighted_completion_excluding_b17": round(no_b17, 6),
    }


# ---------------------------------------------------------------------------
# Report generation (markdown)
# ---------------------------------------------------------------------------

DATA_ONLY_PREFIXES = (
    "app.runtime.asset_", "app.traffic", "app.enrich", "app.scopesentry",
    "app.notify", "app.selfupdate", "app.skillpkg", "app.runtime.task_goals",
    "app.runtime.task_assets", "app.runtime.task_views", "app.runtime.rerun",
    "app.runtime.tool_usage", "app.runtime.task_control",
    "app.runtime.local_login", "app.runtime.usage_views",
    "app.providers.pool_control", "app.mcp.discover",
)

DATA_ONLY_KEYS = (
    "app.runtime.asset_graph.AssetGraph.upsert_endpoint",
    "app.runtime.asset_graph.AssetGraph.upsert_app",
    "app.runtime.asset_service.upsert_and_enrich",
    "app.runtime.asset_service.query_assets",
    "app.runtime.task_goals.TaskGoalStore.list_goals",
    "app.runtime.task_assets.TaskAssetStore.list_bindings",
    "app.runtime.tool_usage.tool_usage_record",
    "app.skillpkg.skill_service.SkillService",
    "app.mcp.discover.MCPToolCache",
    "app.traffic.traffic_boot.start_traffic_recorder",
    "app.enrich.enrich_asset.upsert_enrich_hook",
    "app.providers.pool_control.pool_status",
)


def _short_path(path: str) -> str:
    path = path.replace("\\", "/")
    for prefix in ("ai-platform/", "./"):
        if path.startswith(prefix):
            path = path[len(prefix):]
    return path


def _cell(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def _md_table(headers: list[str], rows: Iterable[Iterable[Any]]) -> str:
    out = [
        "| " + " | ".join(headers) + " |",
        "|" + "|".join("---" for _ in headers) + "|",
    ]
    for row in rows:
        out.append("| " + " | ".join(_cell(v) for v in row) + " |")
    return "\n".join(out)


def _pct(value: float) -> str:
    return f"{value * 100:.2f}%"


def _module_counts(result: dict[str, Any], module: str) -> Counter:
    return Counter(s["verdict"] for s in result["symbols"] if s["module"] == module)


def _find_symbol(result: dict[str, Any], node_id: str) -> dict[str, Any] | None:
    return next((s for s in result["symbols"] if s["id"] == node_id), None)


def _path_label(path: list[str], by_id: dict[str, dict[str, Any]]) -> str:
    labels = []
    for node_id in path[-4:]:
        row = by_id.get(node_id)
        labels.append(row["symbol"] if row else node_id.rsplit(".", 1)[-1])
    return " -> ".join(labels)


def _caller_cell(sym: dict[str, Any], verdict: str) -> str:
    callers = sym["callers_test"] if verdict == "R3" else sym["callers_prod"]
    if not callers:
        if verdict == "R3":
            return "无直接 test 调用（经 tests 链）"
        if verdict == "R4" and sym.get("direct_prod_count"):
            return "仅不可达生产调用"
        return "—"
    return "<br>".join(f"`{_short_path(c)}`" for c in callers[:4])


def _sym_evidence(sym: dict[str, Any], by_id: dict[str, dict[str, Any]]) -> str:
    verdict = sym["verdict"]
    if verdict == "R4":
        return (f"AST可达调用=0；direct_prod={sym.get('direct_prod_count', 0)}，"
                f"direct_test={sym.get('direct_test_count', 0)}；"
                f"文本命中 prod/test={sym.get('prod_text_refs', 0)}/"
                f"{sym.get('test_text_refs', 0)}")
    if verdict == "R3":
        return "tests 可达；via " + _path_label(sym.get("path") or [], by_id)
    if sym.get("r1_seed_reason") or sym.get("r2_seed_reason"):
        reason = sym.get("r1_seed_reason") or sym.get("r2_seed_reason")
        return f"种子：{reason}"
    return "调用链：" + _path_label(sym.get("path") or [], by_id)


def _symbol_table(result: dict[str, Any], symbols: list[dict[str, Any]],
                  verdict: str | None = None) -> str:
    by_id = {s["id"]: s for s in result["symbols"]}
    rows = []
    for sym in sorted(symbols, key=lambda s: (s["module"], s["line"], s["symbol"])):
        v = verdict or sym["verdict"]
        rows.append([
            _short_path(sym["file"]).removeprefix("app/"),
            sym["symbol"],
            f"{_short_path(sym['file']).removeprefix('app/')}:{sym['line']}",
            _caller_cell(sym, v),
            v,
            _sym_evidence(sym, by_id),
        ])
    return _md_table(["模块", "符号", "实现(file:line)", "调用方(file:line)", "判定", "证据"], rows)


def _data_only_module_table(result: dict[str, Any]) -> str:
    rows = []
    symbols = result["symbols"]
    for module in sorted({s["module"] for s in symbols}):
        if not module.startswith(DATA_ONLY_PREFIXES):
            continue
        mod_syms = [s for s in symbols if s["module"] == module]
        r2 = [s for s in mod_syms if s["verdict"] == "R2"]
        if not r2:
            continue
        reps = "; ".join(sorted({s["symbol"] for s in r2})[:3])
        callers = sorted({c for s in r2 for c in s["callers_prod"]})[:2]
        counts = Counter(s["verdict"] for s in mod_syms)
        rows.append([
            module.removeprefix("app."),
            counts["R1"], counts["R2"], counts["R3"], counts["R4"],
            reps,
            ", ".join(_short_path(c) for c in callers) or "—",
        ])
    return _md_table(
        ["模块", "R1", "R2", "R3", "R4", "R2 代表符号", "生产调用方(file:line)"],
        rows,
    )


def _key_r2_table(result: dict[str, Any]) -> str:
    rows = []
    for node_id in DATA_ONLY_KEYS:
        sym = _find_symbol(result, node_id)
        if not sym:
            continue
        rows.append([
            sym["module"].removeprefix("app."),
            sym["symbol"],
            f"{sym['file'].replace('ai-platform/app/', '')}:{sym['line']}",
            "<br>".join(_short_path(c) for c in sym["callers_prod"][:3]) or "—",
            sym["verdict"],
            "AI 决策链无 R1 调用方；仅 API/管道/管理面",
        ])
    return _md_table(["模块", "符号", "实现", "调用方", "判定", "说明"], rows)


def _dynamic_table(result: dict[str, Any]) -> str:
    by_id = {s["id"]: s for s in result["symbols"]}
    rows = []
    for edge in result.get("dynamic_edges", []):
        src = by_id.get(edge["src"])
        dst = by_id.get(edge["dst"])
        rows.append([
            (f"{src['module']}.{src['symbol']}:{edge['line']}" if src
             else f"{edge['src']}:{edge['line']}"),
            (f"{dst['module']}.{dst['symbol']}" if dst else edge["dst"]),
            "dynamic/getattr",
            edge["note"],
        ])
    return _md_table(["触发点", "真实被调用方", "类型", "确认依据"], rows)


def _top10(result: dict[str, Any]) -> str:
    by_id = {s["id"]: s for s in result["symbols"]}
    def m(module: str) -> Counter:
        return _module_counts(result, module)
    ag = m("app.runtime.asset_graph")
    am = m("app.runtime.attack_matrix")
    ex = m("app.runtime.exploration")
    vf = m("app.runtime.verifier")
    tc = m("app.runtime.tool_custom")
    tg = m("app.runtime.task_goals")
    ta = m("app.runtime.task_assets")
    tu = m("app.runtime.tool_usage")
    ap = m("app.agent.planner")
    sc = m("app.runtime.scheduler")
    isess = m("app.runtime.intent_session")
    iroll = m("app.runtime.intent_rollup")
    sk = m("app.skillpkg.skill_service")

    def stats(c: Counter) -> str:
        return f"R1={c['R1']} / R2={c['R2']} / R3={c['R3']} / R4={c['R4']}"

    blocks = [
        f"""### 1. 资产图与 AI 实际读取的是两张图（最高优先级）

**代码事实**：`runtime/asset_graph.py` 的 `AssetGraph` 为 {stats(ag)}；`runtime/asset_service.py:69-74`
创建进程级内存图，`routers/assets.py:95,106,129`、`traffic_boot.py:105,140`、`scopesentry.py:602,604`
会写/读它。`worker.py`、`reasoner.py` 无任何可执行 asset 引用；`service.py` 仅有注释
`service.py:70-73,1296`。与此同时，LLM 工具 `asset_graph_get` 走
`agent/pivot_tools.py:207-213 -> runtime/pivot.py:175-181` 读取 backend
`/api/internal/v1/tasks/{{task_id}}/asset-graph`；backend 的写入口
`InternalPivotController.java:92-100` 只由 `runtime/pivot.py:710-715` 的 pivot 执行路径写。

**影响**：traffic/enrich/API 写进 `AssetGraph` 的资产不会出现在 AI 的资产图中；AI 只能看到
pivot 自己写进 task-tree 的那部分图。`AssetGraph.build_relations` 等关系推理也不在 AI 链。
"""
,
        f"""### 2. ExplorationGraph 只接了意图/活动/token 的窄路径，资产-证据-发现血缘未接

**代码事实**：`ExplorationGraph` 共 {stats(ex)}。`service.py:1313-1323` 会调用
`add_intent/get_intent/claim_intent`；`fanout_merge.py:310` 通过 duck-typed
`getattr(graph, "add_fact")` 写事实，`token_spend` 也走并行归并。相反，
`add_asset`、`add_evidence`、`add_attempt`、`add_finding`、`link` 均为 R3（测试调用），
例如 `tests/test_exploration.py:59-64,751`；`add_intent` 虽为 R1，但
`service.py:1313` 的调用没有传 `anchors`（定义见 `exploration.py:722-731`），
`topology.py:559` 显式传的是 `None`，`intent_parallel.py:675,827` 只是形参透传；
生产代码没有给该参数非 None 的 anchors。

**影响**：主图能调度意图，却不能把资产、证据、尝试、finding 的 provenance 边连起来；
“资产锚定意图”和 lineage 查询在运行时缺失。
"""
,
        f"""### 3. 攻击矩阵 / MatrixBridge 完全不在 AI 决策链

**代码事实**：`runtime/attack_matrix.py` 为 {stats(am)}；`MatrixBridge` 为 R3（唯一测试调用
`tests/test_attack_matrix.py:408,412`）。`attack_matrix.py` 在生产代码只被
`asset_graph.py:1313-1315` 导入；`MatrixBridge` 定义于 `asset_graph.py:1329-1375`。
`worker.py` / `service.py` / `reasoner.py` 无调用。

**影响**：资产驱动的单元格生成、预算、领取/完成/放弃状态机都不会在当前 AI 主循环发生；
资产图再完整也不会驱动矩阵执行。
"""
,
        f"""### 4. 独立 Verifier 只在测试里，运行时确认只有 critic

**代码事实**：`runtime/verifier.py` 为 {stats(vf)}；`Verifier` 及 `verify/write_back/audit_trail`
均为 R3/R4，测试调用如 `tests/test_verifier.py:202,261`。`service.py:713,958` 调用的是
`runtime.critic`，没有 verifier 导入/调用；`worker.py` / `reasoner.py` 也无。

**影响**：干净上下文、只读重放、证据一致性核验和写回这一层没有进入生产推理循环；
模型自述与 finding 证据质量仍由 critic 的轻量规则把关。
"""
,
        f"""### 5. 自定义工具“能被路由到”但运行时执行链没有 custom 分支

**代码事实**：`manifest.py:46-56` 把 `custom_tool_manifests()` 合并进 `ToolRouter.manifests()`
（`tool_router.py:443-455`）；但 `runtime/executor.py:147` 直接
`invoke_tool(tool_name, args, ctx)`；`kernel/invoke.py:41-87` 只查 `get_spec`，没有 custom 分支，
非内置/未注册名会返回 `{{"error": "unknown tool: ..."}}`。处理 custom 的代码在
`agent/executor.py:75-84`，而运行时用的是 `runtime/executor.py`，不是
`agent/executor.execute_tool`。现有 custom 接线测试特意调用
`tests/test_custom_tools.py:766-779` 的 `agent.executor.execute_tool`。

**影响**：自定义工具会出现在 LLM 候选 manifest 中，却无法由当前 worker/service 执行；
`tool_custom.py` 为 {stats(tc)}，`run_custom_tool` 为 R2（API/legacy executor）。
另外 `ToolRouter.manifests()` 首次加载后缓存 `_manifests`，运行时注册可见性也不会自动刷新。
"""
,
        f"""### 6. 任务目标与任务资产绑定是 API-only，不进入决策上下文

**代码事实**：`task_goals.py` 为 {stats(tg)}（`TaskGoalStore` R2，唯一生产入口
`routers/runtime.py:1227-1262`）；`task_assets.py` 为 {stats(ta)}（`TaskAssetStore` R2，
`routers/runtime.py:1206-1217` 与 `task_views.py:251-254`）。`worker.py` / `reasoner.py` /
`tool_router.py` 中没有这些 store 的调用。

**影响**：用户在 UI 里设置的目标和资产范围被持久化了，但 LLM 的计划与下一步动作看不到它们。
"""
,
        f"""### 7. 工具用量计量不在 kernel/runtime 路径

**代码事实**：`tool_usage.py` 为 {stats(tu)}（无 R1）。`tool_usage_record` 的调用点只有
`agent/executor.py:82` 与 `routers/customtool_api.py:187`；`kernel/hooks.py` 的 after 只增加
进程内 `STATS`（`kernel/hooks.py:20-45`），不调用 `tool_usage_record`。

**影响**：主循环真实执行的内置工具调用没有进入 `tool_usage` 账本，UI 的 commands/usage
统计与按任务工具统计会与真实运行不一致。
"""
,
        f"""### 8. legacy agent planner/executor 与生产 worker 不是一条链

**代码事实**：legacy planner 已归档到 `reference/legacy/planner.py`，为 {stats(ap)}；`run_agent` 为 R3，测试调用
`reference/legacy/tests/test_intent_memory.py`，`run_agent_in_background` 为 R4；旧 `agent.planner`
在 app 内只被 `runtime/executor.py:32-59` 为了 `CORE_TOOL_NAMES` 导入，并非调用 run_agent。
`agent/executor.py` 的 `execute_tool` 为 R2（如 `routers/knowledge.py:52`）。
生产 worker 的规划器是 `service.py:34` 的 `app.intent.planner`，不是
`app.agent.planner`。

**影响**：文档中的 B2「planner constraints / 真实 agent planner」能力不能从该路径得出；
当前工具 handler 仍可经 kernel registry 进入 R1，但 agent planner/旧 executor 不是生产主链。
"""
,
        f"""### 9. scheduler / intent_session / intent_rollup 等 A1/B1 组件停在测试层

**代码事实**：`runtime/scheduler.py` 为 {stats(sc)}，`ParallelScheduler` 无生产调用方；
`worker.py` 导入的是 `intent_parallel`、`topology`，调度由自身的 tick/_engine_tick 实现。
`runtime/intent_session.py` 为 {stats(isess)}，`runtime/intent_rollup.py` 为 {stats(iroll)}；
二者均无 R1。`worker.py:744-785` 的 intent quota 是本文件内的记账，不是
`intent_rollup.IntentRollup`。

**影响**：意图会话隔离与意图级 token rollup 的已实现契约没有在生产循环生效；
如果依赖这些模块的隔离/配额语义，当前行为与测试证明的行为不一致。
"""
,
        f"""### 10. Skills / MCP discovery 管理面未接进工具 manifest

**代码事实**：`skillpkg/skill_service.py` 为 {stats(sk)}（全部 R2/R3/R4），只由
`routers/skillpkg_api.py` 调用；`app.mcp.discover` 8 个 R2 符号，无 R1；`ToolRouter.manifests()`
只合并 `kernel` 注册表和 `custom_tool_manifests`（`agent/manifest.py:46-56`），没有读取
skill 目录或 `mcp.discover` cache。`agent_registry` 保存 skills 可见性字段，但 worker 没有消费它。

**影响**：安装/发现/缓存能力存在且可 API 管理，但不会自动成为当前 AI 可调用的工具；
B17 的权重为 2443，按本报告口径该行运行时可达率为 0%。
"""
,
    ]
    return "\n".join(blocks)


def _make_report(result: dict[str, Any]) -> str:
    by_id = {s["id"]: s for s in result["symbols"]}
    counts = result["counts"]
    total = result["symbols_total"]
    completion = result["completion"]
    kinds = {
        k: Counter(s["verdict"] for s in result["symbols"] if s["kind"] == k)
        for k in ("class", "function", "method")
    }
    public_modules = len({s["module"] for s in result["symbols"]})
    def stats_for(module: str) -> str:
        c = _module_counts(result, module)
        return f"R1={c['R1']} / R2={c['R2']} / R3={c['R3']} / R4={c['R4']}"

    lines: list[str] = []
    w = lines.append
    w("# AIAS 全量 CALL-SITE 审计（2026-12-15）")
    w("")
    w(f"- 审计对象：`D:\\projects\\AIAS`，HEAD `{result.get('head', '')}`，"
      f"tag `{result.get('tag', '')}`。")
    w(f"- 范围：`ai-platform/app/` 的 {result['modules']} 个 `.py`，"
      f"`ai-platform/tests/` 的 {result['test_modules']} 个 `.py`。")
    w("- 交付物：本报告、`scripts/audit_callsite.py`、"
      "`reports/audit-callsite-2026-12-15.json`、"
      "`reports/audit-callsite-2026-12-15-symbols.md`（全量符号附卷）。")
    w("- 未修改生产代码；未 commit、未 push。")
    w("")
    w("## 0. 结论摘要")
    w("")
    w(f"- 公开符号共 **{total}** 个（class={sum(kinds['class'].values())}、"
      f"function={sum(kinds['function'].values())}、method={sum(kinds['method'].values())}）。")
    w(f"- 判定数量：**R1={counts['R1']}（{_pct(counts['R1']/total)}）**、"
      f"**R2={counts['R2']}（{_pct(counts['R2']/total)}）**、"
      f"**R3={counts['R3']}（{_pct(counts['R3']/total)}）**、"
      f"**R4={counts['R4']}（{_pct(counts['R4']/total)}）**。")
    w(f"- 按 26 行清单的权重与表内 100% 覆盖重算："
      f"**{completion['weighted_points']:.2f} / {completion['total_weight']} = "
      f"{_pct(completion['weighted_completion'])}**。"
      f"（排除无 Python 运行链符号的 B17 后为 "
      f"{_pct(completion['weighted_completion_excluding_b17'])}，仅作敏感性口径。）")
    w(f"- R4 中 {sum(1 for s in result['symbols'] if s.get('strict_isolated'))} 个符号连"
      "不可达生产调用/测试调用都没有；其余 R4 只被其他 R4 死代码调用。")
    w("- 关键结论：26 行表的 100% 是功能实现/测试/import 口径；它不能推出"
      "「AI 主循环真的调用」。最明显的是资产图、探索图血缘、攻击矩阵、Verifier、"
      "自定义工具执行、任务目标/资产、工具用量计量和 agent planner 的断点。")
    w("")
    w("## 1. 真实 AI 运行链路入口（代码确认）")
    w("")
    w("下表只列作为本审计 seed 的代码位置；`R1` 从这些入口沿调用图 BFS 得到。"
      "HTTP 路由本身记为 R2，只有它直接调用到的 service 函数在 R1 计算中另由 AI seed 覆盖。")
    w("")
    entry_rows = [
        ["`main.py:145-166`", "`lifespan`", "`RUNTIME_WORKER_ENABLED=1` 时构造 "
         "`RuntimeWorker()` 并 `start()`；开关默认 0（`worker.py:242-250`）。"],
        ["`runtime/worker.py:1641-1655`", "`run_forever` / `start`", "`start` 用 "
         "`asyncio.create_task(self.run_forever())`；循环调用 `tick()`。"],
        ["`runtime/worker.py:1078-1086,1175-1331`", "`tick` / `_tick_tasks` / `_process_task`",
         "`leader lease -> _tick_tasks -> task orchestrator filter -> _intent_plan -> "
         "runtime.step 或 _parallel_step`。"],
        ["`runtime/worker.py:1369-1417,1467-1519`", "`_intent_plan` / `_parallel_step`",
         "串行走 `runtime.step`；并行取 frontier 调 `step_many`，失败降级单步。"],
        ["`routers/runtime.py:136-151`", "`POST /api/v1/runtime/tasks/{task_id}/step`",
         "HTTP 手动触发入口；`_runtime().step(...)`。"],
        ["`runtime/service.py:565-600,595-1117`", "`ReasoningRuntime.__init__` / `step`",
         "`Reasoner`、`ToolRouter`、`Executor` 在 574-576 行注入；654 行决策、657 行路由、"
         "867 行执行。"],
        ["`runtime/service.py:1125-1284`", "`step_many`", "意图级并行；`FanOutRunner`、"
         "`intent_parallel` 与图归并；`fanout_merge.py:310` 写事实。"],
        ["`runtime/service.py:1476-1493`", "`_decide`", "`method = self.reasoner.decide`，"
         "带 `tried_actions` 签名适配后调用。"],
        ["`runtime/reasoner.py:1213-1314`", "`Reasoner.decide` / `_from_provider`",
         "构造 prompt、`llm.chat_json`、校验 `DecisionFrame`；工具选择结果随后进 router。"],
        ["`runtime/tool_router.py:443-455,469-612`", "`ToolRouter.manifests` / `route_detailed`",
         "manifest 来自 kernel registry + custom manifests；返回 top-k `RoutedTool`。"],
        ["`runtime/executor.py:83-175`", "`Executor.execute`", "校验 args 后调用 "
         "`invoke_tool`（147 行），再规范 observation。"],
        ["`kernel/invoke.py:41-87`；`kernel/types.py:89-96`", "`invoke_tool` / `ToolSpec.call`",
         "`get_spec -> policy chain -> spec.call -> handler`；这是唯一工具执行内核入口。"],
        ["`agent/executor.py:1500-1808,1814-1820`", "ToolSpec 注册表",
         "内置、utility、CTF、web、cloud、pivot、report 等 handler 由 `_register_tools` 注册。"],
    ]
    w(_md_table(["代码位置", "入口", "实测作用"], entry_rows))
    w("")
    w("判定口径（同一符号只取最优可达类别 R1 > R2 > R3 > R4）：")
    w("")
    w("- **R1 运行时可达**：从 worker/service/reasoner/tool_router 的调用链可达并执行；"
      "包括显式核对的动态注册（内核工具 handler、策略链、回调、`getattr`/module getter）。")
    w("- **R2 仅 API/数据管道**：只从 FastAPI 路由、lifespan 后台、traffic、enrich、同步、"
      "管理面等生产入口可达；没有 AI 决策链读取路径。")
    w("- **R3 仅测试**：无 R1/R2 路径，但从 pytest 测试/夹具调用链可达。")
    w("- **R4 孤立**：无 R1/R2/R3 路径；可能仍有来自其他 R4 死代码的直接调用，"
      "这类情况在表中明确标注 `direct_prod`，不混同于「完全没有引用」。")
    w("")
    w("脚本口径：只把 `public` 定义为不以 `_` 开头；"
      "私有类的方法不作为公开符号计入（但仍在调用图中），"
      "嵌套函数不单列（其调用归并到外层函数）。模块总数含无公开符号的 `__init__.py`/常量模块。")
    w("")
    w("## 2. 调用图与动态分发复核")
    w("")
    w(f"脚本路径 `scripts/audit_callsite.py`；本次构建：{result['nodes']} 个调用节点、"
      f"{result['edges']} 条边（含 callback-ref 与 4 条显式 duck-typed 边）、"
      f"{result['symbols_total']} 个公开符号；R1 seed {len(result['r1_seeds'])} 个、"
      f"R2 seed {len(result['r2_seeds'])} 个、pytest seed {result['test_seeds']} 个。")
    w("")
    w("静态解析处理 `import` / `from ... import` / 相对导入、模块别名、类方法、"
      "`self.attr = Class()` 构造属性、参数/返回/变量注解与返回值中的实例、lazy module getter、"
      "字面量 `getattr`、方法引用、回调实参。对动态分发逐项确认如下（不是按名字 grep 猜）：")
    w("")
    dynamic_rows = [
        ["内核工具表", "`agent/executor.py:1500-1808` 生成 `_TOOL_SPECS`，"
         "`agent/executor.py:1814-1820` 幂等 `register`；`kernel/registry.py` 的 "
         "`get_spec/ensure_builtins` 懒加载；`agent/tools.py:920-928` 单独注册 `authz_compare`。",
         "LLM 选出的 tool name -> `Reasoner`/`ToolRouter` -> `service.py:657/867` -> "
         "`runtime/executor.py:147` -> `invoke_tool` -> `get_spec` -> `ToolSpec.call` -> handler。",
         f"脚本从实际 handler 表/字面 ToolSpec 解析并 seed {sum(1 for s in result['symbols'] if s.get('r1_seed_reason') == 'kernel.ToolSpec handler (registry dispatch)')} 个公开 handler；"
         "内核分发为 R1。"],
        ["策略链", "`kernel/policy.py:649-668` 构造 Scope/ReadOnly/Budget/Egress，"
         "`KERNEL_APPROVAL_ENABLED=1` 时追加 `ApprovalPolicy`。",
         "`kernel/invoke.py` 在 `spec.call` 前逐个 `await stage.check(inv)`（41-87 行）。",
         "Scope/ReadOnly/Approval/Budget/Egress 的 `check` 共 6 个方法作为 R1 seed；"
         "审批默认关闭的配置不影响「可达」，但影响运行时是否生效。"],
        ["FastAPI 路由/中间件", "`main.py:335-559` `_register_routers` 静态 import 与 "
         "`__import__` 动态挂载；路由函数由装饰器注册。",
         "HTTP 请求由 FastAPI 调用；中间件通过 `app.middleware('http')(func)` 传参"
         "（`main.py:261-263,314-315,322-323`）。",
         "脚本把路由函数与 lifespan 作为 R2 seed；callback 实参也加边，因此中间件归 R2。"],
        ["`asyncio.create_task`", "`worker.py:1655` `self.task = create_task(self.run_forever())`；"
         "`main.py:160-163` 启动 worker。",
         "事件循环调度协程；`run_forever` 内 `await self.tick()`。",
         "静态调用参数已包含 `run_forever()` 的 Call，不依赖外部名字解析。"],
        ["方法引用与 `getattr`", "`service.py:1485` `method = self.reasoner.decide`；"
         "`worker.py:1480` `step_many = getattr(self.runtime, 'step_many', None)`；"
         "`pivot_tools.py:21-26` lazy module getter。",
         "局部变量后调用；`getattr` 的字面量属性；module getter 被调用后取属性。",
         "脚本解析上述字面量/模块返回；`pivot` 的 17 个运行方法因此进入 R1。"],
        ["回调注入", "`service.py` 的嵌套 `execute` 传给 `FanOutRunner`；"
         "`fanout_merge.py:310,266` 对图做 duck-typed `getattr`。",
         "`FanOutRunner`/归并器回调；`SerializedGraph -> IntentWriter -> ExplorationGraph`。",
         "callback-ref 边 + 4 条显式 duck-typed 边（见下表）；`add_fact`/`token_spend` 归 R1，"
         "`add_asset/add_evidence/add_finding` 仍为 R3。"],
        ["自定义工具", "`agent/manifest.py:46-56` 合并 `custom_tool_manifests()`；"
         "`agent/executor.py:75-84` 有 custom 分支。",
         "`runtime/executor.py:147 -> kernel/invoke.py:41-87`。",
         "自定义工具**未**接入：kernel 无 custom 分支，运行时走不到 "
         "`agent.executor.execute_tool`。这是第 5 项缺口。"],
        ["agent planner / 旧 executor", "`agent/planner.py` 通过 `app.agent.planner` 导入；"
         "`agent/executor.py` 的 `execute_tool`。",
         "没有生产 worker/router 调用 `run_agent`；仅测试/基准直接调用。",
         "`run_agent` R3、`run_agent_in_background` R4；`execute_tool` R2。"
         "生产规划器是 `app.intent.planner`（`service.py:34`）。"],
        ["Skills / MCP discovery", "`routers/skillpkg_api.py` 与 `routers/mcp_tools_api.py` "
         "管理存储；`mcp/discover.py` 缓存。",
         "HTTP 请求管理；`ToolRouter.manifests()` 只读 registry 与 custom manifest。",
         "无 R1 注册边；SkillService / MCP cache 为 R2。B17 的 skills/ 目录没有被 app 代码引用。"],
    ]
    w(_md_table(["动态点", "谁注册", "谁触发", "本次确认"], dynamic_rows))
    w("")
    w("显式 duck-typed 边：")
    w("")
    w(_dynamic_table(result))
    w("")
    w("**静态方法边界**：脚本不执行应用代码，也不运行 pytest；它验证的是"
      "「从声明入口出发、按当前 AST 与已确认动态规则可达」。"
      "因此 R1 是运行时可达性的强证据，但不等于特定环境变量/分支一定执行；"
      "R3/R4 符号也不能凭测试绿反推已接线。")
    w("")
    w("## 3. 全量分类结果")
    w("")
    w("### 3.1 数量与类型")
    w("")
    w(f"- 模块：解析 {result['modules']} 个 app 模块，其中 {public_modules} 个含公开符号；"
      f"另有 {result['test_modules']} 个测试模块参与可达性反推。")
    kind_rows = []
    for kind in ("class", "function", "method"):
        c = kinds[kind]
        kind_rows.append([kind, sum(c.values()), c["R1"], c["R2"], c["R3"], c["R4"]])
    w("")
    w(_md_table(["符号类型", "总数", "R1", "R2", "R3", "R4"], kind_rows))
    w("")
    w("全量公开符号逐条列在附卷 `reports/audit-callsite-2026-12-15-symbols.md`，"
      "同样包含模块 | 符号 | 实现(file:line) | 调用方(file:line) | 判定 | 证据。"
      "正文只展开 R3、R4 全表和 R2 数据管道子表，符合「只列值得注意的」口径。")
    w("")
    w("### 3.2 R2 中只数据管道写、AI 决策不读")
    w("")
    w("下面先列 40 个数据管道/管理面模块（只统计其中判 R2 的符号），"
      "再列关键 R2 符号。它们的 R2 判定依据是：有生产入口但只在 API/管道侧，"
      "无 R1 路径；完整逐符号调用方见附卷。")
    w("")
    w(_data_only_module_table(result))
    w("")
    w(_key_r2_table(result))
    w("")
    r2_data = [s for s in result["symbols"]
               if s["verdict"] == "R2"
               and s["module"].startswith(DATA_ONLY_PREFIXES)]
    w("#### 3.2.1 R2 数据管道全表")
    w("")
    w(f"共 {len(r2_data)} 个 R2 公开符号（按 DATA_ONLY_PREFIXES 过滤，"
      "完整列出，不省略）；这些符号只从 API/管道/管理面可达，AI 决策链不读取。")
    w("")
    w(_symbol_table(result, r2_data, "R2"))
    w("")
    w("补充：上表 `runtime/asset_graph.py` 的 R1 仅涉及类型/校验辅助（被 intercept "
      "校验引用），不是资产图的 upsert/read/relation 主路径；这些方法没有因为模块被 import "
      "而获得 R1。")
    w("")
    w("### 3.3 R3 全表（仅测试可达）")
    w("")
    r3 = [s for s in result["symbols"] if s["verdict"] == "R3"]
    w(f"共 {len(r3)} 个。`调用方` 列优先给测试直接调用点；若符号只经测试链间接到达，"
      "显示 `tests 链`并在证据列给出末端路径。")
    w("")
    w(_symbol_table(result, r3, "R3"))
    w("")
    w("### 3.4 R4 全表（无 R1/R2/R3 可达路径）")
    w("")
    r4 = [s for s in result["symbols"] if s["verdict"] == "R4"]
    w(f"共 {len(r4)} 个；其中严格零直接生产/测试调用 {sum(1 for s in r4 if s.get('strict_isolated'))} 个，"
      f"其余 {sum(1 for s in r4 if not s.get('strict_isolated'))} 个只有其他 R4 死代码调用。")
    w("")
    w(_symbol_table(result, r4, "R4"))
    w("")
    w("## 4. 26 行运行时可达率与重算完成度")
    w("")
    w("行集合来自 `docs/ARTEX-COVERAGE-CHECKLIST.md` 的 AIAS 对应列加清单内明确复用的别名："
      "A4/B5 共用 intercept+policy，A6/B4 共用 notify，A8/B7 共用 sidequestion/chat，"
      "A9/B6 共用 selfupdate，A7/B9 共用 llmrec，A7/B10 共用 providers，"
      "A5 同时纳入 traffic/enrich。同一符号可在多行计分，这与清单的 26 行分母一致。"
      "B16 权重为 0；B17 是 `skills/` 包而非 app Python 符号，按 26 行口径记 0% 并在敏感性口径中单列。")
    w("")
    row_rows = []
    for row in result["rows"]:
        c = row["counts"]
        row_rows.append([
            row["id"], row["name"], row["weight"], f"{row['coverage']*100:.0f}%",
            row["symbols"], c["R1"], c["R2"], c["R3"], c["R4"],
            _pct(row["runtime_rate"]),
            _pct(row["coverage_x_reachability"]),
            f"{row['weighted_points']:.2f}",
        ])
    w(_md_table(
        ["行", "模块", "权重", "表内覆盖", "符号数", "R1", "R2", "R3", "R4",
         "运行时可达率", "覆盖×可达率", "加权点"],
        row_rows,
    ))
    w("")
    w(f"- 权重合计 **{completion['total_weight']}**（与清单 C 行 64 970 一致）。")
    w(f"- 重算：**Σ(权重 × 表内覆盖 × 运行时可达率) = "
      f"{completion['weighted_points']:.2f} / {completion['total_weight']} = "
      f"{_pct(completion['weighted_completion'])}**。")
    w(f"- 敏感性：排除 B17（skills 非 app Python）后为 "
      f"{_pct(completion['weighted_completion_excluding_b17'])}（分母 "
      f"{completion['no_b17_weight']}）。")
    w(f"- 覆盖率口径不是 0%：如果只看「R1+R2」，公开符号有 "
      f"{counts['R1']+counts['R2']}/{total} = {_pct((counts['R1']+counts['R2'])/total)}；"
      "这恰好说明「有生产代码接入」不等于「AI 决策链读取」。")
    w("")
    w("## 5. 最严重的 10 个缺口（按对 AI 能力的影响排序）")
    w("")
    w(_top10(result))
    w("")
    w("### 其他值得注意但不能挤进前十的项")
    w("")
    w("- `runtime/tree_feedback.py` 6 个公开符号全部 R3；目标树反馈/verdict 写回未进入生产循环。")
    w("- `agent/report.py` 的 5 个符号 R3 + 1 个 R4，旧报告增强链未接；"
      "生产报告工具 `agent/report_tools.py` 是 R1，走 `app.report`。")
    w("- `runtime/task_views.py`、`runtime/rerun.py`、`runtime/task_control.py` 等 API 面"
      "多为 R2；它们提供人可操作的控制面，不属于 AI 读取。")
    ipc = _module_counts(result, "app.runtime.intent_parallel")
    w(f"- `runtime/intent_parallel.py` 的 {sum(ipc.values())} 个公开符号中仅 {ipc['R1']} 个 R1，"
      "不少状态机辅助/测试路径只在测试；但并行主路径与 `FanOutRunner` 已在 R1。")
    w("- 完整 R3/R4 明细见 §3.3/§3.4，不在这里重复。")
    w("")
    w("## 6. 门禁盲区：`c_WIRING` 为什么没抓到")
    w("")
    w("实现位于 `scripts/acceptance_gate.py`：")
    w("")
    w("- `CORE_FILES` 631-687 与 `CORE_PACKAGES` 689-694 是固定清单；"
      "`runtime/scheduler.py`、`runtime/verifier.py`、`runtime/tree_feedback.py`、"
      "`runtime/intent_session.py`、`runtime/intent_rollup.py` 等不在文件清单。")
    w("- `_importers` 698-724 只用正则找 `import/from` 或 `mod.attr` 的文本；"
      "因此「被 import」就算有连线，不要求调用，更不要求从 AI 入口可达。")
    w("- `c_WIRING` 727-758 对 `CORE_FILES` 只检查有任意 importer；对 package 只要求"
      "包内任意一个文件被外部 import。它返回 PASS 只证明"
      "「N files + M packages wired」，不证明 call-site。")
    w("- 所以：`asset_graph.py` 被 `asset_service` import，`attack_matrix` 被 "
      "`asset_graph` 末尾 import，`tool_custom/tool_usage` 被 router/agent import，"
      "都会 PASS；`asset_graph_get` 读的是另一张 backend 图、custom tool 在 kernel "
      "没有 handler、scheduler 完全没被 import，这些都不是 WIRING 的判定对象。")
    w("- `c_WIRING` 也刻意不检查测试（只扫 app 的 importer），因此测试能证明调用，"
      "不能给生产可达性背书。")
    w("")
    w("`docs/ARTEX-COVERAGE-CHECKLIST.md:3` 把 WIRING 当作「模块没有任何生产代码 "
      "import/调用」的机器判定；但实现只能证明 import/属性文本，不能证明 call-site "
      "或 AI 决策链读取。")
    w("")
    w("## 7. 建议的 CALL-SITE 门禁设计（只设计，未改 gate）")
    w("")
    w("建议新增独立门禁 `c_CALLSITE`，不要改写现有 `c_WIRING` 的既有语义：")
    w("")
    w("1. **输入固定化**：入口清单（worker tick、`ReasoningRuntime.step/step_many`、"
      "`Reasoner.decide`、`ToolRouter.route_detailed`、`Executor.execute`、"
      "`kernel.invoke_tool`、`main.lifespan`）与核心能力契约表版本化，禁止以现有函数名模糊搜索代入口。")
    w("2. **复用真实调用图**：使用本脚本的 import/from-import、属性调用、类构造、"
      "`getattr` 字面量、`asyncio.create_task`、回调实参、lazy module getter、"
      "duck-typed `getattr(graph, ...)` 规则；动态注册表必须绑定到真实 handler 表，"
      "并断言 handler 函数被 kernel 注册与 `ToolRouter.manifests()` 看到。")
    w("3. **四类结果不混用**：每个 core symbol 输出 R1/R2/R3/R4 与最短证据路径；"
      "R1 只看 AI seed，R2 只看 HTTP/数据管道 seed，R3 只看 pytest seed。"
      "门禁阈值先按关键契约而非「所有名字都必须 R1」：例如要求资产图/矩阵/Verifier/"
      "custom dispatch/tool_usage/task_goals 至少存在一条 R1 路径，或明确登记为"
      "「仅 API，AI 不读」的设计决定。")
    w("4. **关键断点必须机器断言**："
      "`ToolRouter` 选中 custom 名 -> `invoke_tool` 能解析到 custom executor 或返回"
      "配置错误而非 unknown；`tool_usage_record` 在 kernel post-hook 或等价 runtime "
      "钩子；`asset_graph_get` 与 AssetGraph 写入共享同一数据源；`Verifier.verify` "
      "在确认/finding 路径；`task_goals/task_assets` 被 `service._build_context`/"
      "reasoner 读取。每条断言绑定 file:line 与 owner。")
    w("5. **防止假绿**：WIRING 的 import 检查可作为二级卫生项；CALL-SITE 必须独立失败。"
      "任何只被测试调用的核心模块要输出 `R3` 失败并列出测试路径，不能以"
      "「单元全绿 + 被 router import」抵消。")
    w("6. **输出可复跑**：门禁产出 `reports/callsite.json`（或 JSONL）含代码路径、"
      "判定、最短路径、动态规则命中；与基线 diff，禁止仅写人工总结。"
      "对动态规则做 fixture 测试，避免解析盲区。")
    w("")
    w("## 8. 之前「100% / 对等 / 更强」哪些说法被证伪")
    w("")
    claim_rows = [
        ["`docs/RELEASE-9.0.md:14,18`：`64 970 / 64 970 = 100%`；"
         "`docs/PROGRESS.md:11`：真实 100.0%；`docs/BUILD-LEDGER.md:2876`：26 行全部 100%。",
         "这些是静态功能/测试/import 完成度口径；本审计以 AI 运行链口径重算为 "
         f"{_pct(completion['weighted_completion'])}，公开符号 R1 仅 {_pct(counts['R1']/total)}。",
         "作为「全部 AI 功能已接入运行链」的表述被证伪；作为功能实现覆盖分数本身不被否定。"],
        ["`docs/PROGRESS.md:109`：接线率口径是「模块在 WIRING 里不是孤儿 -> 1」。",
         "`acceptance_gate.py:698-758` 只做 import/属性文本扫描，且只覆盖固定 CORE 清单；"
         "scheduler/verifier/tree_feedback 等不在其中。",
         "「接线 12/12 / 零孤儿」不能支持「AI 主循环已调用」；这是门禁定义限制，不是实现细节。"],
        ["`docs/ARTEX-COVERAGE-CHECKLIST.md` A5（第 14 行）把 `asset_graph` `attack_matrix` "
         "`traffic` `enrich` 计入 100%；A7（第 16 行）把 `customtool`/`tool_usage` 计入 100%。",
         f"attack_matrix {stats_for('app.runtime.attack_matrix')}；asset_graph 的矩阵桥是 R3；"
         f"custom run 是 R2、tool_usage：{stats_for('app.runtime.tool_usage')}。",
         "A5/A7 的「对等 100%」只描述存在/测试/import；运行时调用不成立。"],
        ["`docs/ARTEX-COVERAGE-CHECKLIST.md` B2（第 25 行）声称 planner 约束注入/agent 对等，"
         "B11（第 34 行）把 evidence 计为 100%。",
         f"agent.planner {stats_for('app.agent.planner')}；runtime.verifier "
         f"{stats_for('app.runtime.verifier')}；service 用的是 runtime.critic。",
         "B2 planner 旧链与 B11 Verifier 运行链的「对等」不成立；agent tool handler 仍有 R1。"],
        ["`docs/RELEASE-9.0.md:114`：「是否强于 ARTEX 需 benchmark 对比」；"
         "`docs/ARTEX-PARITY-MATRIX.md:206` 定义「更强的功能 = 每个字段/方法都在并增加」；"
         "`docs/CUT-LIST-AUDIT.md:39` 对 evidence 写「AIAS 更强」。",
         "本审计只证明实现存在与调用关系；evidence 的 Verifier 不在 AI 链、adapter 只在 API，"
         "不能推出端到端更强。",
         "「强于 ARTEX」最多是字段/模块数量口径，未被运行链证据支持；"
         "其余「更强」仍需 benchmark，本次没有宣称。"],
        ["`docs/ARTEX-COVERAGE-CHECKLIST.md:51` C 行写 66.4%，而同一清单每行又写 100%。",
         "该文件自身同时保留了之前的总账/分数；本次重算只以 26 行 AIAS 映射和代码调用图为准。",
         "文档数字不是单一自洽证据；不能用 100% 行值覆盖 C 行或反向亦然。"],
    ]
    w(_md_table(["原说法/位置", "代码事实", "判断"], claim_rows))
    w("")
    w("严格地说：**「26 行功能实现覆盖 100%」这个静态口径没有被本报告否定；"
      "被否定的是把它解释成「真实 AI 运行链路 100%/对等/更强」的推论。**")
    w("")
    w("## 9. 复跑与证据")
    w("")
    w("```powershell")
    w("cd D:\\projects\\AIAS")
    w("$env:PYTHONIOENCODING='utf-8'")
    w("python scripts\\audit_callsite.py --print-summary")
    w("```")
    w("")
    w("脚本读取 `ai-platform/app` / `ai-platform/tests` 的 AST，构建调用图，"
      "写出 JSON、本报告和全量符号附卷；不会修改生产代码、不会 commit/push。"
      "本次审计的所有分类、路径与计数都可在 JSON 中复核。")
    w("")
    w("附卷：`reports/audit-callsite-2026-12-15-symbols.md`（全部 5280 个公开符号）。")
    return "\n".join(lines) + "\n"


def _make_symbol_appendix(result: dict[str, Any]) -> str:
    lines = [
        "# AIAS CALL-SITE 审计附卷：全量公开符号",
        "",
        f"HEAD `{result.get('head', '')}` / tag `{result.get('tag', '')}`。"
        "本文件由 `scripts/audit_callsite.py` 生成。",
        "",
        "判定口径见主报告 `docs/AUDIT-CALLSITE-2026-12-15.md`。"
        "R4 可能含来自其他 R4 死代码的直接调用，"
        "`direct_prod` 字段在证据列标出；严格无直接调用/测试调用的数量另见主报告。",
        "",
        _symbol_table(result, result["symbols"]),
        "",
    ]
    return "\n".join(lines)


def write_markdown(result: dict[str, Any], report_path: pathlib.Path,
                   appendix_path: pathlib.Path) -> None:
    report_path.parent.mkdir(parents=True, exist_ok=True)
    appendix_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(_make_report(result), encoding="utf-8")
    appendix_path.write_text(_make_symbol_appendix(result), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", default=str(DEFAULT_JSON))
    parser.add_argument("--report", default=str(DEFAULT_REPORT))
    parser.add_argument("--appendix", default=str(DEFAULT_APPENDIX))
    parser.add_argument("--no-report", action="store_true")
    parser.add_argument("--print-summary", action="store_true")
    args = parser.parse_args()
    result = analyze()
    out = pathlib.Path(args.json)
    if not out.is_absolute():
        out = ROOT / out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"wrote {out}")
    if not args.no_report:
        report_path = pathlib.Path(args.report)
        appendix_path = pathlib.Path(args.appendix)
        if not report_path.is_absolute():
            report_path = ROOT / report_path
        if not appendix_path.is_absolute():
            appendix_path = ROOT / appendix_path
        write_markdown(result, report_path, appendix_path)
        print(f"wrote {report_path}")
        print(f"wrote {appendix_path}")
    if args.print_summary:
        print(_summary(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
