"""Tests for the contract-based CALLSITE acceptance gate (pure functions + fake registries).

These tests prove the gate's failure semantics without depending on the
current repo's contracts passing.  The real PENDING contracts are only checked
for registry completeness, never asserted to PASS.
"""
from __future__ import annotations

import datetime
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import acceptance_gate as gate  # noqa: E402

TODAY = datetime.date(2026, 12, 15)
REGISTRY_PATH = ROOT / "docs" / "acceptance" / "callsite-contracts.json"
TEST_SPEC = "tests/test_demo.py::test_demo"


def _sym(module: str, symbol: str, verdict: str, path=None) -> dict:
    node_id = f"{module}.{symbol}"
    return {
        "id": node_id,
        "module": module,
        "symbol": symbol,
        "verdict": verdict,
        "file": f"ai-platform/app/{module.replace('.', '/')}.py",
        "line": 1,
        "path": list(path) if path is not None else [node_id],
        "callers_prod": [],
        "callers_test": [],
        "r1_seed_reason": "",
        "r2_seed_reason": "",
    }


def _test_file(tmp_path: Path, name: str = "test_demo.py") -> None:
    path = tmp_path / "tests" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("def test_demo():\n    assert True\n", encoding="utf-8")


def _contract(**overrides) -> dict:
    data = {
        "id": "demo-contract",
        "title": "demo",
        "status": "R1",
        "verification": "behavior",
        "owner": "test-owner",
        "anchors": [{"module": "app.demo", "symbol": "run"}],
        "must_path": [],
        "behavior_tests": [TEST_SPEC],
        "rationale": "test fixture contract",
        "decision_date": "2026-12-15",
        "review_by": "2027-03-15",
    }
    data.update(overrides)
    return data


def _registry(*contracts, **overrides) -> dict:
    data = {
        "schema_version": 1,
        "reviewed_at": "2026-12-15",
        "review_ttl_days": 90,
        "contracts": list(contracts),
    }
    data.update(overrides)
    return data


def _fake_runner(calls=None, fail=()):
    fail = set(fail)

    def run(specs):
        if calls is not None:
            calls.append(list(specs))
        return {
            spec: {"passed": spec not in fail,
                   "rc": 0 if spec not in fail else 1,
                   "tail": "ok" if spec not in fail else "failed"}
            for spec in specs
        }

    return run


def _evaluate(registry, symbols, tmp_path, *, runner=None, **kwargs):
    _test_file(tmp_path)
    ids = {s["id"]: s for s in symbols}
    modules = {s["module"] for s in symbols}
    calls: list[list[str]] = []
    result = gate.evaluate_callsite_registry(
        registry,
        symbols=ids,
        modules=modules,
        today=TODAY,
        behavior_runner=runner if runner is not None else _fake_runner(calls),
        tests_root=tmp_path,
        **kwargs,
    )
    return result, calls


def _contract_errors(report, cid: str = "demo-contract") -> list[str]:
    item = next(c for c in report["contracts"] if c["id"] == cid)
    return item["errors"]


# ------------------------------------------------------------------ schema / entry failures

def test_empty_registry_fails(tmp_path):
    report, _ = _evaluate(_registry(), [], tmp_path)
    assert report["ok"] is False
    assert any("empty_contract_registry" in e for e in report["errors"])


def test_missing_required_contract_entry_fails(tmp_path):
    symbols = [_sym("app.demo", "run", "R1")]
    report, _ = _evaluate(
        _registry(_contract()), symbols, tmp_path,
        required_ids=["demo-contract", "asset-unification"])
    assert report["ok"] is False
    assert any("missing_contract:asset-unification" in e for e in report["errors"])


def test_missing_anchor_fails(tmp_path):
    contract = _contract(anchors=[{"module": "app.demo", "symbol": "nope"}])
    report, _ = _evaluate(
        _registry(contract), [_sym("app.demo", "run", "R1")], tmp_path)
    assert report["ok"] is False
    assert "missing_anchor:app.demo.nope" in _contract_errors(report)


