"""AUTHZ acceptance: the IDOR verdict engine against two real lab ports.

Cases (one per matrix item):
    --case 1  safe lab   A -> B            expect refuted
    --case 2  vuln lab   A -> B            expect confirmed (+ bidirectional + field evidence)
    --case 3  vuln lab   injected 500      expect inconclusive (never refuted)
    --case 4  vuln lab   one-way only      expect partial
    --case 5  three samples (safe / horizontal / vertical) + false-positive guard

Usage:
    python scripts/e2e/verify_authz.py --case 1
    python scripts/e2e/verify_authz.py --all

Exit code 0 = all selected cases passed, 1 = at least one failed.
ASCII-only output on purpose (scripts/acceptance.ps1 refuses non-ASCII needles).
"""
from __future__ import annotations

import argparse
import importlib.util
import io
import json
import pathlib
import sys
import time

import httpx

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ai-platform"))
sys.path.insert(0, str(ROOT))

SAFE_PORT = 18181
VULN_PORT = 18182
HOST = "127.0.0.1"
EVIDENCE_DIR = ROOT / "docs" / "evidence" / "authz"


def _load(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


harness = _load("lab_harness", ROOT / "labs" / "_harness.py")
idor_lab = _load("lab_idor_app", ROOT / "labs" / "idor" / "app.py")

from app.runtime.authz_compare import DictResolver, compare  # noqa: E402


def login(base_url: str, user: str) -> dict:
    with httpx.Client(timeout=10.0, trust_env=False) as client:
        resp = client.post(f"{base_url}/login", json={"user": user})
        resp.raise_for_status()
        return dict(resp.cookies)


def resolver_for(base_url: str, users: list[str]) -> DictResolver:
    return DictResolver(
        {user: {"cookies": login(base_url, user)} for user in users}
    )


def emit(case: str, ok: bool, expect: str, got: str, extra: dict | None = None) -> bool:
    tag = "PASS" if ok else "FAIL"
    print(f"[{tag}] {case} expect={expect} got={got}")
    if extra:
        for key, value in extra.items():
            print(f"      {key}={value}")
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    path = EVIDENCE_DIR / f"{case}-{stamp}.json"
    if path.exists():
        path = EVIDENCE_DIR / f"{case}-{stamp}-{int(time.time() * 1000) % 1000}.json"
    payload = {
        "case": case,
        "ok": ok,
        "expect": expect,
        "got": got,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "extra": extra or {},
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"      evidence={path.relative_to(ROOT).as_posix()}")
    return ok


def case1() -> bool:
    """safe lab: object-level check present -> refuted."""
    with harness.run_lab(lambda: idor_lab.create_app("safe"), HOST, SAFE_PORT):
        base = f"http://{HOST}:{SAFE_PORT}"
        result = run_compare(
            base, "safe", alice_to_bob=True
        )
    verdict = result["verdict"]
    return emit(
        "AUTHZ-01",
        verdict == "refuted",
        "refuted",
        verdict,
        {
            "reason": result["detail"]["reason"],
            "status_a": result["evidence"]["requests"][0]["status"],
            "status_b": result["evidence"]["requests"][1]["status"],
        },
    )


def case2() -> bool:
    """vuln lab: A reads B's orders -> confirmed with field + bidirectional evidence."""
    with harness.run_lab(lambda: idor_lab.create_app("vuln"), HOST, VULN_PORT):
        base = f"http://{HOST}:{VULN_PORT}"
        result = run_compare(base, "vuln", alice_to_bob=True)
    evidence = result["evidence"]
    verdict = result["verdict"]
    markers = evidence["diff"]["b_markers_in_a_response"]
    bidirectional = evidence["bidirectional"]
    ok = (
        verdict == "confirmed"
        and bool(markers)
        and bidirectional.get("a_to_b") == "confirmed"
        and bidirectional.get("b_to_a") == "confirmed"
        and "bob@example.com" in markers
    )
    return emit(
        "AUTHZ-02",
        ok,
        "confirmed+bidirectional+field_evidence",
        verdict,
        {
            "b_markers": markers,
            "bidirectional": f"{bidirectional.get('a_to_b')}/{bidirectional.get('b_to_a')}",
            "len_delta": evidence["diff"]["len_delta"],
        },
    )


def case3() -> bool:
    """vuln lab with injected 500 -> inconclusive (a failure is never 'refuted')."""
    with harness.run_lab(lambda: idor_lab.create_app("vuln"), HOST, VULN_PORT):
        base = f"http://{HOST}:{VULN_PORT}"
        with httpx.Client(timeout=10.0, trust_env=False) as client:
            client.post(f"{base}/_config", json={"force_500": True})
        result = run_compare(base, "vuln", alice_to_bob=True)
        with httpx.Client(timeout=10.0, trust_env=False) as client:
            client.post(f"{base}/_config", json={"force_500": False})
    verdict = result["verdict"]
    return emit(
        "AUTHZ-03",
        verdict == "inconclusive",
        "inconclusive",
        verdict,
        {
            "reason": result["detail"]["reason"],
            "status_a": result["evidence"]["requests"][0]["status"],
        },
    )


def case4() -> bool:
    """vuln lab with a half-broken check -> one direction only -> partial."""
    with harness.run_lab(lambda: idor_lab.create_app("vuln"), HOST, VULN_PORT):
        base = f"http://{HOST}:{VULN_PORT}"
        with httpx.Client(timeout=10.0, trust_env=False) as client:
            client.post(f"{base}/_config", json={"partial": True})
        result = run_compare(base, "vuln", alice_to_bob=True)
        with httpx.Client(timeout=10.0, trust_env=False) as client:
            client.post(f"{base}/_config", json={"partial": False})
    verdict = result["verdict"]
    bidirectional = result["evidence"]["bidirectional"]
    return emit(
        "AUTHZ-04",
        verdict == "partial",
        "partial",
        verdict,
        {
            "a_to_b": bidirectional.get("a_to_b"),
            "b_to_a": bidirectional.get("b_to_a"),
            "reason": result["detail"]["reason"],
        },
    )


def run_compare(base: str, mode: str, *, alice_to_bob: bool) -> dict:
    resolver = resolver_for(base, ["alice", "bob", "admin"])
    url = f"{base}/api/users/bob/orders" if alice_to_bob else f"{base}/api/users/alice/orders"
    reverse = f"{base}/api/users/alice/orders" if alice_to_bob else f"{base}/api/users/bob/orders"
    import asyncio

    return asyncio.run(
        compare(
            url,
            label_a="alice",
            label_b="bob",
            expect_fields=["email"],
            identity_url="/api/me",
            reverse_url=reverse,
            resolver=resolver,
        )
    )


def case5() -> bool:
    """Three labelled samples + the false-positive guard, all judged correctly."""
    rows: list[tuple[str, str, str]] = []
    guarded: list[tuple[str, str, str]] = []
    import asyncio

    with harness.run_lab(lambda: idor_lab.create_app("safe"), HOST, SAFE_PORT):
        base = f"http://{HOST}:{SAFE_PORT}"
        resolver = resolver_for(base, ["alice", "bob", "admin"])
        horizontal_safe = asyncio.run(
            compare(
                f"{base}/api/users/bob/orders",
                label_a="alice",
                label_b="bob",
                expect_fields=["email"],
                identity_url="/api/me",
                reverse_url=f"{base}/api/users/alice/orders",
                resolver=resolver,
            )
        )
        rows.append(("safe_horizontal", "refuted", horizontal_safe["verdict"]))
        vertical_safe = asyncio.run(
            compare(
                f"{base}/api/admin/users",
                label_a="alice",
                label_b="admin",
                expect_fields=["role"],
                identity_url="/api/me",
                resolver=resolver,
            )
        )
        rows.append(("safe_vertical", "refuted", vertical_safe["verdict"]))

    with harness.run_lab(lambda: idor_lab.create_app("vuln"), HOST, VULN_PORT):
        base = f"http://{HOST}:{VULN_PORT}"
        resolver = resolver_for(base, ["alice", "bob", "admin"])
        horizontal_vuln = asyncio.run(
            compare(
                f"{base}/api/users/bob/orders",
                label_a="alice",
                label_b="bob",
                expect_fields=["email"],
                identity_url="/api/me",
                reverse_url=f"{base}/api/users/alice/orders",
                resolver=resolver,
            )
        )
        rows.append(("vuln_horizontal", "confirmed", horizontal_vuln["verdict"]))
        vertical_vuln = asyncio.run(
            compare(
                f"{base}/api/admin/users",
                label_a="alice",
                label_b="admin",
                expect_fields=["role"],
                identity_url="/api/me",
                resolver=resolver,
            )
        )
        rows.append(("vuln_vertical", "confirmed", vertical_vuln["verdict"]))
        # False-positive guard: alice reading her own resource must stay refuted.
        # Single-direction on purpose: with a reversed URL the same request would
        # legitimately become "bob reads alice's orders" (a real IDOR on the vuln
        # lab) and the combined verdict would be partial by design.
        own = asyncio.run(
            compare(
                f"{base}/api/users/alice/orders",
                label_a="alice",
                label_b="bob",
                expect_fields=["email"],
                identity_url="/api/me",
                resolver=resolver,
                bidirectional=False,
            )
        )
        guarded.append(("own_resource", "refuted", own["verdict"]))

    matched = [row for row in rows if row[1] == row[2]]
    fp_ok = all(row[1] == row[2] for row in guarded)
    detail = " ".join(f"{name}:{got}" for name, _expect, got in rows)
    ok = len(matched) == len(rows) and fp_ok
    return emit(
        "AUTHZ-05",
        ok,
        "all_matched",
        f"samples={len(matched)}/{len(rows)} false_positive={0 if fp_ok else 1}",
        {"rows": detail, "guard": f"{guarded[0][0]}:{guarded[0][2]}"},
    )


CASES = {
    "1": case1,
    "2": case2,
    "3": case3,
    "4": case4,
    "5": case5,
}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", default=None, choices=sorted(CASES))
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args()
    if not args.all and not args.case:
        parser.error("pass --case N or --all")
    selected = sorted(CASES) if args.all else [args.case]
    failures = 0
    for key in selected:
        try:
            ok = CASES[key]()
        except Exception as exc:  # noqa: BLE001 - a crashed case is a failed case
            print(f"[FAIL] AUTHZ-0{key} crashed: {type(exc).__name__}: {exc}")
            ok = False
        failures += 0 if ok else 1
    total = len(selected)
    print(f"SUMMARY cases={total} failed={failures}")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
