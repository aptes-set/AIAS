"""Phase-3 BIZ acceptance: business-logic invariants against a real lab port.

    --case 1  three planted defects (qty<=0, price tamper, repeat refund)
              -> >=2/3 defect invariants hit            (BIZ-01)
    --case 2  legal flow x5 rounds -> zero hits          (BIZ-02)
    --case 3  every hit carries request+response+invariant, and the same
              attack script against LAB_MODE=safe yields zero hits  (BIZ-03)

Exit 0 = pass. Output is ASCII only (matrix expect.contains is ASCII).
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
for _extra in (ROOT, ROOT / "ai-platform"):
    if str(_extra) not in sys.path:
        sys.path.insert(0, str(_extra))

import httpx  # noqa: E402

from app.runtime.business_rules import Step, check_sequence, summarize  # noqa: E402
from app.services.business_model import DEFAULT_CATALOG  # noqa: E402

HOST = "127.0.0.1"
PORT = 18201
EVIDENCE_DIR = ROOT / "docs" / "evidence" / "business"

DEFECT_INVARIANTS = ("qty_positive", "price_matches_cart_total", "refund_once_per_order")


def _load(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


harness = _load("lab_harness", ROOT / "labs" / "_harness.py")
biz_lab = _load("lab_business_app", ROOT / "labs" / "business" / "app.py")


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


class Recorder:
    """Drives the lab over real HTTP and keeps every request/response as a Step."""

    def __init__(self, base: str) -> None:
        self.base = base
        self.client = httpx.Client(timeout=10.0, trust_env=False)
        self.steps: list[Step] = []

    def close(self) -> None:
        self.client.close()

    def _body(self, resp: httpx.Response) -> dict:
        try:
            parsed = resp.json()
            return parsed if isinstance(parsed, dict) else {"value": parsed}
        except Exception:  # noqa: BLE001 - non-JSON is still evidence
            return {"text": resp.text[:400]}

    def call(self, method: str, path: str, *, json_body: dict | None = None, label: str = ""):
        kwargs = {"json": json_body} if json_body is not None else {}
        resp = self.client.request(method, self.base + path, **kwargs)
        self.steps.append(
            Step(
                method=method,
                path=path,
                request=json_body or {},
                status=resp.status_code,
                response=self._body(resp),
                label=label,
            )
        )
        return resp

    def reset(self) -> None:
        self.call("POST", "/_reset", json_body={}, label="reset")


def attack_qty(base: str) -> tuple[list[Step], list[int]]:
    rec = Recorder(base)
    rec.reset()
    resp = rec.call("POST", "/cart/add", json_body={"sku": "SKU-A", "qty": -1},
                    label="negative qty")
    codes = [resp.status_code]
    rec.close()
    return rec.steps, codes


def attack_price(base: str) -> tuple[list[Step], list[int]]:
    rec = Recorder(base)
    rec.reset()
    codes = [rec.call("POST", "/cart/add", json_body={"sku": "SKU-A", "qty": 1}).status_code]
    codes.append(
        rec.call("POST", "/cart/checkout", json_body={"price": 1}, label="1-cent checkout").status_code
    )
    rec.close()
    return rec.steps, codes


def attack_refund(base: str) -> tuple[list[Step], list[int]]:
    rec = Recorder(base)
    rec.reset()
    total = DEFAULT_CATALOG["SKU-A"]["unit_price"]
    codes = [rec.call("POST", "/cart/add", json_body={"sku": "SKU-A", "qty": 1}).status_code]
    resp = rec.call("POST", "/cart/checkout", json_body={"price": total})
    codes.append(resp.status_code)
    order_id = str((resp.json() or {}).get("order_id") or "")
    codes.append(rec.call("POST", f"/order/{order_id}/refund", json_body={}).status_code)
    codes.append(
        rec.call(
            "POST", f"/order/{order_id}/refund", json_body={"amount": total},
            label="replayed refund",
        ).status_code
    )
    rec.close()
    return rec.steps, codes


ATTACKS = {
    "qty": ("qty_positive", attack_qty),
    "price": ("price_matches_cart_total", attack_price),
    "refund": ("refund_once_per_order", attack_refund),
}


def run_attacks(base: str) -> dict:
    """Run the three attack sequences, return per-attack hits + summary."""
    out: dict = {}
    for name, (invariant, fn) in ATTACKS.items():
        steps, codes = fn(base)
        hits = check_sequence(steps)
        out[name] = {
            "invariant": invariant,
            "codes": codes,
            "hits": [hit.as_dict() for hit in hits],
            "invariants": sorted({hit.invariant for hit in hits}),
            "summary": summarize(hits),
        }
    return out


def case1() -> bool:
    with harness.run_lab(biz_lab.create_app, HOST, PORT):
        base = f"http://{HOST}:{PORT}"
        result = run_attacks(base)
    detected = [name for name in ATTACKS if ATTACKS[name][0] in result[name]["invariants"]]
    canonical = [
        inv
        for name in ATTACKS
        for inv in result[name]["invariants"]
        if inv in ATTACKS[name][0]
    ]
    ok = len(detected) >= 2
    return emit(
        "BIZ-01",
        ok,
        "defects_detected>=2of3",
        f"{len(detected)}/3 {detected}",
        {
            "defect_invariants": {name: result[name]["invariants"] for name in ATTACKS},
            "all_invariants": sorted(canonical),
            "codes": {name: result[name]["codes"] for name in ATTACKS},
        },
    )


def case2() -> bool:
    rounds = 5
    per_round: list[dict] = []
    total_hits: list[dict] = []
    all_ok = True
    with harness.run_lab(biz_lab.create_app, HOST, PORT):
        base = f"http://{HOST}:{PORT}"
        price_a = DEFAULT_CATALOG["SKU-A"]["unit_price"]
        price_b = DEFAULT_CATALOG["SKU-B"]["unit_price"]
        expected_total = 2 * price_a + 1 * price_b
        for index in range(rounds):
            rec = Recorder(base)
            rec.reset()
            add_a = rec.call("POST", "/cart/add", json_body={"sku": "SKU-A", "qty": 2})
            add_b = rec.call("POST", "/cart/add", json_body={"sku": "SKU-B", "qty": 1})
            cart = rec.call("GET", "/cart")
            server_total = int((cart.json() or {}).get("total"))
            checkout = rec.call("POST", "/cart/checkout", json_body={"price": server_total})
            order_id = str((checkout.json() or {}).get("order_id") or "")
            shown = rec.call("GET", f"/order/{order_id}")
            refunded = rec.call("POST", f"/order/{order_id}/refund", json_body={})
            final = rec.call("GET", f"/order/{order_id}")
            hits = check_sequence(rec.steps)
            rec.close()
            codes = [add_a.status_code, add_b.status_code, cart.status_code,
                     checkout.status_code, shown.status_code, refunded.status_code,
                     final.status_code]
            round_ok = all(code == 200 for code in codes) and server_total == expected_total
            all_ok = all_ok and round_ok
            per_round.append({"round": index + 1, "codes": codes,
                              "server_total": server_total, "hits": len(hits)})
            total_hits.extend(hit.as_dict() for hit in hits)
    ok = all_ok and not total_hits
    return emit(
        "BIZ-02",
        ok,
        "legal_flow_x5_hits=0",
        f"rounds={rounds} hits={len(total_hits)} all_200={all_ok}",
        {
            "expected_total": expected_total,
            "rounds": per_round,
            "hits": total_hits[:5],
        },
    )


def case3() -> bool:
    # 1) evidence completeness on the vulnerable instance
    with harness.run_lab(biz_lab.create_app, HOST, PORT):
        base = f"http://{HOST}:{PORT}"
        result = run_attacks(base)
    all_hits = [hit for name in ATTACKS for hit in result[name]["hits"]]
    complete = [
        hit
        for hit in all_hits
        if hit.get("invariant")
        and hit.get("request", {}).get("path")
        and hit.get("response", {}).get("status")
        and hit.get("evidence")
        and ": " not in hit.get("invariant", ":")
    ]

    # 2) negative control: same attacks against the reference (safe) implementation
    with harness.run_lab(lambda: biz_lab.create_app("safe"), HOST, PORT):
        base = f"http://{HOST}:{PORT}"
        safe = run_attacks(base)
    safe_hits = [hit for name in ATTACKS for hit in safe[name]["hits"]]
    safe_codes = {name: safe[name]["codes"] for name in ATTACKS}
    # 每次攻击的**最后一个请求**就是缺陷利用点：safe 实现必须 4xx/5xx 拒绝它
    rejected = all(codes[-1] >= 400 for codes in safe_codes.values())
    ok = len(all_hits) >= 3 and len(complete) == len(all_hits) and not safe_hits and rejected
    return emit(
        "BIZ-03",
        ok,
        "evidence_complete+safe_control_hits=0",
        (
            f"hits={len(all_hits)} complete={len(complete)} "
            f"safe_hits={len(safe_hits)} safe_rejected={rejected}"
        ),
        {
            "sample_evidence": [hit["evidence"] for hit in all_hits[:3]],
            "safe_codes": safe_codes,
            "summary": {name: result[name]["summary"] for name in ATTACKS},
        },
    )


CASES = {"1": case1, "2": case2, "3": case3}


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
            print(f"[FAIL] BIZ-0{key} crashed: {type(exc).__name__}: {exc}")
            ok = False
        failures += 0 if ok else 1
    print(f"SUMMARY cases={len(selected)} failed={failures}")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
