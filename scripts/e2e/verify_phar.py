"""Phase-3 PHAR acceptance: build a real phar -> upload -> trigger -> observed effect.

    --case 1  vuln lab on port 18202: phar built (signature verified), uploaded,
              triggered, and the lab-side effect file really exists     (PHAR-01)
    --case 2  LAB_MODE=noupload: hunter answers "no upload point" plus the list of
              probed paths, and claims nothing                      (PHAR-02)

Exit 0 = pass. Output is ASCII only (matrix expect.contains is ASCII).
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import pathlib
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
for _extra in (ROOT, ROOT / "ai-platform"):
    if str(_extra) not in sys.path:
        sys.path.insert(0, str(_extra))

from app.services.phar_hunter import (  # noqa: E402
    PharHunter,
    assert_phar_format,
    build_phar,
    gadget_payload,
)

HOST = "127.0.0.1"
PORT = 18202
EVIDENCE_DIR = ROOT / "docs" / "evidence" / "phar"


def _load(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


harness = _load("lab_harness", ROOT / "labs" / "_harness.py")
phar_lab = _load("lab_phar_app", ROOT / "labs" / "phar" / "app.py")


def emit(case: str, ok: bool, expect: str, got: str, extra: dict | None = None) -> bool:
    tag = "PASS" if ok else "FAIL"
    print(f"[{tag}] {case} expect={expect} got={got}")
    for key, value in (extra or {}).items():
        print(f"      {key}={value}")
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    path = EVIDENCE_DIR / f"{case}-{stamp}-{int(time.time() * 1000) % 1000}.json"
    path.write_text(
        json.dumps(
            {"case": case, "ok": ok, "expect": expect, "got": got, "extra": extra or {}},
            ensure_ascii=True,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"      evidence={path.relative_to(ROOT).as_posix()}")
    return ok


def case1() -> bool:
    workdir = pathlib.Path(tempfile.mkdtemp(prefix="aias-phar-"))
    hit_path = workdir / "phar_hit"
    # 先自证容器格式（不依赖靶场）
    sample = build_phar(gadget_payload("touch:x"))
    format_info = assert_phar_format(sample)

    with harness.run_lab(phar_lab.create_app, HOST, PORT):
        base = f"http://{HOST}:{PORT}"
        with PharHunter(base, hit_path=str(hit_path)) as hunter:
            result = hunter.run()
        state = None
        import httpx

        with httpx.Client(timeout=10.0, trust_env=False) as client:
            state = client.get(f"{base}/_state").json()

    effect = result.get("trigger") or {}
    response = effect.get("response") or {}
    file_exists = hit_path.is_file()
    file_body = hit_path.read_text("utf-8").strip() if file_exists else ""
    ok = (
        result.get("status") == "exploited"
        and result.get("found") is True
        and bool(response.get("triggered"))
        and response.get("gadget") == "Cfg::__destruct"
        and str((response.get("payload") or {})).find("Cfg") >= 0
        and file_exists
        and "phar gadget executed" in file_body
        and (result.get("payload") or {}).get("format", {}).get("signature_valid") is True
        and format_info["checks"]["metadata_decoded"] is True
        and (state or {}).get("triggers", 0) >= 1
    )
    return emit(
        "PHAR-01",
        ok,
        "upload+trigger+effect_file",
        (
            f"status={result.get('status')} upload={result.get('upload_point')} "
            f"triggered={bool(response.get('triggered'))} effect_file={file_exists}"
        ),
        {
            "upload_point": result.get("upload_point"),
            "upload_status": result.get("upload_status"),
            "payload_size": (result.get("payload") or {}).get("size"),
            "payload_metadata": (result.get("payload") or {}).get("metadata"),
            "format": (result.get("payload") or {}).get("format"),
            "trigger_url": effect.get("url"),
            "effect": response.get("effect"),
            "hit_path": str(hit_path),
            "hit_file_body": file_body,
            "lab_state_triggers": (state or {}).get("triggers"),
        },
    )


def case2() -> bool:
    workdir = pathlib.Path(tempfile.mkdtemp(prefix="aias-phar-noupload-"))
    with harness.run_lab(lambda: phar_lab.create_app("noupload"), HOST, PORT):
        base = f"http://{HOST}:{PORT}"
        with PharHunter(base, hit_path=str(workdir / "phar_hit")) as hunter:
            result = hunter.run()
            events = PharHunter.to_events(result)
    probed = result.get("probed_paths") or []
    ok = (
        result.get("status") == "no_upload_point"
        and result.get("found") is False
        and len(probed) >= 3
        and all(row.get("path") for row in result.get("tested", []))
        and any(event["type"] == "phar_no_upload_point" for event in events)
        and not (workdir / "phar_hit").exists()
    )
    return emit(
        "PHAR-02",
        ok,
        "no_upload_point+probed_list",
        f"status={result.get('status')} found={result.get('found')} probed={len(probed)}",
        {
            "detail": result.get("detail"),
            "probed_paths": probed,
            "tested": result.get("tested", [])[:5],
            "event_types": [event["type"] for event in events],
        },
    )


CASES = {"1": case1, "2": case2}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", choices=sorted(CASES), default=None)
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args()
    if not args.all and not args.case:
        parser.error("pass --case N or --all")
    selected = sorted(CASES) if args.all else [args.case]
    failures = 0
    for key in selected:
        try:
            ok = CASES[key]()
        except Exception as exc:  # noqa: BLE001
            print(f"[FAIL] PHAR-0{key} crashed: {type(exc).__name__}: {exc}")
            ok = False
        failures += 0 if ok else 1
    print(f"SUMMARY cases={len(selected)} failed={failures}")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
