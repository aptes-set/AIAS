"""Revert the P9 report-seed patch.

Why: seeding a real report made P9-01 *worse* — the seeded task made
`tasks empty state visible (real empty data)` fail (48 PASS / 2 FAIL vs 49/1 before),
and the drawer check still failed. So the seed is not the right fix; P9-01 needs a
different approach (the reports list probably needs a *finalized* task, and the empty
state must stay empty). Reverting keeps the stage honest.
"""
from __future__ import annotations

import pathlib

PATH = pathlib.Path("scripts/e2e/verify_p9_ui.py")


def main() -> int:
    text = PATH.read_text(encoding="utf-8")
    changed = False

    for needle in ("    cleanup_seeded()\n", "    seed_report()\n"):
        if needle in text:
            text = text.replace(needle, "", 1)
            changed = True
    if "SEEDED_TASKS: list[str] = []\n" in text:
        text = text.replace("SEEDED_TASKS: list[str] = []\n", "", 1)
        changed = True
    start = text.find("def seed_report() -> str:")
    end = text.find("def record(item_id: str")
    if 0 <= start < end:
        text = text[:start] + text[end:]
        changed = True
    PATH.write_text(text, encoding="utf-8")
    print("reverted" if changed else "nothing to revert")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