def test_unknown_anchor_module_fails(tmp_path):
    contract = _contract(anchors=[{"module": "app.ghost", "symbol": "run"}])
    report, _ = _evaluate(
        _registry(contract), [_sym("app.demo", "run", "R1")], tmp_path)
    assert report["ok"] is False
    assert "unknown_module:app.ghost" in _contract_errors(report)


# ------------------------------------------------------------------ status semantics

def test_api_only_contract_with_r1_anchor_fails(tmp_path):
    contract = _contract(
        status="API_ONLY", verification="static", behavior_tests=[])
    report, _ = _evaluate(
        _registry(contract), [_sym("app.demo", "run", "R1")], tmp_path)
    assert report["ok"] is False
    item = report["contracts"][0]
    assert item["actual_status"] == "R1"
    assert "api_only_but_r1:app.demo.run" in item["errors"]


def test_api_only_contract_with_r2_anchor_passes(tmp_path):
    contract = _contract(
        status="API_ONLY", verification="static", behavior_tests=[])
    report, calls = _evaluate(
        _registry(contract), [_sym("app.demo", "run", "R2")], tmp_path)
    assert report["ok"] is True
    assert report["contracts"][0]["actual_status"] == "R2"
    assert calls == []


def test_expected_r1_anchor_only_imported_fails(tmp_path):
    """An import/test-only symbol (R3/R4) is not R1, even if behavior passes."""
    calls: list[list[str]] = []
    report, _ = _evaluate(
        _registry(_contract()),
        [_sym("app.demo", "run", "R3")],
        tmp_path,
        runner=_fake_runner(calls),
    )
    assert report["ok"] is False
    assert "anchor_not_r1:app.demo.run:R3" in _contract_errors(report)
    assert calls == [[TEST_SPEC]], "behavior tests still ran; static evidence still failed"


def test_pending_implementation_always_fails(tmp_path):
    contract = _contract(
        id="asset-unification", status="PENDING_IMPLEMENTATION",
        verification="static", behavior_tests=[])
    report, _ = _evaluate(
        _registry(contract), [_sym("app.demo", "run", "R1")], tmp_path)
    assert report["ok"] is False
    item = report["contracts"][0]
    assert item["passed"] is False
    assert "pending_implementation:asset-unification" in item["errors"]


def test_status_downgrade_requires_approval(tmp_path):
    base = dict(
        status="REFERENCE_ONLY", verification="static", behavior_tests=[],
        previous_status="R1")
    report, _ = _evaluate(
        _registry(_contract(**base)), [_sym("app.demo", "run", "R3")], tmp_path)
    assert report["ok"] is False
    assert any("downgrade R1->REFERENCE_ONLY is not approved" in e
               for e in _contract_errors(report))

    approved = _contract(
        **base,
        downgrade_approval={
            "approved_by": "lead", "approved_on": "2026-12-15",
            "reason": "demoted after audit",
        },
    )
    report2, _ = _evaluate(
        _registry(approved), [_sym("app.demo", "run", "R3")], tmp_path)
    assert report2["ok"] is True


# ------------------------------------------------------------------ dates

def test_expired_contract_review_fails(tmp_path):
    contract = _contract(review_by="2026-12-01")
    report, _ = _evaluate(
        _registry(contract), [_sym("app.demo", "run", "R1")], tmp_path)
    assert report["ok"] is False
    assert any("review expired" in e for e in _contract_errors(report))


def test_stale_registry_review_fails(tmp_path):
    registry = _registry(_contract(), reviewed_at="2026-01-01", review_ttl_days=30)
    report, _ = _evaluate(registry, [_sym("app.demo", "run", "R1")], tmp_path)
    assert report["ok"] is False
    assert "registry review expired" in report["errors"]


# ------------------------------------------------------------------ behavior mapping

