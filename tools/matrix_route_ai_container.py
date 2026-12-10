"""Codemod: route every `docker exec ... aias-ai ...` matrix item through scripts/e2e/in_ai.ps1.

Why: matrix commands are static strings; hardcoding the AI container name is what kept
the stage-level L6 ⑨ (B1) runs impossible. The wrapper reads AIAS_AI_CONTAINER.

Rewrite shape:
    docker exec -w /app -e PYTHONPATH=/app [-e K=V ...] aias-ai <inner>
->  powershell -NoProfile -ExecutionPolicy Bypass -File scripts/e2e/in_ai.ps1 \
        -Command '<inner>' [-Env 'K=V,...']

`expect` blocks are untouched, so no assertion is weakened. Run with --apply to write.
"""
from __future__ import annotations

import json
import pathlib
import re
import sys

MATRIX = pathlib.Path("docs/acceptance/matrix.json")
PATTERN = re.compile(r"^docker exec (?P<flags>.*?)\baias-ai\b\s+(?P<inner>.+)$")


def rewrite(command: str) -> tuple[str, str] | None:
    match = PATTERN.match(command.strip())
    if not match:
        return None
    flags = match.group("flags") or ""
    inner = match.group("inner").strip()
    env_pairs = [value for value in re.findall(r"-e\s+([A-Za-z_][A-Za-z0-9_]*=[^\s]*)", flags)]
    keep = [pair for pair in env_pairs if pair.split("=", 1)[0] not in ("PYTHONPATH", "PYTHONIOENCODING")]
    new = ("powershell -NoProfile -ExecutionPolicy Bypass -File scripts/e2e/in_ai.ps1 "
           f"-Command '{inner}'")
    if keep:
        new += f" -Env '{','.join(keep)}'"
    return command, new


def main() -> int:
    apply = "--apply" in sys.argv
    data = json.loads(MATRIX.read_text(encoding="utf-8"))
    changed = []
    for stage in data["stages"]:
        for item in stage.get("items") or []:
            command = item.get("command") or ""
            result = rewrite(command)
            if not result:
                continue
            before, after = result
            changed.append((stage["name"], item["id"], before, after))
            if apply:
                item["command"] = after
    for name, item_id, before, after in changed:
        print(f"{name}/{item_id}: {after[:110]}")
    print(f"items={len(changed)} apply={apply}")
    if apply:
        data["updated_at"] = "2026-12-10"
        MATRIX.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
