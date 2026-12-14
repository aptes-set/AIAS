"""loc.py -- the ONLY sanctioned line counter.

Why this file exists
--------------------
On this host, PowerShell-based counting under-reads files that contain multi-byte
(CJK) content:

    file                       LF (=truth)   .Count   -Raw.Split
    agent/planner.go                473        416       416
    agent/tools.go                 2054       1992      1992
    agent/compaction.go             548        533       533
    db/exploration.go              2021       1996      1996
    agent/worker.go                 535        495       495
    PLAN-MASTER-2026-12-14-v2.md    398        350       350
    skills/api-recon/SKILL.md       425        356       356

Note that .Count and -Raw.Split agree with EACH OTHER while both disagree with the
byte truth. Cross-checking one bad method against the other therefore "passes".
That is why this script never trusts a second PowerShell reading: it compares the
Python result against the only other independent definition -- the LF byte count.

Contract (PLAN-MASTER sec 0.1, rev3)
------------------------------------
    truth        = number of b"\\n" bytes  (files here use pure LF; CR/CRLF verified 0)
    cross-check  = len(text.splitlines())
    both must be equal, otherwise this script exits non-zero WITHOUT printing a count

Usage
    python scripts/loc.py PATH [PATH...]
    python scripts/loc.py --dir DIR --ext .py .go .md
    python scripts/loc.py --json PATH

Exit codes
    0 = all measured and consistent
    1 = inconsistency (refuse to report), or unreadable file
    2 = bad arguments (incl. any attempt to request a PowerShell method)
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

USAGE = (
    "usage: loc.py PATH... | --dir DIR --ext .py .md | --json PATH...\n"
    "  truth = LF byte count; cross-check = splitlines(); both must match."
)


def measure(path: Path) -> dict:
    """Return {bytes, lf, splitlines, ok}. Raises on unreadable/undecodable."""
    raw = path.read_bytes()
    lf = raw.count(b"\n")
    text = raw.decode("utf-8", errors="strict")
    splitlines = len(text.splitlines())
    # splitlines() also splits on CR/VT/FF/LS/PS/NEL. Those would make it larger than
    # LF; report the components so a mismatch is diagnosable instead of mysterious.
    extra = {
        "lone_cr": raw.count(b"\r") - raw.count(b"\r\n"),
        "vt": raw.count(b"\x0b"),
        "ff": raw.count(b"\x0c"),
        "ls": text.count("\u2028"),
        "ps": text.count("\u2029"),
        "nel": text.count("\u0085"),
    }
    return {
        "file": str(path),
        "bytes": len(raw),
        "lf": lf,
        "splitlines": splitlines,
        "ok": lf == splitlines,
        "extra_separators": {k: v for k, v in extra.items() if v},
    }


def fail(msg: str, code: int = 1) -> "NoReturn":  # type: ignore[name-defined]
    print(msg, file=sys.stderr)
    raise SystemExit(code)


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(USAGE)
        return 0

    # Hard refusal: no PowerShell method may be requested at all.
    for a in argv:
        if "powershell" in a.lower() or a in ("--method", "-m"):
            fail("FATAL: PowerShell measurement is disabled (under-reads CJK files). "
                 "Use the default LF/splitlines cross-check.", 2)

    as_json = False
    paths: list[Path] = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--json":
            as_json = True
        elif a == "--dir":
            i += 1
            d = Path(argv[i]) if i < len(argv) else fail("--dir needs a value", 2)
            exts: list[str] = []
            while i + 1 < len(argv) and argv[i + 1].startswith("."):
                i += 1
                exts.append(argv[i])
            if not d.is_dir():
                fail(f"FATAL: not a directory: {d}", 2)
            for f in sorted(d.rglob("*")):
                if f.is_file() and (not exts or f.suffix in exts):
                    paths.append(f)
        elif a.startswith("-"):
            fail(f"FATAL: unknown option {a}\n{USAGE}", 2)
        else:
            paths.append(Path(a))
        i += 1

    if not paths:
        fail(f"FATAL: no input\n{USAGE}", 2)

    results: list[dict] = []
    bad: list[dict] = []
    for p in paths:
        if not p.is_file():
            print(f"{str(p):60} MISSING", file=sys.stderr)
            return 1
        try:
            r = measure(p)
        except (OSError, UnicodeDecodeError) as exc:
            print(f"{str(p):60} UNREADABLE {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        results.append(r)
        if not r["ok"]:
            bad.append(r)

    if as_json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        print(f"{'file':58} {'bytes':>8} {'LF':>6} {'splitlines':>10}  status")
        for r in results:
            name = Path(r["file"]).name
            status = "OK" if r["ok"] else "MISMATCH"
            print(f"{name:58} {r['bytes']:8} {r['lf']:6} {r['splitlines']:10}  {status}")
        total = sum(r["lf"] for r in results)
        print(f"{'TOTAL':58} {'':8} {total:6}")

    if bad:
        print()
        for r in bad:
            print(f"FATAL: {r['file']}: splitlines={r['splitlines']} != LF={r['lf']} "
                  f"extra={r['extra_separators']}", file=sys.stderr)
        print("Refusing to report counts: the two independent definitions disagree. "
              "Do not fall back to PowerShell.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
