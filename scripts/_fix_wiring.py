"""Fix WIRING: same-directory imports ARE wiring; only the package's own __init__ is not."""
import pathlib

gp = pathlib.Path(r"D:\projects\AIAS\scripts\acceptance_gate.py")
g = gp.read_text(encoding="utf-8")

start = g.find("CORE_FILES = [")
end = g.find("def c_S8_01():")
if start == -1 or end == -1:
    raise SystemExit("anchors not found")

NEW = '''CORE_FILES = [
    "runtime/asset_graph.py", "runtime/asset_dsl.py", "runtime/exploration.py",
    "runtime/compaction.py", "runtime/coldgraph.py", "runtime/payload_index.py",
    "providers/provider_pool.py",
]
CORE_PACKAGES = [
    "notify", "traffic", "intercept", "enrich", "selfupdate", "sidequestion", "llmrec",
]


def _importers(mod: str, self_path: pathlib.Path | None = None,
               skip_prefix: str = "") -> list[str]:
    """Files importing `mod`. Same-directory imports count as wiring."""
    out = []
    for q in APP.rglob("*.py"):
        if self_path is not None and q == self_path:
            continue
        rel = str(q.relative_to(APP)).replace("\\\\", "/")
        if skip_prefix and rel.startswith(skip_prefix):
            continue
        try:
            s = q.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        if re.search(rf"(from|import)\\s+[\\w.]*\\b{re.escape(mod)}\\b", s):
            out.append(rel)
    return out


def c_WIRING():
    """Every core module/package must be imported from outside its own file/package.

    Same-directory import is real wiring; only a package's own __init__.py
    re-export does not count. Existence gates cannot see dead code.
    """
    orphans = []
    for rel in CORE_FILES:
        p = APP / rel
        if not p.exists():
            continue
        # exclude only the sibling __init__.py of the same package
        sib_init = p.parent / "__init__.py"
        skip = str(sib_init.relative_to(APP)).replace("\\\\", "/") if sib_init.exists() else ""
        hits = [h for h in _importers(p.stem, self_path=p, skip_prefix=skip + "|") if h != skip]
        if not hits:
            orphans.append(rel)
    for pkg in CORE_PACKAGES:
        d = APP / pkg
        if not d.exists():
            continue
        wired = False
        for p in d.rglob("*.py"):
            hits = [h for h in _importers(p.stem, skip_prefix=pkg + "/") if not h.endswith("__init__.py")]
            if hits:
                wired = True
                break
        if not wired:
            orphans.append(pkg + "/")
    if orphans:
        return FAIL, f"orphan modules (built but never imported): {orphans}"
    return PASS, f"{len(CORE_FILES)} files + {len(CORE_PACKAGES)} packages wired"


'''
g = g[:start] + NEW + g[end:]
gp.write_text(g, encoding="utf-8", newline="\n")
print("rewritten")