def test_behavior_test_mapping_runs(tmp_path):
    calls: list[list[str]] = []
    report, _ = _evaluate(
        _registry(_contract()),
        [_sym("app.demo", "run", "R1")],
        tmp_path,
        runner=_fake_runner(calls),
    )
    assert report["ok"] is True
    assert calls == [[TEST_SPEC]]
    item = report["contracts"][0]
    assert item["actual_status"] == "R1"
    assert item["passed"] is True
    assert item["behavior_tests"][0]["passed"] is True
    assert item["behavior_tests"][0]["spec"] == TEST_SPEC


def test_behavior_test_failure_fails(tmp_path):
    report, _ = _evaluate(
        _registry(_contract()),
        [_sym("app.demo", "run", "R1")],
        tmp_path,
        runner=_fake_runner(fail={TEST_SPEC}),
    )
    assert report["ok"] is False
    assert f"behavior_test_failed:{TEST_SPEC}" in _contract_errors(report)


def test_missing_behavior_test_file_fails(tmp_path):
    contract = _contract(behavior_tests=["tests/test_missing.py::test_x"])
    report, _ = _evaluate(
        _registry(contract), [_sym("app.demo", "run", "R1")], tmp_path,
        runner=_fake_runner())
    assert report["ok"] is False
    assert any("missing_behavior_test_file" in e
               for e in _contract_errors(report))


def test_behavior_contract_without_runner_fails(tmp_path):
    _test_file(tmp_path)
    symbols = {_sym("app.demo", "run", "R1")["id"]: _sym("app.demo", "run", "R1")}
    report = gate.evaluate_callsite_registry(
        _registry(_contract()),
        symbols=symbols,
        modules={"app.demo"},
        today=TODAY,
        behavior_runner=None,
        tests_root=tmp_path,
    )
    assert report["ok"] is False
    assert any("behavior_test_failed" in e
               for e in _contract_errors(report))


def test_r1_requires_behavior_tests(tmp_path):
    contract = _contract(verification="behavior", behavior_tests=[])
    report, _ = _evaluate(
        _registry(contract), [_sym("app.demo", "run", "R1")], tmp_path)
    assert report["ok"] is False
    assert any("behavior verification requires behavior_tests" in e
               for e in _contract_errors(report))


# ------------------------------------------------------------------ real registry completeness

def test_real_registry_schema_and_required_contracts():
    registry = json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
    errors = gate.validate_callsite_registry(
        registry, today=TODAY, required_ids=gate.CALLSITE_REQUIRED_IDS)
    assert errors == []
    by_id = {c["id"]: c for c in registry["contracts"]}

    for cid in ("custom-mcp-skill-tool-plane", "asset-unification"):
        contract = by_id[cid]
        assert contract["status"] == "R1"
        assert contract["verification"] == "behavior"
        assert contract["behavior_tests"]

    assert by_id["task-assets-api-only"]["status"] == "API_ONLY"
    # AI-FIRST-2026-12-15 supersedes the old Reasoner/router/matrix/verifier
    # confirmation control-plane claims.  They are retired, not silently kept
    # as R1 to preserve an old 20/20 score.
    for cid in ("goals-in-reasoner", "userintent-propagation",
                "task-assets-in-context", "runtime-asset-view",
                "exploration-provenance", "matrix", "verifier",
                "verifier-evidence-producers", "verifier-server-proof-main-path",
                "core-tools-runtime-owned"):
        assert by_id[cid]["status"] == "RETIRED", cid
        assert by_id[cid]["superseded_by"] == "AI-FIRST-2026-12-15", cid
    for cid in ("scheduler-reference-only", "intent-session-reference-only",
                "intent-rollup-reference-only", "tree-feedback-reference-only"):
        assert by_id[cid]["status"] == "REFERENCE_ONLY"
    assert by_id["legacy-planner-retired"]["status"] == "RETIRED"

    # The old automatic gate claim is superseded; AI verdict is authoritative.
    verifier = by_id["verifier"]
    assert verifier["status"] == "RETIRED"
    assert verifier["superseded_by"] == "AI-FIRST-2026-12-15"
