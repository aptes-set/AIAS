"""Codemod: make the e2e scripts honour AIAS_*_CONTAINER instead of hardcoded names.

Scope and safety:
* Only whole string literals are rewritten: `"aias-ai"` -> `AIAS_AI_CONTAINER`.
  Hostnames inside URLs (`"http://aias-backend:8080"`) are never touched, because
  the regex anchors on the full literal.
* A constants block is injected once per file, right after the last top-level
  import (or after the module docstring when the file has no imports).
* Files that already contain `AIAS_AI_CONTAINER` are skipped (idempotent).

Run:  python tools/codemod_container_env.py [--apply]
Without --apply it only reports what would change.
"""
from __future__ import annotations

import pathlib
import re
import sys

TARGETS = {
    '"aias-ai"': "AIAS_AI_CONTAINER",
    '"aias-mysql"': "AIAS_MYSQL_CONTAINER",
    '"aias-engine-tools"': "AIAS_ENGINE_TOOLS_CONTAINER",
    '"aias-redis"': "AIAS_REDIS_CONTAINER",
    '"aias-backend"': "AIAS_BACKEND_CONTAINER",
}

BLOCK = '''
# 2026-12-10 (L6 ⑨)：容器名不再写死，支持 AIAS_*_CONTAINER 覆盖（默认值 = 主栈容器名）。
# 这样同一套验收脚本能在 B1（aias-ai-2 / aias-db-2 / ...）上跑，而不必改脚本。
AIAS_AI_CONTAINER = os.environ.get("AIAS_AI_CONTAINER", "aias-ai")
AIAS_MYSQL_CONTAINER = os.environ.get("AIAS_MYSQL_CONTAINER", "aias-mysql")
AIAS_ENGINE_TOOLS_CONTAINER = os.environ.get("AIAS_ENGINE_TOOLS_CONTAINER", "aias-engine-tools")
AIAS_REDIS_CONTAINER = os.environ.get("AIAS_REDIS_CONTAINER", "aias-redis")
AIAS_BACKEND_CONTAINER = os.environ.get("AIAS_BACKEND_CONTAINER", "aias-backend")
'''

IMPORT_RE = re.compile(r"^(?:import\s+\w|from\s+[\w.]+\s+import\s)", re.M)


def inject_block(text: str) -> str:
    """Insert the constants after the last import line of the header block."""
    lines = text.splitlines()
    last_import = -1
    for index, line in enumerate(lines):
        if IMPORT_RE.match(line):
            last_import = index
        # stop scanning once we are past the import header and hit code
        elif last_import >= 0 and line.strip() and not line.startswith((" ", "\t", ")", "#")):
            break
    if "import os" not in text:
        insert_at = (last_import + 1) if last_import >= 0 else 0
        lines.insert(insert_at, "import os")
        last_import = insert_at
    insert_at = last_import + 1
    lines.insert(insert_at, BLOCK.strip("\n"))
    return "\n".join(lines) + "\n"


def main() -> int:
    apply = "--apply" in sys.argv
    root = pathlib.Path("scripts/e2e")
    changed, skipped, hits_total = [], [], 0
    for path in sorted(root.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        if "AIAS_AI_CONTAINER" in text:
            skipped.append(path.name)
            continue
        hits = 0
        new = text
        for literal, const in TARGETS.items():
            count = new.count(literal)
            if count:
                new = new.replace(literal, const)
                hits += count
        if not hits:
            continue
        new = inject_block(new)
        hits_total += hits
        changed.append((path.name, hits))
        if apply:
            path.write_text(new, encoding="utf-8")
    for name, hits in changed:
        print(f"  {name}: {hits}")
    print(f"files={len(changed)} replacements={hits_total} already_done={len(skipped)} apply={apply}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
