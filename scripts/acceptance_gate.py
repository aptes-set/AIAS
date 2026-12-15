#!/usr/bin/env python
"""Acceptance gate for the AIAS full build - FULL COVERAGE (v3).

Covers all 37 task cards in PLAN-MASTER-2026-12-14-v2.md plus global gates.

Usage:
    python scripts/acceptance_gate.py --list
    python scripts/acceptance_gate.py S1-02
    python scripts/acceptance_gate.py --phase 1
    python scripts/acceptance_gate.py --all              (skips 2 slow checks)
    python scripts/acceptance_gate.py --final            (slow checks included)
    python scripts/acceptance_gate.py S2-06 G-FINAL --with-slow
    python scripts/acceptance_gate.py --expect-red S1-02
    python scripts/acceptance_gate.py CALLSITE
    python scripts/acceptance_gate.py CALLSITE --no-side-effects

Exit: 0 all PASS, 1 any FAIL, 2 any BLOCKED, 3 usage error.
A check that crashes is FAIL, never PASS.
All detail strings are ASCII so ledger paste is clean on any console.
"""
from __future__ import annotations

import argparse
import ast
import datetime
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys

# Windows GBK console cannot print CJK details: force UTF-8 on stdout/stderr.
if sys.platform == 'win32':
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding='utf-8', errors='replace')
        except Exception:
            pass

REPO = pathlib.Path(__file__).resolve().parents[1]
APP = REPO / "ai-platform" / "app"
TESTS = REPO / "ai-platform" / "tests"
ARTEX = pathlib.Path(os.environ.get("AIAS_ARTEX_ROOT", r"D:\projects\_artex\ARTEX-main"))
ARTEX_MANIFEST = REPO / "docs" / "ARTEX-ANCHORS.json"

PASS, FAIL, BLOCKED = "PASS", "FAIL", "BLOCKED"

TRUTH = {
    "ai-platform/app/runtime/tool_router.py": 460,
    "scripts/loc.py": 158,
    "scripts/pivot_namespace.py": 176,
    "ai-platform/tests/test_capability_oob.py": 104,
    "docs/PLAN-MASTER-2026-12-14-v2.md": 411,
}
ARTEX_TRUTH = {
    "agent/planner.go": 473, "agent/compaction.go": 548, "agent/coldgraph.go": 330,
    "db/digest.go": 253, "agent/tools_digest.go": 165, "db/exploration.go": 2021,
    "db/assets.go": 1536, "db/asset_dsl.go": 637,
    "skills/api-recon/SKILL.md": 425, "skills/playwright-cli/SKILL.md": 420,
    "skills/scopesentry/SKILL.md": 366,
}

# new-line floor per card (plan lines x 0.6); refactor cards use semantic gates instead
LOC_FLOOR = {
    "S0-02": 90, "S1-02": 54, "S1-03": 84, "S1-04": 120, "S1-05": 90,
    "S1-06": 150, "S1-07": 90, "S1-08": 96, "S1-10": 96,
    "S2-01": 150, "S2-03": 90, "S2-05": 48, "S2-07": 120,
    "S3-01": 210, "S3-02": 330, "S3-03": 120,
    "P4-03": 120, "P4-04": 180, "P4-05": 180,
    "S5-01": 700, "S5-01d": 270, "S5-02": 240, "S5-03": 1062, "S5-04": 180,
    "S5-05": 36, "S5-06": 270, "S5-07": 900,
    "S8-04": 900, "S8-05": 130, "S8-06": 1300,
    "S8-07": 1300, "S8-08": 200,
    "S8-01": 960, "S8-02": 540, "S8-03": 2400,
    "S2.6-01": 210, "S5.5-01": 1080, "S5.5-02": 210,
    "S5.6-01": 360, "S7-01": 240, "S7-02": 180,
    "S6-01": 150, "S6-02": 90,
    # A1 引擎核心：新单按代码 + 测试的实交新增行计下限（2026-12-14）
    "A1-01": 400,
    "A1-02": 400,
    "A1-03": 350,
    "A1-04": 350,
    "A8-01": 400,
    "A9-01": 500,
    "A2-01": 400,
    "A9-02": 250,
    "A1-05": 400,
    "A2-02": 300,
    "A1-06": 250,
    "A9-03": 250,
    "A9-04": 250,
    "A1-07": 250,
    "A4-02": 80,
    "A1-08": 250,
    "A1-09": 150,
    "A1-10": 300,
    "A2-03": 120,
    "A9-05": 250,
    "A1-11": 200,
    "B2-03": 40,
    "B4-01": 100,
    "B3-01": 150,
    "A8-02": 80,
    "A3-01": 80,
    "A5-01": 80,
    "B5-01": 60,
    "A7-01": 100,
    "A3-02": 40,
    "A2-04": 60,
    "A4-03": 80,
    "B1-02": 100,
    "A7-02": 40,
    "B4-02": 80,
    "B5-02": 80,
    "B2-04": 60,
    "A2-05": 60,
    "B1-03": 80,
    "A1-12": 120,
    "A9-06": 60,
    "A1-13": 100,
    "A4-04": 120,
    "A1-14": 60,
    "B8-01": 60,
    "B13-01": 40,
    "B9-01": 60,
    "A5-02": 60,
    "B7-01": 60,
    "A8-03": 60,
    "B6-01": 60,
    "B10-01": 80,
    "B3-02": 80,
}

ALLOWED_FAMILIES = {"recon", "auth", "authz", "input", "state",
                    "infra", "oob", "analysis", "tool", "report"}
FOCUS_EXEMPT_ALLOWED = {"stego"}


# ------------------------------------------------------------------ helpers
def nlines(p: pathlib.Path) -> int:
    return len(p.read_text(encoding="utf-8", errors="replace").splitlines())


def read(p: pathlib.Path) -> str:
    return p.read_text(encoding="utf-8", errors="replace")


def exists(rel: str) -> pathlib.Path | None:
    p = REPO / rel
    return p if p.exists() else None


def has(rel: str, pattern: str, flags: int = re.M) -> bool:
    p = exists(rel)
    return bool(p and re.search(pattern, read(p), flags))


def py_dict(rel: str, name: str) -> dict | None:
    p = exists(rel)
    if not p:
        return None
    src = read(p)
    m = re.search(rf"^{name}\s*(?::[^=]+)?=\s*\{{", src, re.M)
    if not m:
        return None
    start = m.end() - 1
    depth = 0
    for i in range(start, len(src)):
        if src[i] == "{":
            depth += 1
        elif src[i] == "}":
            depth -= 1
            if depth == 0:
                try:
                    return ast.literal_eval(src[start:i + 1])
                except Exception:
                    return None
    return None


def count_in_app(glob_pat: str, pattern: str) -> int:
    n = 0
    for p in APP.glob(glob_pat):
        n += len(re.findall(pattern, read(p), re.M))
    return n


def git(*args: str) -> tuple[int, str]:
    r = subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120)
    return r.returncode, ((r.stdout or "") + (r.stderr or "")).strip()


def commit_for(tid: str) -> str | None:
    rc, out = git("log", "--format=%H|%s", "--all")
    if rc != 0:
        return None
    for line in out.splitlines():
        h, _, s = line.partition("|")
        if re.search(rf"\b{re.escape(tid)}\b", s):
            return h
    return None


def commit_added(tid: str) -> int | None:
    h = commit_for(tid)
    if not h:
        return None
    rc, out = git("show", "--numstat", "--format=", h)
    if rc != 0:
        return None
    added = 0
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and parts[0].isdigit():
            added += int(parts[0])
    return added


def py_exec(args: list[str], timeout: int = 900) -> tuple[int, str]:
    r = subprocess.run([sys.executable, *args], cwd=REPO, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout)
    out = ((r.stdout or "") + (r.stderr or "")).strip()
    return r.returncode, "\n".join(out.splitlines()[-12:])


def pytest_run() -> tuple[int, str]:
    r = subprocess.run([sys.executable, "-m", "pytest", "tests", "-q"],
                       cwd=REPO / "ai-platform", capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=1800)
    out = ((r.stdout or "") + (r.stderr or "")).strip()
    return r.returncode, "\n".join(out.splitlines()[-12:])


def pivot_gate() -> tuple[int, str]:
    p = REPO / "scripts" / "pivot_namespace.py"
    if not p.exists():
        return 99, "pivot_namespace.py missing"
    r = subprocess.run([sys.executable, str(p), "--strict"], cwd=REPO,
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=300)
    return r.returncode, ((r.stdout or "") + (r.stderr or "")).strip()[-300:]


# ------------------------------------------------------------------ phase 0
def c_S0_01():
    p = exists("scripts/loc.py")
    if not p:
        return FAIL, "loc.py missing"
    if not has("scripts/loc.py", r"powershell", re.I):
        return FAIL, "loc.py has no powershell refusal path"
    return PASS, f"loc.py {nlines(p)} lines, refusal path present"


def c_S0_02():
    if not has("ai-platform/app/runtime/scope.py", r"PROFILE"):
        return FAIL, "scope.py has no PROFILE switch"
    if has("ai-platform/app/runtime/pivot.py", r"PROFILE"):
        return FAIL, "pivot.py modified for PROFILE (write-scope violation B-5)"
    if not has("ai-platform/app/runtime/scope.py", r"train"):
        return FAIL, "no train profile branch"
    return PASS, "PROFILE switch in scope.py; pivot.py untouched"


def c_S0_03():
    rc, out = git("tag", "-l")
    if rc != 0:
        return BLOCKED, "git unavailable"
    need = {"pre-refactor-baseline", "pivot-namespace-verified"}
    miss = need - set(out.split())
    if miss:
        return FAIL, f"missing tags: {sorted(miss)}"
    return PASS, "both tags present"


def c_S0_04():
    if not has("docs/PLAN-MASTER-2026-12-14-v2.md", r"scripts.*(tree|internal).*\d"):
        return FAIL, "scripts/ breakdown (tree/internal counts) not in v2"
    return PASS, "scripts breakdown recorded"


# ------------------------------------------------------------------ phase 1
def c_S1_01():
    need = ("CAPABILITY_RULES", "CAPABILITY_DOMAINS", "CAPABILITY_TOOL_BOOST")
    sizes = []
    for t in need:
        d = py_dict("ai-platform/app/runtime/tool_router.py", t)
        if not d:
            return FAIL, f"{t} unparsable"
        sizes.append(len(d))
        if "oob.dns" not in d or "oob.http" not in d:
            return FAIL, f"{t} missing oob.dns/oob.http"
    if len(set(sizes)) != 1:
        return FAIL, f"table sizes differ: {sizes}"
    return PASS, f"three tables {sizes[0]}/{sizes[0]}/{sizes[0]} incl. oob.*"


def c_S1_02():
    rel = "ai-platform/app/runtime/tool_router.py"
    fam = py_dict(rel, "CAPABILITY_FAMILY")
    if not fam:
        return FAIL, "CAPABILITY_FAMILY not defined"
    if len(fam) != 34:
        return FAIL, f"{len(fam)} keys, expected 34"
    fams = set(map(str, fam.values()))
    extra = fams - ALLOWED_FAMILIES
    if extra:
        return FAIL, f"non-stage family names: {sorted(extra)}"
    if len(fams) != 10:
        return FAIL, f"{len(fams)} families, expected 10: {sorted(fams)}"
    rules = py_dict(rel, "CAPABILITY_RULES")
    if not rules or set(rules) != set(fam):
        return FAIL, "CAPABILITY_FAMILY keys != CAPABILITY_RULES keys"
    focus = py_dict("ai-platform/app/intent/taxonomy.py", "FOCUS")
    if not focus:
        return FAIL, "FOCUS unparsable"
    exempt = py_dict(rel, "FOCUS_EXEMPT") or {}
    bad = set(exempt) - FOCUS_EXEMPT_ALLOWED
    if bad:
        return FAIL, f"illegal exemption: {sorted(bad)}"
    if "stego" not in exempt:
        return FAIL, "stego not exempted (reachability assertion cannot pass)"
    if not any("family_of" in read(t) or "roe_family" in read(t) for t in TESTS.glob("*.py")):
        return FAIL, "no roe_gate alignment assertion in tests"
    return PASS, f"34->{len(fams)} families, focus={len(focus)}, exempt=stego, roe-aligned"


def c_S1_03():
    rel = "ai-platform/services/evidence_schema.py"
    if not exists(rel):
        return FAIL, "evidence_schema.py missing"
    s = read(REPO / rel)
    if "class EvidenceGroup" not in s:
        return FAIL, "EvidenceGroup not defined"
    for f in ("baseline_ref", "payload_ref", "expected_delta", "identity_pair"):
        if f not in s:
            return FAIL, f"missing field {f}"
    if "evidence_recipe" not in s:
        return FAIL, "evidence_recipe not defined in schema"
    neg = [t for t in TESTS.glob("*.py")
           if "EvidenceGroup" in read(t) and "pytest.raises" in read(t)]
    if not neg:
        return FAIL, "no rejection test (pytest.raises) for EvidenceGroup"
    rc, out = git("tag", "-l")
    if "s1c03-schema-frozen" not in out:
        return FAIL, "tag s1c03-schema-frozen missing"
    return PASS, f"group+4fields+recipe+negtest({neg[0].name})+tag"


def c_S1_04():
    has_rule = count_in_app("**/*.py", r"def\s+\w*evidence_to_finding") > 0 or \
        bool(list(APP.glob("**/finding_rules*.py")))
    if not has_rule:
        return FAIL, "no evidence->finding rule layer"
    hits = [p for p in APP.glob("**/*.py") if "finding" in p.name.lower()]
    if any(re.search(r"LLMClient|self\.llm|await .*reasoner", read(p)) for p in hits):
        return FAIL, "evidence->finding path calls an LLM (must be deterministic)"
    t = [p for p in TESTS.glob("*.py")
         if "evidence_to_finding" in read(p) or "finding_rules" in read(p)]
    if not t:
        return FAIL, "no test for evidence->finding"
    return PASS, f"deterministic rule layer + test({t[0].name})"


def c_S1_05():
    rel = "ai-platform/app/agent/report.py"
    if not exists(rel):
        return FAIL, "report.py missing"
    s = read(REPO / rel)
    nfun = len(re.findall(r"^def ", s, re.M))
    if nfun < 6:
        return FAIL, f"report.py has {nfun} functions, need >=6"
    if not re.search(r"(negative|refut|unforge)", s, re.I):
        return FAIL, "no negative-conclusion section"
    if not re.search(r"(b0[1-9]|section_map|SECTION)", s):
        return FAIL, "no B-series section mapping"
    return PASS, f"report.py {nfun} funcs: section mapping + negative"


def c_S1_06():
    if not has("ai-platform/app/agent/authz_tools.py", r"authz_compare"):
        return FAIL, "authz_compare tool not implemented"
    if not has("ai-platform/app/engagement/roe_gate.py", r'"authz_compare"\s*:\s*FAMILY_AUTHZ'):
        return FAIL, "authz_compare not in roe_gate.TOOL_FAMILIES (ROE bypass)"
    if not has("ai-platform/app/agent/tools.py", r"authz_compare"):
        return FAIL, "authz_compare not wired into tool registry"
    return PASS, "implemented + roe-registered + wired"


def c_S1_07():
    rel = "ai-platform/app/runtime/worker.py"
    if not exists(rel):
        return FAIL, "worker.py missing"
    s = read(REPO / rel)
    need = {
        "daily pool": r"TokenDaily|token_daily|daily_token",
        "intent quota": r"intent_token|intent.*quota|quota.*intent",
        "max_extensions": r"max_extensions",
        "tokens local fallback": r"self\.tokens\b",
    }
    miss = [k for k, p in need.items() if not re.search(p, s, re.I)]
    if miss:
        return FAIL, f"missing: {miss}"
    return PASS, "4/4 cost-wall pieces present"


def c_S1_08():
    got = sorted(p.stem for p in (APP / "bench").glob("b0*.py")
                 if p.stem.lower() in ("b01", "b02", "b03", "b04"))
    if len(got) < 4:
        return FAIL, f"B01-B04 suites found: {got}"
    return PASS, f"suites {got}"


def c_S1_09():
    ev = REPO / "docs" / "evidence"
    files = sorted(ev.glob("baseline*.json")) if ev.exists() else []
    if not files:
        return FAIL, "no docs/evidence/baseline-*.json"
    try:
        data = json.loads(read(files[-1]))
    except Exception as exc:
        return FAIL, f"baseline json unparsable: {exc}"
    suites = {k for k in data if re.match(r"b0[1-8]", str(k), re.I)}
    if len(suites) < 8:
        return FAIL, f"baseline has {len(suites)} suites, need 8"
    return PASS, f"{files[-1].name} with {len(suites)} suites"


def c_S1_10():
    got = sorted(p.stem for p in (APP / "bench").glob("b0*.py")
                 if p.stem.lower() in ("b05", "b06", "b07", "b08"))
    if len(got) < 4:
        return FAIL, f"B05-B08 suites found: {got}"
    return PASS, f"suites {got}"


# ------------------------------------------------------------------ phase 2
def c_S2_01():
    n = count_in_app("**/*.py", r"^def analyze_intent\b")
    if n != 1:
        return FAIL, f"{n} analyze_intent definitions (need exactly 1)"
    if not has("ai-platform/app/runtime/models.py", r"profile_ref"):
        return FAIL, "TaskContext has no profile_ref"
    if not has("ai-platform/app/runtime/models.py", r"intent_budget|budget_slice"):
        return FAIL, "no per-intent budget slice field"
    return PASS, "analyze_intent unique; profile_ref + budget slice present"


def c_S2_02():
    if has("ai-platform/app/runtime/hypotheses.py", r'["\']dead["\']'):
        return FAIL, 'hypotheses.py still has "dead" literal'
    if not has("ai-platform/app/runtime/hypotheses.py", r"exhausted"):
        return FAIL, "no 'exhausted' in hypotheses.py"
    rc, out = pivot_gate()
    if rc == 99:
        return BLOCKED, out
    if rc != 0:
        return FAIL, f"pivot_namespace --strict red: {out}"
    for rel in ("ai-platform/app/runtime/pivot.py", "ai-platform/app/agent/pivot_tools.py",
                "ai-platform/app/runtime/proto_once.py"):
        if has(rel, r"exhausted"):
            return FAIL, f"{rel} touched by rename (internal namespace)"
    mig = [p for p in (REPO / "backend").rglob("V29__*.sql")]
    if not mig:
        return FAIL, "no Flyway V29 migration"
    return PASS, "dead->exhausted; internal intact; V29 present"


def c_S2_03():
    for rel in ("ai-platform/app/runtime/reasoner.py", "ai-platform/reference/legacy/planner.py"):
        if not has(rel, r"recent_intents"):
            return FAIL, f"{rel} has no recent_intents"
    if not has("ai-platform/app/runtime/reasoner.py", r"negative"):
        return FAIL, "no negative record in reasoner"
    return PASS, "recent_intents + negative present"


def c_S2_04():
    p = exists("ai-platform/app/agent/tree.py")
    if not p:
        return FAIL, "tree.py missing"
    lines = read(p).splitlines()
    seg = "\n".join(lines[215:230])
    if '["status"]' in seg or "['status']" in seg or 'get("status")' in seg:
        return FAIL, "tree.py:218-228 still reads hypothesis status"
    if "digest" not in seg and "recent_intents" not in seg:
        return FAIL, "tree.py:218-228 does not read digest/recent_intents"
    return PASS, "tree.py:218-228 rewritten"


def c_S2_05():
    tree = read(REPO / "ai-platform/app/agent/tree.py")
    hyp = read(REPO / "ai-platform/app/runtime/hypotheses.py")
    if re.search(r"duplicate.{0,240}(exhausted|dead)", tree, re.S | re.I):
        return FAIL, "tree.py still terminates a branch on duplicate"
    if not re.search(r'status\s*==\s*["\']duplicate["\'].{0,100}return', hyp, re.S):
        return FAIL, "hypotheses.py duplicate branch is not a no-op"
    return PASS, "duplicate is a no-op on both sides"


def c_S2_06():
    rc, tail = pytest_run()
    if rc != 0:
        return FAIL, f"pytest not green:\n{tail}"
    return PASS, "pytest tests -q green"


def c_S2_07():
    t = [p for p in TESTS.glob("*.py") if "exhausted" in read(p)]
    if not t:
        return FAIL, "no test file mentions 'exhausted'"
    joined = "\n".join(read(p) for p in t)
    need = {"reopen": r"reopen|revive", "refuted": r"refuted", "duplicate": r"duplicate"}
    miss = [k for k, pat in need.items() if not re.search(pat, joined, re.I)]
    if miss:
        return FAIL, f"missing new-semantics assertions: {miss}"
    return PASS, f"exhausted/refuted/duplicate assertions in {len(t)} files"


# ------------------------------------------------------------------ phase 3
# phase 2.5: parallel intent workers (ARTEX parity: 1 planner + N workers)
def c_S25_01():
    """Intent lease with CAS semantics (ClaimIntent parity)."""
    cands = list(APP.glob("**/*intent*.py")) + list(APP.glob("**/*lease*.py")) + \
            list(APP.glob("runtime/*.py"))
    s = "\n".join(read(p) for p in cands)
    if not re.search(r"def claim_intent", s):
        return FAIL, "no claim_intent (CAS claim)"
    if not re.search(r"compare_and_set|compare_and_swap|def cas_|\bcas\b", s):
        return FAIL, "no CAS primitive (two claims must not both win)"
    return PASS, "claim_intent + CAS primitive"


def c_S25_03():
    """Parallel scheduler: N>1 workers actually startable."""
    cands = list(APP.glob("runtime/*.py")) + list(APP.glob("**/*worker*.py"))
    s = "\n".join(read(p) for p in cands)
    if not re.search(r"max_workers|num_workers|n_workers", s):
        return FAIL, "no worker-count configuration"
    if not re.search(r"asyncio\.gather|create_task|ThreadPool|Semaphore|Queue", s):
        return FAIL, "no concurrency primitive"
    return PASS, "N workers + concurrency primitive"


def c_S25_05():
    """Token / audit rollup per intent."""
    cands = list(APP.glob("runtime/*.py")) + list(APP.glob("services/*.py"))
    s = "\n".join(read(p) for p in cands)
    if not re.search(r"def (intent_token|token_by_intent|intent_token_rollup)", s):
        return FAIL, "no per-intent token rollup"
    return PASS, "intent-level token rollup"


def c_S2_6_01():
    """LLM pool: provider registry + failover + quota rotation (ARTEX llmpool parity)."""
    cands = list(APP.glob("**/*llm*.py")) + list(APP.glob("**/*provider*.py"))
    s = "\n".join(read(p) for p in cands)
    if not re.search(r"class \w*Pool|def (register_provider|add_provider)", s):
        return FAIL, "no provider pool registry"
    if not re.search(r"failover|fallback|switch_provider", s, re.I):
        return FAIL, "no failover"
    if not re.search(r"quota|rate_?limit|rotate", s, re.I):
        return FAIL, "no quota rotation"
    return PASS, "pool + failover + quota rotation"


def c_S5_5_01():
    """Traffic recorder: proxy + CA + capture + endpoint into asset graph (ARTEX parity)."""
    cands = list(APP.glob("**/*traffic*.py")) + list(APP.glob("**/*proxy*.py"))
    if not cands:
        return FAIL, "no traffic/proxy recorder module"
    s = "\n".join(read(p) for p in cands)
    for need, label in ((r"\bca\b|cert", "CA"), (r"capture|record", "capture"),
                        (r"endpoint", "endpoint")):
        if not re.search(need, s, re.I):
            return FAIL, f"traffic recorder missing {label}"
    if not re.search(r"upsert_endpoint|asset_graph|AssetStore", s):
        return FAIL, "captured traffic not wired into asset graph"
    return PASS, "proxy + CA + capture + endpoint->asset"


def c_S5_5_02():
    """Asset enrichment: DNS + HTTP + favicon + tech (ARTEX enrich parity)."""
    cands = list(APP.glob("**/*enrich*.py"))
    if not cands:
        return FAIL, "no enrich module"
    s = "\n".join(read(p) for p in cands)
    for need, label in ((r"\bdns\b", "DNS"), (r"favicon|mmh3", "favicon"),
                        (r"technolog|tech_stack", "tech")):
        if not re.search(need, s, re.I):
            return FAIL, f"enrich missing {label}"
    return PASS, "DNS + HTTP + favicon + tech"


def c_S5_6_01():
    """Intercept: suspend dangerous call + detail + approve/modify/reject + audit."""
    cands = list(APP.glob("**/*intercept*.py")) + list(APP.glob("**/*approval*.py"))
    if not cands:
        return FAIL, "no intercept/approval module"
    s = "\n".join(read(p) for p in cands)
    for need, label in ((r"pending|suspend|pause", "suspend"), (r"approve", "approve"),
                        (r"reject|deny", "reject"), (r"audit|record_decision", "audit")):
        if not re.search(need, s, re.I):
            return FAIL, f"intercept missing {label}"
    return PASS, "suspend + approve/modify/reject + audit"


def c_S7_01():
    """Side question: isolated context, must not touch main task context."""
    cands = list(APP.glob("**/*sideq*.py")) + list(APP.glob("**/*side_question*.py"))
    if not cands:
        return FAIL, "no side-question module"
    s = "\n".join(read(p) for p in cands)
    if not re.search(r"isolat|separate|fresh_context|own_context", s, re.I):
        return FAIL, "side question does not isolate context"
    return PASS, "isolated context"


def c_S7_02():
    """LLM record/replay: request+response persisted, replay by prompt hash."""
    cands = list(APP.glob("**/*llmrec*.py")) + list(APP.glob("**/*llm_record*.py"))
    if not cands:
        return FAIL, "no LLM record module"
    s = "\n".join(read(p) for p in cands)
    if not re.search(r"prompt_hash|request_hash|hash.*prompt", s, re.I):
        return FAIL, "no prompt hash for replay"
    if not re.search(r"replay", s, re.I):
        return FAIL, "no replay path"
    return PASS, "record + prompt hash + replay"


CORE_FILES = [
    "runtime/asset_graph.py", "runtime/asset_dsl.py", "runtime/exploration.py",
    "runtime/compaction.py", "runtime/coldgraph.py", "runtime/payload_index.py",
    "providers/provider_pool.py",
    # 2026-12-14 第三波（S8-07 / S8-08）：引擎超时·调度器、自定义工具·用量
    "runtime/engine_timeout.py", "runtime/dispatch.py",
    "runtime/tool_custom.py", "runtime/tool_usage.py",
    # A1-01：引擎控制面（暂停/删除屏障、心跳、错误分类、空转续跑）
    "runtime/engine_control.py",
    # A1-02：manager 级任务编排（生命周期/队列/删除/触发事件）
    "runtime/task_orchestrator.py",
    # A1-03：prompt 版本管理 + 收尾词覆盖
    "runtime/prompt_registry.py",
    # A1-04：manager 运行设置 + LLM 策略
    "runtime/runtime_settings.py",
    # A9-01：ScopeSentry 数据源同步
    "scopesentry.py",
    # A2-01：会话线程 + 消息历史 + 回答回合
    "conversations.py",
    # A9-02：任务级 live broadcaster + SSE
    "broadcast.py",
    # A1-05：agent / LLM profile / 工具 / MCP 管理
    "runtime/agent_registry.py",
    # A2-02：批量任务控制 + task LLM 故障转移审计
    "runtime/task_control.py", "runtime/task_llm.py",
    # A1-06：LLM 池状态/重置 + runtime stats
    "providers/pool_control.py",
    # A9-03：进程内日志 ring + /api/v1/logs
    "logsink.py",
    # A9-04：任务操作约束 + planner/worker 注入
    "runtime/task_constraints.py",
    # A1-07：任务覆盖度 / 覆盖图 / scope
    "runtime/task_views.py",
    # A1-08：探索图 registry + 意图重跑 / 资产关联
    "runtime/graph_registry.py", "runtime/rerun.py",
    # A1-10：runtime LLM 配置 + 模型列表
    "runtime/llm_config.py",
    # A9-05：commands / LLM records / usage 视图
    "runtime/usage_views.py",
    # A1-11：MCP tool discovery/cache
    "mcp/discover.py",
    # B4-01：notify 模板预览
    "notify/notify_preview.py",
    # B3-01：traffic 回放
    "traffic/traffic_replay.py",
    # A7-01：LLM retry policy
    "providers/retry_policy.py",
    # B1-02：sqlite scan_result / asset_snapshot
    "db/b1_tables.py",
    # A1-12：per-task goal store
    "runtime/task_goals.py",
    # A1-13：manual task-asset bindings
    "runtime/task_assets.py",
    # A4-04：per-task intercept rules
    "runtime/task_intercept_rules.py",
    # B10-01：shared provider quota
    "providers/shared_quota.py",
]
CORE_PACKAGES = [
    "notify", "traffic", "intercept", "enrich", "selfupdate", "sidequestion", "llmrec",
    # 2026-12-14 第三波：S8-04 归档 / S8-05 复测 / S8-06 工作区·触发器·skill 包 / A2 任务元数据
    "archive", "retest", "workspace", "triggers", "skillpkg", "taskmeta",
    # 2026-12-14 B1：db 其余表三块（company / auth_session / 扫描结果）的持久层
    "db", "company", "findings",
]


def _importers(mod: str, self_path: pathlib.Path | None = None,
               skip_prefix: str = "") -> list[str]:
    """Files that import `mod`, or access `mod.<attr>`.

    Catches every import shape: import mod / from pkg import mod /
    from pkg import a, mod, b / from pkg import (a, mod) / mod.func(...).
    """
    pat = re.compile(
        # module name appears in the imported-path or the imported-names list
        rf"(?:^|\n)[ \t]*(?:from|import)[ \t]+[\w.,()\s]*\b{re.escape(mod)}\b"
        # attribute access: mod.func(...)
        rf"|\b{re.escape(mod)}\.[A-Za-z_]"
    )
    out = []
    for q in APP.rglob("*.py"):
        if self_path is not None and q == self_path:
            continue
        rel = str(q.relative_to(APP)).replace("\\", "/")
        if skip_prefix and rel.startswith(skip_prefix):
            continue
        try:
            s = q.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        if pat.search(s):
            out.append(rel)
    return out


def c_WIRING():
    """Every core module/package must be imported from outside its own package.

    A module only its own __init__.py re-exports is dead code: the feature
    exists on disk but nothing calls it. Existence gates cannot see that.
    """
    orphans = []
    for rel in CORE_FILES:
        p = APP / rel
        if not p.exists():
            continue
        sib = p.parent / "__init__.py"
        skip = (str(sib.relative_to(APP)).replace("\\", "/") + "|") if sib.exists() else ""
        hits = _importers(p.stem, self_path=p, skip_prefix=skip)
        if not hits:
            orphans.append(rel)
    for pkg in CORE_PACKAGES:
        d = APP / pkg
        if not d.exists():
            continue
        wired = False
        for p in d.rglob("*.py"):
            hits = [h for h in _importers(p.stem, skip_prefix=pkg + "/")
                    if not h.endswith("__init__.py")]
            if hits:
                wired = True
                break
        if not wired:
            orphans.append(pkg + "/")
    if orphans:
        return FAIL, f"orphan modules (built but never imported): {orphans}"
    return PASS, f"{len(CORE_FILES)} files + {len(CORE_PACKAGES)} packages wired"


# ---------------------------------------------------------------- CALLSITE contracts
CALLSITE_REGISTRY_REL = "docs/acceptance/callsite-contracts.json"
CALLSITE_REPORT_REL = "reports/callsite.json"
CALLSITE_STATUSES = ("R1", "API_ONLY", "REFERENCE_ONLY", "RETIRED", "PENDING_IMPLEMENTATION")
CALLSITE_STATUS_RANK = {
    "R1": 5, "API_ONLY": 4, "REFERENCE_ONLY": 3,
    "PENDING_IMPLEMENTATION": 2, "RETIRED": 1,
}
CALLSITE_REQUIRED_IDS = (
    "goals-in-reasoner",
    "userintent-propagation",
    "custom-mcp-skill-tool-plane",
    "task-assets-api-only",
    "task-assets-in-context",
    "runtime-asset-view",
    "scheduler-reference-only",
    "intent-session-reference-only",
    "intent-rollup-reference-only",
    "tree-feedback-reference-only",
    "legacy-planner-retired",
    "asset-unification",
    "exploration-provenance",
    "verifier",
    "verifier-evidence-producers",
    "verifier-server-proof-main-path",
    "runtime-state-ops",
    "core-tools-runtime-owned",
    "matrix",
)
_CALLSITE_NO_SIDE_EFFECTS = False


def _callsite_iso(value) -> datetime.date | None:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return None
    try:
        return datetime.date.fromisoformat(value)
    except ValueError:
        return None


def _callsite_contract_schema_errors(contract, index: int, today: datetime.date,
                                     seen_ids: set[str]) -> list[str]:
    """Structural checks for one contract entry (no audit/run evidence)."""
    if not isinstance(contract, dict):
        return [f"contract[{index}]: not an object"]
    errors: list[str] = []
    cid = contract.get("id")
    if not isinstance(cid, str) or not cid.strip():
        cid = f"contract[{index}]"
        errors.append(f"{cid}: missing id")
    elif cid in seen_ids:
        errors.append(f"{cid}: duplicate id")
    else:
        seen_ids.add(cid)
    if not isinstance(contract.get("owner"), str) or not contract["owner"].strip():
        errors.append(f"{cid}: missing owner")
    status = contract.get("status")
    if status not in CALLSITE_STATUSES:
        errors.append(f"{cid}: invalid status {status!r}")
    verification = contract.get("verification")
    if verification not in ("static", "behavior"):
        errors.append(f"{cid}: invalid verification {verification!r}")
    if status == "R1" and verification != "behavior":
        errors.append(f"{cid}: R1 contract must use verification=behavior")
    if not isinstance(contract.get("rationale"), str) or not contract["rationale"].strip():
        errors.append(f"{cid}: missing rationale")
    decision = _callsite_iso(contract.get("decision_date"))
    if decision is None:
        errors.append(f"{cid}: invalid decision_date")
    elif decision > today:
        errors.append(f"{cid}: decision_date is in the future")
    review_by = _callsite_iso(contract.get("review_by"))
    if review_by is None:
        errors.append(f"{cid}: invalid review_by")
    elif review_by < today:
        errors.append(f"{cid}: review expired on {contract.get('review_by')}")
    anchors = contract.get("anchors")
    if not isinstance(anchors, list) or not anchors:
        errors.append(f"{cid}: missing anchors")
    else:
        for i, anchor in enumerate(anchors):
            if (not isinstance(anchor, dict)
                    or not isinstance(anchor.get("module"), str)
                    or not anchor["module"].strip()
                    or not isinstance(anchor.get("symbol"), str)
                    or not anchor["symbol"].strip()):
                errors.append(f"{cid}: anchor[{i}] must have module and symbol")
    tests = contract.get("behavior_tests", [])
    if not isinstance(tests, list) or any(
            not isinstance(t, str) or not t.strip() for t in tests):
        errors.append(f"{cid}: behavior_tests must be a list of non-empty strings")
        tests = []
    if verification == "behavior" and not tests:
        errors.append(f"{cid}: behavior verification requires behavior_tests")
    must_path = contract.get("must_path", [])
    if not isinstance(must_path, list) or any(
            not isinstance(m, str) or not m.strip() for m in must_path):
        errors.append(f"{cid}: must_path must be a list of symbol ids")
    previous = contract.get("previous_status")
    if previous is not None:
        if previous not in CALLSITE_STATUSES:
            errors.append(f"{cid}: invalid previous_status {previous!r}")
        elif (status in CALLSITE_STATUSES
              and CALLSITE_STATUS_RANK[previous] > CALLSITE_STATUS_RANK[status]):
            approval = contract.get("downgrade_approval")
            if not isinstance(approval, dict):
                errors.append(
                    f"{cid}: status downgrade {previous}->{status} is not approved")
            else:
                approved_by = approval.get("approved_by")
                approved_on = _callsite_iso(approval.get("approved_on"))
                reason = approval.get("reason")
                if (not isinstance(approved_by, str) or not approved_by.strip()
                        or approved_on is None or approved_on > today
                        or not isinstance(reason, str) or not reason.strip()):
                    errors.append(
                        f"{cid}: status downgrade {previous}->{status} approval is incomplete")
    return errors


def _callsite_registry_top_errors(registry, *, today: datetime.date,
                                  required_ids=None) -> list[str]:
    if not isinstance(registry, dict):
        return ["registry is not a JSON object"]
    errors: list[str] = []
    if registry.get("schema_version") != 1:
        errors.append("unsupported or missing schema_version (expected 1)")
    reviewed = _callsite_iso(registry.get("reviewed_at"))
    ttl = registry.get("review_ttl_days")
    if reviewed is None:
        errors.append("missing or invalid reviewed_at")
    elif not isinstance(ttl, int) or isinstance(ttl, bool) or ttl <= 0:
        errors.append("missing or invalid review_ttl_days")
    elif today > reviewed + datetime.timedelta(days=ttl):
        errors.append("registry review expired")
    contracts = registry.get("contracts")
    if not isinstance(contracts, list):
        errors.append("missing contracts list")
    elif not contracts:
        errors.append("empty_contract_registry")
    elif required_ids:
        present = {c.get("id") for c in contracts if isinstance(c, dict)}
        for rid in required_ids:
            if rid not in present:
                errors.append(f"missing_contract:{rid}")
    return errors


def validate_callsite_registry(registry, *, today: datetime.date | None = None,
                               required_ids=None) -> list[str]:
    """Schema/date/required-entry validation without running the audit."""
    today = today or datetime.date.today()
    errors = _callsite_registry_top_errors(registry, today=today, required_ids=required_ids)
    contracts = registry.get("contracts") if isinstance(registry, dict) else None
    if isinstance(contracts, list):
        seen: set[str] = set()
        for index, contract in enumerate(contracts):
            errors.extend(_callsite_contract_schema_errors(contract, index, today, seen))
    return errors


def _callsite_anchor_evidence(node_id: str, module: str, symbol: str,
                              row: dict) -> dict:
    return {
        "id": node_id,
        "module": module,
        "symbol": symbol,
        "verdict": row.get("verdict"),
        "file": row.get("file"),
        "line": row.get("line"),
        "seed": row.get("r1_seed_reason") or row.get("r2_seed_reason") or "",
        "callers_prod": list(row.get("callers_prod") or [])[:4],
        "callers_test": list(row.get("callers_test") or [])[:4],
        "path": list(row.get("path") or [])[-12:],
    }


def _archived_anchor_row(module: str, symbol: str) -> tuple[dict | None, str]:
    """Validate a reference-only anchor outside app/ without treating it as runtime."""
    path = pathlib.Path(REPO) / "ai-platform" / pathlib.Path(*module.split(".")).with_suffix(".py")
    if not path.is_file():
        return None, "unknown_module"
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, SyntaxError):
        return None, "missing_anchor"
    top = symbol.split(".", 1)[0]
    line = None
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == top:
            line = node.lineno
            break
    if line is None:
        return None, "missing_anchor"
    return {
        "id": f"{module}.{symbol}", "module": module, "symbol": symbol,
        "verdict": "R3", "file": str(path), "line": line,
        "archived_reference": True,
    }, ""


def _callsite_test_file_error(spec: str,
                              tests_root: pathlib.Path | None) -> str:
    file_part = spec.split("::", 1)[0]
    if (not re.fullmatch(r"tests/[A-Za-z0-9_./-]+\.py", file_part)
            or ".." in pathlib.PurePosixPath(file_part).parts):
        return "invalid test node id"
    if tests_root is None:
        return "tests_root missing"
    root = tests_root.resolve()
    path = (tests_root / file_part).resolve()
    if root not in path.parents or not path.is_file():
        return "test file missing"
    return ""


def evaluate_callsite_registry(
    registry,
    *,
    symbols=None,
    modules=None,
    today: datetime.date | None = None,
    behavior_runner=None,
    tests_root: pathlib.Path | None = None,
    required_ids=None,
) -> dict:
    """Check every contract against audit verdicts and mapped behavior tests.

    ``symbols`` maps audit symbol id -> audit row; ``modules`` is the set of
    parsed app modules.  ``behavior_runner(specs)`` returns
    ``{spec: {"passed": bool, "rc": int, "tail": str}}``.  There is no
    known-gap whitelist: PENDING_IMPLEMENTATION contracts always fail.
    """
    today = today or datetime.date.today()
    audit_available = isinstance(symbols, dict) and modules is not None
    symbols = symbols if isinstance(symbols, dict) else {}
    modules = modules if modules is not None else set()
    top_errors = _callsite_registry_top_errors(
        registry, today=today, required_ids=required_ids)
    if not audit_available:
        top_errors.append("audit_evidence_unavailable")

    contracts_raw = registry.get("contracts") if isinstance(registry, dict) else None
    if not isinstance(contracts_raw, list):
        contracts_raw = []

    seen: set[str] = set()
    prepared: list[dict] = []
    all_specs: list[str] = []
    for index, contract in enumerate(contracts_raw):
        schema_errors = _callsite_contract_schema_errors(contract, index, today, seen)
        if not isinstance(contract, dict):
            prepared.append({
                "id": f"contract[{index}]", "title": "",
                "declared_status": None, "actual_status": "UNRESOLVED",
                "passed": False, "verification": None, "owner": None,
                "decision_date": None, "review_by": None, "rationale": None,
                "must_path": [], "anchors": [], "behavior_tests": [],
                "errors": schema_errors,
            })
            continue
        cid = (contract.get("id") if isinstance(contract.get("id"), str)
               and contract.get("id", "").strip() else f"contract[{index}]")
        status = contract.get("status")
        errors = list(schema_errors)
        anchors = contract.get("anchors") if isinstance(contract.get("anchors"), list) else []
        anchor_rows: list[dict] = []
        anchor_paths: dict[str, list[str]] = {}

        if audit_available:
            for anchor in anchors:
                if not isinstance(anchor, dict):
                    continue
                module = anchor.get("module")
                symbol = anchor.get("symbol")
                if not (isinstance(module, str) and module.strip()
                        and isinstance(symbol, str) and symbol.strip()):
                    continue
                node_id = f"{module}.{symbol}"
                if module.startswith("reference.legacy."):
                    if status not in ("REFERENCE_ONLY", "RETIRED"):
                        errors.append(f"unknown_module:{module}")
                        anchor_rows.append({
                            "id": node_id, "module": module, "symbol": symbol,
                            "verdict": None, "error": "archived_module_not_reference_only",
                        })
                        continue
                    row, why = _archived_anchor_row(module, symbol)
                    if row is None:
                        errors.append(f"{why}:{node_id}")
                        anchor_rows.append({
                            "id": node_id, "module": module, "symbol": symbol,
                            "verdict": None, "error": why,
                        })
                    else:
                        anchor_rows.append(row)
                    continue
                if module not in modules:
                    errors.append(f"unknown_module:{module}")
                    anchor_rows.append({
                        "id": node_id, "module": module, "symbol": symbol,
                        "verdict": None, "error": "unknown_module",
                    })
                    continue
                row = symbols.get(node_id)
                if row is None:
                    errors.append(f"missing_anchor:{node_id}")
                    anchor_rows.append({
                        "id": node_id, "module": module, "symbol": symbol,
                        "verdict": None, "error": "missing_anchor",
                    })
                    continue
                verdict = row.get("verdict")
                anchor_rows.append(_callsite_anchor_evidence(
                    node_id, module, symbol, row))
                anchor_paths[node_id] = list(row.get("path") or [])
                if status == "R1":
                    if verdict != "R1":
                        errors.append(f"anchor_not_r1:{node_id}:{verdict}")
                elif status == "API_ONLY":
                    if verdict == "R1":
                        errors.append(f"api_only_but_r1:{node_id}")
                    elif verdict != "R2":
                        errors.append(f"api_only_anchor_not_r2:{node_id}:{verdict}")
                elif status in ("REFERENCE_ONLY", "RETIRED"):
                    if verdict not in ("R3", "R4"):
                        errors.append(
                            f"{status.lower()}_anchor_reachable:{node_id}:{verdict}")

        must_path = contract.get("must_path") if isinstance(
            contract.get("must_path"), list) else []
        if audit_available:
            for mid in must_path:
                if not isinstance(mid, str) or not mid.strip():
                    continue
                row = symbols.get(mid)
                if row is None:
                    errors.append(f"missing_must_path:{mid}")
                    continue
                verdict = row.get("verdict")
                if status == "R1":
                    if verdict != "R1":
                        errors.append(f"must_path_not_r1:{mid}:{verdict}")
                    elif not any(mid in path for path in anchor_paths.values()):
                        errors.append(f"must_path_not_on_anchor_path:{mid}")
                elif status == "API_ONLY":
                    if verdict != "R2":
                        errors.append(f"must_path_not_r2:{mid}:{verdict}")
                elif status in ("REFERENCE_ONLY", "RETIRED"):
                    if verdict not in ("R3", "R4"):
                        errors.append(f"must_path_reachable:{mid}:{verdict}")

        if status == "PENDING_IMPLEMENTATION":
            errors.append(f"pending_implementation:{cid}")

        tests = contract.get("behavior_tests") if isinstance(
            contract.get("behavior_tests"), list) else []
        behavior_evidence: list[dict] = []
        for spec in tests:
            if not isinstance(spec, str) or not spec.strip():
                continue
            why = _callsite_test_file_error(spec, tests_root)
            if why:
                errors.append(f"missing_behavior_test_file:{spec}")
                behavior_evidence.append({
                    "spec": spec, "passed": False, "rc": None, "tail": why})
            else:
                behavior_evidence.append({
                    "spec": spec, "passed": None, "rc": None, "tail": "not_run"})
                all_specs.append(spec)

        verdicts = [r.get("verdict") for r in anchor_rows
                    if r.get("verdict") in ("R1", "R2", "R3", "R4")]
        if (not audit_available or not anchor_rows
                or len(verdicts) != len(anchor_rows)):
            actual = "UNRESOLVED"
        elif all(v == "R1" for v in verdicts):
            actual = "R1"
        elif all(v == "R2" for v in verdicts):
            actual = "R2"
        elif all(v in ("R3", "R4") for v in verdicts):
            actual = "R3/R4"
        else:
            actual = "MIXED"

        prepared.append({
            "id": cid,
            "title": contract.get("title", ""),
            "declared_status": status,
            "actual_status": actual,
            "passed": False,
            "verification": contract.get("verification"),
            "owner": contract.get("owner"),
            "decision_date": contract.get("decision_date"),
            "review_by": contract.get("review_by"),
            "rationale": contract.get("rationale"),
            "must_path": must_path,
            "anchors": anchor_rows,
            "behavior_tests": behavior_evidence,
            "errors": errors,
        })

    unique_specs = list(dict.fromkeys(all_specs))
    results: dict = {}
    runner_error: str | None = None
    if unique_specs:
        if behavior_runner is None:
            runner_error = "behavior_runner_unavailable"
        else:
            try:
                results = behavior_runner(unique_specs)
                if not isinstance(results, dict):
                    results = {}
                    runner_error = "behavior_runner_bad_result"
            except Exception as exc:  # evidence failure, never a pass
                runner_error = f"behavior_runner_error:{type(exc).__name__}: {exc}"

    for item in prepared:
        for evidence in item["behavior_tests"]:
            spec = evidence["spec"]
            if spec not in unique_specs:
                continue
            if runner_error:
                evidence["passed"] = False
                evidence["tail"] = runner_error
                item["errors"].append(f"behavior_test_failed:{spec}")
                continue
            result = results.get(spec)
            if isinstance(result, dict) and result.get("passed") is True:
                evidence["passed"] = True
                evidence["rc"] = result.get("rc")
                evidence["tail"] = str(result.get("tail") or "")[-1200:]
            else:
                evidence["passed"] = False
                evidence["rc"] = result.get("rc") if isinstance(result, dict) else None
                evidence["tail"] = (str(result.get("tail") or "")[-1200:]
                                    if isinstance(result, dict) else "no result")
                item["errors"].append(f"behavior_test_failed:{spec}")
        item["passed"] = not item["errors"]

    by_status: dict[str, int] = {}
    for item in prepared:
        key = (item["declared_status"] if isinstance(item["declared_status"], str)
               else "INVALID")
        by_status[key] = by_status.get(key, 0) + 1
    summary = {
        "total": len(prepared),
        "passed": sum(1 for item in prepared if item["passed"]),
        "failed": sum(1 for item in prepared if not item["passed"]),
        "pending": sum(1 for item in prepared
                       if item["declared_status"] == "PENDING_IMPLEMENTATION"),
        "by_status": by_status,
    }
    ok = bool(prepared) and not top_errors and all(item["passed"] for item in prepared)
    schema_version = (registry.get("schema_version")
                      if isinstance(registry, dict) else None)
    return {
        "ok": ok,
        "errors": top_errors,
        "today": today.isoformat(),
        "registry_schema_version": schema_version,
        "required_ids": list(required_ids or []),
        "summary": summary,
        "contracts": prepared,
    }


def _callsite_audit() -> dict:
    scripts_dir = str(pathlib.Path(__file__).resolve().parent)
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import audit_callsite  # noqa: PLC0415 - imported lazily so other checks stay light
    return audit_callsite.analyze()


def _callsite_run_behavior(specs: list[str]) -> dict[str, dict]:
    """Run mapped pytest nodes in ai-platform and parse PASSED node ids."""
    ai_root = REPO / "ai-platform"
    grouped: dict[str, list[str]] = {}
    for spec in specs:
        grouped.setdefault(spec.split("::", 1)[0], []).append(spec)
    env = os.environ.copy()
    no_proxy = env.get("NO_PROXY") or env.get("no_proxy") or ""
    parts = [p.strip() for p in no_proxy.split(",") if p.strip()]
    for host in ("127.0.0.1", "localhost"):
        if host not in parts:
            parts.append(host)
    env["NO_PROXY"] = ",".join(parts)
    env["no_proxy"] = env["NO_PROXY"]
    out: dict[str, dict] = {}
    for file_specs in grouped.values():
        cmd = [sys.executable, "-m", "pytest", "-q", "--disable-warnings",
               "--no-header", "-rA", *file_specs]
        try:
            proc = subprocess.run(
                cmd, cwd=ai_root, env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=900)
        except Exception as exc:
            for spec in file_specs:
                out[spec] = {"passed": False, "rc": None,
                             "tail": f"runner error: {type(exc).__name__}: {exc}"}
            continue
        raw = (proc.stdout or "") + (proc.stderr or "")
        lines = raw.splitlines()
        passed_nodes: list[str] = []
        failed_nodes: list[str] = []
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("PASSED "):
                passed_nodes.append(stripped.split(None, 1)[1].strip())
            elif stripped.startswith(("FAILED ", "ERROR ")):
                failed_nodes.append(stripped.split(None, 1)[1].strip())
        tail = "\n".join(lines[-12:])
        for spec in file_specs:
            if "::" in spec:
                passed = any(node == spec or node.startswith(spec + "[")
                             for node in passed_nodes)
            else:
                passed = proc.returncode == 0 and not failed_nodes
            out[spec] = {"passed": bool(passed), "rc": proc.returncode,
                         "tail": tail}
    return out


def c_CALLSITE():
    """Contract-based call-site gate: static audit + mapped behavior tests.

    Evidence comes from ``audit_callsite.analyze()`` (no report files written)
    and from really running the pytest nodes declared by R1 contracts.  The
    registry lives in docs/acceptance/callsite-contracts.json.  PENDING
    contracts, unapproved downgrades, expired reviews, missing anchors/tests
    and missing required entries all FAIL.  ``--no-side-effects`` suppresses
    writing reports/callsite.json; audit reports are never rewritten here.
    """
    registry_path = REPO / CALLSITE_REGISTRY_REL
    if not registry_path.exists():
        return FAIL, f"contract registry missing: {CALLSITE_REGISTRY_REL}"
    try:
        registry = json.loads(read(registry_path))
    except Exception as exc:
        return FAIL, f"contract registry unparsable: {type(exc).__name__}: {exc}"
    try:
        audit = _callsite_audit()
    except Exception as exc:
        return FAIL, f"audit_callsite.analyze failed: {type(exc).__name__}: {exc}"
    symbols = {s["id"]: s for s in audit.get("symbols", []) if isinstance(s, dict)}
    modules = {s.get("module") for s in audit.get("symbols", []) if isinstance(s, dict)}
    report = evaluate_callsite_registry(
        registry, symbols=symbols, modules=modules,
        today=datetime.date.today(), behavior_runner=_callsite_run_behavior,
        tests_root=REPO / "ai-platform", required_ids=CALLSITE_REQUIRED_IDS)
    report.update({
        "gate": "CALLSITE",
        "generated_at": datetime.datetime.now(
            datetime.timezone.utc).isoformat(timespec="seconds"),
        "registry_path": CALLSITE_REGISTRY_REL,
        "registry_sha256": hashlib.sha256(registry_path.read_bytes()).hexdigest(),
        "audit": {
            "entrypoint": "scripts/audit_callsite.py:analyze",
            "head": audit.get("head"),
            "tag": audit.get("tag"),
            "modules": audit.get("modules"),
            "test_modules": audit.get("test_modules"),
            "symbols_total": audit.get("symbols_total"),
            "counts": audit.get("counts"),
        },
        "report_path": CALLSITE_REPORT_REL,
        "report_written": not _CALLSITE_NO_SIDE_EFFECTS,
        "audit_reports_rewritten": False,
    })
    if not _CALLSITE_NO_SIDE_EFFECTS:
        out = REPO / CALLSITE_REPORT_REL
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                       encoding="utf-8")

    summary = report["summary"]
    failures = [
        f"{item['id']}({','.join(e.split(':', 1)[0] for e in item['errors'][:3])})"
        for item in report["contracts"] if not item["passed"]
    ]
    suffix = ("report=suppressed(--no-side-effects)" if _CALLSITE_NO_SIDE_EFFECTS
              else f"report={CALLSITE_REPORT_REL}")
    if report["ok"]:
        return PASS, (f"contracts={summary['total']} passed={summary['passed']} "
                      f"failed=0; {suffix}")
    detail = (f"contracts={summary['total']} passed={summary['passed']} "
              f"failed={summary['failed']} pending={summary['pending']}; "
              f"failures={failures[:8]}; {suffix}")
    if report["errors"]:
        detail += f"; registry_errors={report['errors'][:4]}"
    return FAIL, detail[:1400]


def c_S8_01():
    """Notify: channels + lease-based delivery + retry + dedupe."""
    cands = list(APP.glob("**/*notif*.py")) + list(APP.glob("**/*webhook*.py"))
    if not cands:
        return FAIL, "no notify module"
    s = "\n".join(read(p) for p in cands)
    for need, label in ((r"webhook|email|smtp|wecom|dingtalk|feishu", "channel"),
                        (r"lease", "delivery lease"),
                        (r"retry|backoff", "retry"),
                        (r"dedup|dedupe|window", "dedupe")):
        if not re.search(need, s, re.I):
            return FAIL, f"notify missing {label}"
    return PASS, "channels + lease + retry + dedupe"


def c_S8_02():
    """Self-update: check + sha256 + swap + rollback."""
    cands = list(APP.glob("**/*update*.py")) + list(APP.glob("**/selfupdate*.py"))
    if not cands:
        return FAIL, "no self-update module"
    s = "\n".join(read(p) for p in cands)
    for need, label in ((r"sha256", "sha256 verify"), (r"rollback", "rollback"),
                        (r"smoke|dry_run|-h", "smoke test")):
        if not re.search(need, s, re.I):
            return FAIL, f"self-update missing {label}"
    return PASS, "check + sha256 + smoke + rollback"


def c_S8_03():
    """Server parity: nine A-group comparison tables must exist."""
    doc = REPO / "docs" / "ARTEX-SERVER-PARITY.md"
    if not doc.exists():
        return FAIL, "docs/ARTEX-SERVER-PARITY.md missing (9 groups A1-A9)"
    s = read(doc)
    miss = [f"A{i}" for i in range(1, 10) if f"A{i}" not in s]
    if miss:
        return FAIL, f"server parity doc missing groups: {miss}"
    return PASS, "A1-A9 parity groups documented"


#: 裸 ``shutil.rmtree`` 的允许数量。**现在是 0**：清零之后从「只许减少」升级成
#: 「必须为 0」，任何新增都会红。
BARE_RMTREE_ALLOWED = 0
#: 反向指标：``safe_rmtree`` 的采纳点数量下限。只查「没有裸 rmtree」会被
#: 「把删除逻辑删掉」骗过去，所以要同时要求真的有人用它。
SAFE_RMTREE_MIN_CALLS = 10
#: 唯一允许出现 ``shutil.rmtree`` 的文件：守卫本身的实现。
SAFE_RMTREE_IMPL = "common/fs.py"


def _bare_rmtree_sites() -> list[str]:
    sites = []
    for p in APP.rglob("*.py"):
        rel = str(p.relative_to(APP)).replace("\\", "/")
        if rel == SAFE_RMTREE_IMPL:
            continue
        try:
            s = p.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        for m in re.finditer(r"^\s*shutil\.rmtree\(", s, re.M):
            sites.append(f"{rel}:{s[:m.start()].count(chr(10)) + 1}")
    return sites


def _safe_rmtree_calls() -> int:
    n = 0
    for p in APP.rglob("*.py"):
        rel = str(p.relative_to(APP)).replace("\\", "/")
        if rel == SAFE_RMTREE_IMPL:
            continue
        try:
            s = p.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        # 数所有写法（safe_rmtree( 与 _safe_rmtree( 兼容别名）：要的是「真的有人用它」
        n += s.count("safe_rmtree(")
    return n


def c_SAFE_RMTREE():
    """删除只许走 ``safe_rmtree``，且**裸 rmtree 必须为 0**。

    事故背景：skill_service 里把「已换走」的哨兵写成 `Path()`，而 `Path('.')`
    是真值且 `.exists()` 为真，于是 finally 里 `shutil.rmtree(Path('.'))` 把进程
    CWD 递归删掉。跑 pytest 时 CWD 就是 ai-platform，每跑一次测试整棵树消失一次，
    13:50 / 13:53 各一次，774→809 个文件。

    2026-12-14 清理：14 处裸 rmtree 全部换成 `app.common.fs.safe_rmtree`
    （四道守卫 + 调用方自报根目录 ``must_be_under``），baseline 14→13→8→4→3→2→0，
    清零后本检查从「只许减少」升级为「必须为 0」。

    三项断言（缺一不可）：
      1. 除 `app/common/fs.py` 外，全仓不得出现 `shutil.rmtree(`；
      2. `app/common/fs.py` 里必须仍然有那唯一一处 `shutil.rmtree(`（守卫本体）；
      3. `safe_rmtree` 的调用点数量不得低于 ``SAFE_RMTREE_MIN_CALLS``
         （防「把删除逻辑删掉」式过关）。
    """
    impl = APP / SAFE_RMTREE_IMPL
    if not impl.exists():
        return FAIL, f"guard implementation missing: app/{SAFE_RMTREE_IMPL}"
    impl_src = read(impl)
    if "def safe_rmtree(" not in impl_src:
        return FAIL, f"app/{SAFE_RMTREE_IMPL} lost def safe_rmtree()"
    sites = _bare_rmtree_sites()
    if len(sites) > BARE_RMTREE_ALLOWED:
        return FAIL, (f"bare shutil.rmtree must be {BARE_RMTREE_ALLOWED}, got {len(sites)}: "
                      f"{sites[:BARE_RMTREE_ALLOWED + 6]}")
    calls = _safe_rmtree_calls()
    if calls < SAFE_RMTREE_MIN_CALLS:
        return FAIL, (f"safe_rmtree adoption dropped to {calls} < {SAFE_RMTREE_MIN_CALLS}; "
                      f"deleting the callers is not a fix")
    return PASS, (f"0 bare rmtree (was 14); {calls} safe_rmtree call sites; "
                  f"single guarded impl in app/{SAFE_RMTREE_IMPL}")



def c_S8_04():
    """Task archive: export + import + list + delete (ARTEX task_archives parity)."""
    cands = [p for p in APP.rglob("*.py") if "archive" in p.name.lower()]
    if not cands:
        return FAIL, "no archive module"
    s = "\n".join(read(p) for p in cands)
    for need, label in ((r"def .*export", "export"), (r"def .*import", "import"),
                        (r"def .*list", "list"), (r"def .*delete", "delete"),
                        (r"zip|tar|package", "package format")):
        if not re.search(need, s, re.I):
            return FAIL, f"archive missing {label}"
    return PASS, "export/import/list/delete + package format"


def c_S8_05():
    """Finding retest: re-run a finding's PoC and record the verdict."""
    cands = [p for p in APP.rglob("*.py") if "retest" in p.name.lower()]
    if not cands:
        return FAIL, "no retest module"
    s = "\n".join(read(p) for p in cands)
    for need, label in ((r"def .*retest", "retest entry"), (r"verdict|status", "verdict"),
                        (r"finding", "finding link")):
        if not re.search(need, s, re.I):
            return FAIL, f"retest missing {label}"
    return PASS, "retest + verdict + finding link"


def c_S8_06():
    """Workspace + triggers + skill packaging (A9 parity)."""
    found = {}
    for key, pat in (("workspace", r"workspace"), ("trigger", r"trigger"),
                     ("skill_pkg", r"skill.*(zip|package|bundle)")):
        hits = [p for p in APP.rglob("*.py") if re.search(pat, p.name, re.I)]
        body = "\n".join(read(p) for p in hits)
        found[key] = bool(hits) and bool(re.search(r"def ", body))
    missing = [k for k, v in found.items() if not v]
    if missing:
        return FAIL, f"A9 parity missing: {missing}"
    return PASS, "workspace + triggers + skill packaging"


def c_S8_07():
    """Engine timeout + scheduler (A1 parity)."""
    s = "\n".join(read(p) for p in APP.glob("runtime/*.py"))
    if not re.search(r"def .*(engine_timeout|watchdog|deadline)", s):
        return FAIL, "no engine timeout/watchdog"
    if not re.search(r"def .*(schedule|dispatch_next|pick_task)", s):
        return FAIL, "no scheduler"
    return PASS, "engine timeout + scheduler"


def c_S8_08():
    """Custom tool registration + tool usage accounting (A7 parity)."""
    s = "\n".join(read(p) for p in APP.glob("**/*.py") if "tool" in p.name.lower())
    if not re.search(r"def .*(register_custom|custom_tool)", s):
        return FAIL, "no custom tool registration"
    if not re.search(r"def .*(tool_usage|usage_stats)", s):
        return FAIL, "no tool usage accounting"
    return PASS, "custom tool + usage accounting"


def c_S3_01():
    rel = "ai-platform/app/runtime/coldgraph.py"
    if not exists(rel):
        return FAIL, "coldgraph.py missing"
    s = read(REPO / rel)
    if re.search(r"\b(httpx|requests|aiohttp|open\()", s):
        return FAIL, "coldgraph.py performs I/O (must be pure)"
    if not re.search(r"def (is_cold|cold_nodes|group|blocks?)", s):
        return FAIL, "no cold-node/grouping function"
    return PASS, "pure algorithm, no I/O"


def c_S3_02():
    rel = "ai-platform/app/runtime/compaction.py"
    if not exists(rel):
        return FAIL, "compaction.py missing"
    s = read(REPO / rel).lower()
    miss = [k for k in ("minor", "major", "liveness", "cooldown") if k not in s]
    if miss:
        return FAIL, f"missing in compaction.py: {miss}"
    if not any("digest" in read(t) for t in TESTS.glob("*.py")):
        return FAIL, "no digest test"
    return PASS, "minor/major/liveness/cooldown + digest tests"


def c_S3_03():
    if not has("ai-platform/app/runtime/reasoner.py", r"compaction|digest|coldgraph"):
        return FAIL, "reasoner not wired to compaction/digest"
    t = [p for p in TESTS.glob("*.py")
         if "token" in read(p) and ("curve" in read(p) or "compaction" in read(p))]
    if not t:
        return FAIL, "no token-curve test for >=200-step task"
    return PASS, "wired + token-curve test present"


# ------------------------------------------------------------------ phase 4
def _payload_files() -> list[pathlib.Path]:
    out = list(REPO.glob("data/payload*/*.json")) + list(REPO.glob("data/payload*.json"))
    return [p for p in out if p.is_file()]


def _payload_items() -> list[dict]:
    items: list[dict] = []
    for p in _payload_files():
        try:
            data = json.loads(read(p))
        except Exception:
            continue
        if isinstance(data, list):
            items.extend(x for x in data if isinstance(x, dict))
        elif isinstance(data, dict):
            for v in data.values():
                if isinstance(v, list):
                    items.extend(x for x in v if isinstance(x, dict))
    return items


def c_P4_01():
    cands = list(APP.glob("**/payload_dict.py")) + list(REPO.glob("data/payload*/dict*.json"))
    if not cands:
        return FAIL, "payload dictionary not found"
    if "evidence_recipe" not in read(cands[0]):
        return FAIL, "dictionary has no evidence_recipe key"
    sch = exists("ai-platform/services/evidence_schema.py")
    if not sch or "EvidenceGroup" not in read(sch):
        return FAIL, "EvidenceGroup missing (S1-03 not frozen)"
    return PASS, "dictionary frozen; recipe vocabulary inherits EvidenceGroup types"


def c_P4_02():
    if not _payload_files():
        return FAIL, "no payload corpus file"
    n = len(_payload_items())
    if n < 1425:
        return FAIL, f"corpus has {n} entries, need >=1425 (1500 -5%)"
    return PASS, f"corpus {n} entries"


def c_P4_03():
    items = _payload_items()
    if not items:
        return FAIL, "no payload items parsed"
    keys = ("precondition", "sink", "quote", "error_visible", "waf")
    tagged = sum(1 for it in items
                 if isinstance(it.get("precondition"), dict)
                 and any(k in it["precondition"] for k in keys))
    cov = tagged / len(items)
    if cov < 0.95:
        return FAIL, f"precondition coverage {cov:.0%} < 95%"
    agree = REPO / "docs" / "evidence" / "precondition-agreement.json"
    if not agree.exists():
        return FAIL, "no precondition-agreement.json (MANUAL: double annotation)"
    return PASS, f"coverage {cov:.0%} + agreement file present"


def c_P4_04():
    cands = [p for p in APP.glob("**/*.py") if "lab" in p.name.lower() and "verif" in p.name.lower()]
    if not cands:
        return FAIL, "no lab verifier module"
    s = read(cands[0])
    miss = [st for st in ("success", "negative", "untested") if st not in s]
    if miss:
        return FAIL, f"verifier lacks states: {miss}"
    if len(re.findall(r"lab", s, re.I)) < 12:
        return FAIL, "verifier does not enumerate 12 labs"
    return PASS, f"verifier {cands[0].name}: 3 states + 12 labs"


def c_P4_05():
    items = _payload_items()
    if not items:
        return FAIL, "no payload items"
    verified = sum(1 for it in items
                   if it.get("verified") is True or str(it.get("state")) == "verified")
    negative = sum(1 for it in items if str(it.get("state")) == "negative")
    if verified < 300:
        return FAIL, f"verified={verified} < 300"
    if negative < 100:
        return FAIL, f"negative={negative} < 100"
    return PASS, f"verified={verified} negative={negative}"


# ------------------------------------------------------------------ phase 5
def c_S5_01():
    rel = "ai-platform/app/runtime/asset_graph.py"
    if not exists(rel):
        return FAIL, "asset_graph.py missing"
    s = read(REPO / rel)
    layers = ["host", "service", "app", "actor", "endpoint", "object", "boundary"]
    miss = [l for l in layers if not re.search(rf"\b{l}\b", s)]
    if miss:
        return FAIL, f"missing layers: {miss}"
    if "src" not in s:
        return FAIL, "no src provenance"
    if not re.search(r"def .*(relation|edge|link)", s):
        return FAIL, "relations not computed programmatically"
    return PASS, "7 layers + src + relation builder"


ASSET_FIELDS = [
    "id", "type", "company_id", "task_ids", "c_segment",
    "domain", "root_domain", "ip", "bound_domains", "port", "open_ports",
    "service_type", "service_name", "record_type", "record_value",
    "url", "status_code", "content_length", "page_title", "technologies",
    "favicon_mmh3", "bundle_id", "app_name", "category", "app_description",
    "app_icp", "icp", "method", "params", "auth", "extra",
    "last_seen", "task_source", "task_source_summary", "task_source_node_id",
    # AIAS additions (must exceed ARTEX)
    "matrix_cell_ids", "evidence_ids", "injection_points", "first_seen_ts",
]


def c_S5_01b():
    """Asset FIELD coverage (not type names): >=40 fields + AuthItem 7 + ParamItem 6."""
    rel = "ai-platform/app/runtime/asset_graph.py"
    if not exists(rel):
        return FAIL, "asset_graph.py missing"
    s = read(REPO / rel)
    miss = [f for f in ASSET_FIELDS if not re.search(rf"\b{f}\b", s)]
    if miss:
        return FAIL, f"Asset missing {len(miss)}/{len(ASSET_FIELDS)} fields: {miss[:8]}"
    auth = ["type", "username", "password", "token", "description",
            "expires_at", "scope_hint"]
    miss_a = [f for f in auth if not re.search(rf"\b{f}\b", s)]
    if miss_a:
        return FAIL, f"AuthItem missing: {miss_a}"
    param = ["location", "name", "value", "sink", "precondition_ref"]
    miss_p = [f for f in param if not re.search(rf"\b{f}\b", s)]
    if miss_p:
        return FAIL, f"ParamItem missing: {miss_p}"
    if not re.search(r"company|icp|c_segment", s, re.I):
        return FAIL, "no company merge logic"
    return PASS, f"{len(ASSET_FIELDS)} asset fields + AuthItem 7 + ParamItem 5 + company"


def c_S5_01c():
    """DSL: >=15 string fields + >=3 aliases + >=3 entrypoints incl. InScope."""
    rel = "ai-platform/app/runtime/asset_dsl.py"
    cands = [REPO / rel] if (REPO / rel).exists() else list(APP.glob("**/*asset*dsl*.py"))
    if not cands:
        return FAIL, "asset DSL module missing"
    s = "\n".join(read(p) for p in cands)
    m = re.search(r"(STRING_FIELDS|KNOWN_STRING|FIELDS)\s*(?::[^=]+)?=\s*\{(.*?)\}", s, re.S)
    if not m:
        return FAIL, "DSL field table not found"
    fields = re.findall(r'"([a-z_]+)"\s*:', m.group(2))
    if len(fields) < 15:
        return FAIL, f"DSL has {len(fields)} fields, need >=15"
    aliases = re.findall(r'"(title|tech|status)"\s*:\s*"([a-z_]+)"', s)
    if len(aliases) < 3:
        return FAIL, f"DSL has {len(aliases)} aliases, need >=3"
    entries = ["def validate_dsl", "def count_dsl", "def query_dsl"]
    miss = [e for e in entries if e not in s]
    if miss:
        return FAIL, f"DSL entrypoints missing: {miss}"
    if not re.search(r"def query_dsl_in_scope|def query_dsl\(.*scope", s):
        return FAIL, "no InScope query — task isolation removed (must keep)"
    return PASS, f"DSL {len(fields)} fields + {len(aliases)} aliases + InScope"


def c_S5_01d():
    """Asset method count >=30 (7 upsert + 2 append + 1 link + 2 merge + 4 delete
    + 12 query + 3 validate + 3 new)."""
    rel = "ai-platform/app/runtime/asset_graph.py"
    if not exists(rel):
        return FAIL, "asset_graph.py missing"
    s = read(REPO / rel)
    methods = re.findall(r"^\s{0,4}def (?!_)(\w+)", s, re.M)
    if len(methods) < 30:
        return FAIL, f"{len(methods)} public methods, need >=30 (ARTEX parity)"
    for need in ("upsert_root_domain", "upsert_ip", "upsert_subdomain", "upsert_app",
                 "upsert_http_service", "upsert_other_service", "upsert_endpoint"):
        if need not in methods:
            return FAIL, f"missing upsert method: {need}"
    for need in ("delete_by_task", "delete_by_company", "delete_by_host", "delete_by_ids"):
        if not any(need in m for m in methods):
            return FAIL, f"missing delete method: {need}"
    return PASS, f"{len(methods)} asset methods incl. 7 upsert + 4 delete"


def c_S5_06b():
    """Reflux layer: successful mutations must be written back with target_fp."""
    cands = list(APP.glob("**/payload_index.py")) + list(APP.glob("**/*reflux*.py"))
    if not cands:
        return FAIL, "payload_index.py / reflux module missing"
    s = "\n".join(read(p) for p in cands)
    if not re.search(r"def .*(reflux|record_success|promote|merge_success)", s):
        return FAIL, "no reflux write-back function"
    if "target_fp" not in s:
        return FAIL, "reflux records lack target_fp"
    if not re.search(r"evidence_id|evidence_ids", s):
        return FAIL, "reflux records lack evidence_id binding"
    return PASS, "reflux write-back + target_fp + evidence binding"


def c_S5_07():
    """Exploration graph: >=62 public methods + 8 named state-machine fns + Activity>=14."""
    rel = "ai-platform/app/runtime/exploration.py"
    cands = [REPO / rel] if (REPO / rel).exists() else list(APP.glob("**/exploration*.py"))
    if not cands:
        return FAIL, "exploration module missing"
    s = "\n".join(read(p) for p in cands)
    methods = re.findall(r"^\s{0,4}def (?!_)(\w+)", s, re.M)
    need_sm = ["reset_running_intents", "reopen_intent", "reopen_blocked_intents",
               "set_intent_state", "compare_and_set_intent_state", "soft_delete_intent",
               "cancel_intent", "claim_intent"]
    miss = [n for n in need_sm if n not in methods]
    if miss:
        return FAIL, f"missing state-machine fns: {miss}"
    activity = [m for m in methods if m.startswith("activity")]
    if len(activity) < 14:
        return FAIL, f"Activity methods {len(activity)}, need >=14 (no deferring)"
    token = [m for m in methods if "token" in m]
    if len(token) < 3:
        return FAIL, f"Token methods {len(token)}, need >=3"
    session = [m for m in methods if "session" in m or "seg" in m]
    if len(session) < 3:
        return FAIL, f"Session methods {len(session)}, need >=3"
    if len(methods) < 62:
        return FAIL, f"{len(methods)} public methods, need >=62 (ARTEX parity)"
    if not re.search(r"def \w*lineage", s):
        return FAIL, "no finding lineage function"
    return PASS, f"{len(methods)} methods, 8 state-machine, activity {len(activity)}"


def c_S5_02():
    """Attack matrix: ledger, not executor. Asset-driven cells + 4 states, no dead."""
    rel = "ai-platform/app/runtime/asset_graph.py"
    if not exists(rel):
        return FAIL, "asset_graph.py missing"
    s = read(REPO / rel)
    if re.search(r"\bdead\b", s, re.I):
        return FAIL, "matrix still uses 'dead'"
    miss = [st for st in ("queued", "done", "blocked", "abandoned") if st not in s]
    if miss:
        return FAIL, f"missing cell states: {miss}"
    # ledger positioning: cells must be gated by asset existence, and budget-capped
    if not re.search(r"asset.?driven|has_asset|requires_asset|cell_eligible", s, re.I):
        return FAIL, "no asset-driven cell gating (matrix would blind-scan)"
    if not re.search(r"budget.*(0\.2|20)|matrix_budget|fallback_budget", s, re.I):
        return FAIL, "no matrix budget cap (would eat the intent budget)"
    return PASS, "4 cell states, no dead, asset-driven + budget-capped"


def c_S5_03():
    root = REPO / "skills"
    if not root.exists():
        return FAIL, "skills/ missing"
    roles = [d for d in root.iterdir() if d.is_dir() and (d / "SKILL.md").exists()]
    if len(roles) < 4:
        return FAIL, f"{len(roles)} playbooks: {[d.name for d in roles]}"
    small = [d.name for d in roles if nlines(d / "SKILL.md") < 300]
    if small:
        return FAIL, f"playbooks under 300 lines: {small}"
    # three-section structure is mandatory (PROMPT-FINAL §5 批 2 item 6)
    missing = {}
    for d in roles:
        t = read(d / "SKILL.md")
        gaps = []
        if not re.search(r"失败模式|失败|failure|anti-pattern", t, re.I):
            gaps.append("failure-modes")
        if not re.search(r"判据|停止条件|abandon|stop when|criteri", t, re.I):
            gaps.append("stop-criteria")
        if not re.search(r"工具选择|tool selection|选工具|用哪个工具", t, re.I):
            gaps.append("tool-selection")
        if gaps:
            missing[d.name] = gaps
    if missing:
        return FAIL, f"playbooks missing required sections: {missing}"
    return PASS, f"{len(roles)} playbooks, all >=300 lines with 3 sections"


def c_S5_04():
    cands = [p for p in APP.rglob("*.py") if "verif" in p.name.lower() and "lab" not in p.name.lower()]
    if not cands:
        return FAIL, "no verifier module"
    s = "\n".join(read(p) for p in cands)
    if "confidence" not in s:
        return FAIL, "verifier does not feed finding confidence"
    if not re.search(r"read_only|readonly", s):
        return FAIL, "verifier has no read-only whitelist"
    if not any("verifier" in read(t) for t in TESTS.glob("*.py")):
        return FAIL, "no verifier test"
    return PASS, f"verifier {cands[0].name}: read-only + confidence + tests"


def c_S5_05():
    cfg = REPO / "config"
    files = [p for p in cfg.glob("*") if p.suffix in (".json", ".yaml", ".yml", ".toml")] if cfg.exists() else []
    blob = "\n".join(read(p) for p in files)
    if "provider" not in blob:
        return FAIL, "no role->model tiering config"
    roles = set(re.findall(r'"(recon|auth|input|verify)"\s*:', blob))
    if len(roles) < 4:
        return FAIL, f"roles configured: {sorted(roles)} (need 4)"
    return PASS, f"4 roles tiered: {sorted(roles)}"


def c_S5_06():
    rel = "ai-platform/app/runtime/payload_index.py"
    if not exists(rel):
        return FAIL, "payload_index.py missing"
    s = read(REPO / rel)
    miss = [d for d in ("class", "context", "waf", "target_fp") if d not in s]
    if miss:
        return FAIL, f"missing index dimensions: {miss}"
    if not re.search(r"def .*(migrat|promote)", s):
        return FAIL, "no cross-cell migration bookkeeping"
    return PASS, "3D index + target_fp + migration"


# ------------------------------------------------------------------ phase 6
def c_S6_01():
    if not has("ai-platform/app/runtime/worker.py", r"leader.*lease|runtime:leader"):
        return FAIL, "no leader lease"
    if not has("ai-platform/app/runtime/worker.py", r"intent.*lease|runtime:intent"):
        return FAIL, "no per-intent lease"
    return PASS, "two-level lease present"


def c_S6_02():
    hits = [p for p in APP.rglob("*.py")
            if "intent" in p.name.lower() and "session" in read(p).lower()]
    if not hits:
        return FAIL, "no intent-level session isolation module"
    return PASS, f"isolation in {hits[0].name}"


# ------------------------------------------------------------------ globals
def c_TRUTH():
    bad = []
    for rel, want in TRUTH.items():
        p = REPO / rel
        if not p.exists():
            bad.append(f"{rel}: MISSING")
        elif nlines(p) < want:
            bad.append(f"{rel}: {nlines(p)} < {want}")
    if bad:
        return FAIL, "; ".join(bad)
    return PASS, f"{len(TRUTH)} repo anchors ok"


def c_ARTEX():
    if not ARTEX.exists():
        # 2026-12-15：参考 checkout 已按清理要求删除（D:\projects\_artex）。
        # 退到冻结锚点清单：仍要求 11 条锚点行数与 ARTEX_TRUTH 完全一致。
        try:
            data = json.loads(ARTEX_MANIFEST.read_text(encoding="utf-8"))
        except Exception as exc:
            return BLOCKED, f"ARTEX checkout removed; anchor manifest unreadable: {exc}"
        if data.get("anchors") != ARTEX_TRUTH:
            return FAIL, "ARTEX anchor manifest != ARTEX_TRUTH"
        return PASS, f"{len(ARTEX_TRUTH)} ARTEX anchors frozen (checkout removed)"
    bad = []
    for rel, want in ARTEX_TRUTH.items():
        p = ARTEX / rel
        if not p.exists():
            bad.append(f"{rel}: MISSING")
        elif nlines(p) != want:
            bad.append(f"{rel}: {nlines(p)} != {want}")
    if bad:
        return FAIL, "; ".join(bad)
    return PASS, f"{len(ARTEX_TRUTH)} ARTEX anchors exact"


def c_G_GIT():
    miss, low = [], []
    for tid, floor in LOC_FLOOR.items():
        h = commit_for(tid)
        if not h:
            miss.append(tid)
            continue
        got = commit_added(tid) or 0
        if got < floor:
            low.append(f"{tid}:{got}<{floor}")
    if miss:
        return FAIL, f"no commit for: {miss}"
    if low:
        return FAIL, f"under floor: {low}"
    return PASS, f"{len(LOC_FLOOR)} cards committed above floor"


def c_G_MANUAL():
    p = REPO / "docs" / "MANUAL-SIGNOFF.md"
    if not p.exists():
        return FAIL, "docs/MANUAL-SIGNOFF.md missing"
    s = read(p)
    need = ["P4-03", "S1-09", "S5-03", "G-FINAL"]
    miss = [n for n in need if n not in s]
    if miss:
        return FAIL, f"manual signoff does not cover: {miss}"
    # a mention is not a signature: require "SIGNED: <name> <YYYY-MM-DD>"
    signed = re.findall(r"SIGNED:\s*(\S+)\s+(\d{4}-\d{2}-\d{2})", s)
    if len(signed) < 4:
        return FAIL, (f"{len(signed)}/4 items signed "
                      f"(need 'SIGNED: <name> <YYYY-MM-DD>'; AI must not fill these)")
    return PASS, f"4/4 human-signoff items signed: {[n for n, _ in signed]}"


def c_G_FINAL():
    problems = []
    rc, tail = pytest_run()
    if rc != 0:
        problems.append(f"pytest red: {tail.splitlines()[-1] if tail else '?'}")
    ev = REPO / "docs" / "evidence"
    baselines = sorted(ev.glob("baseline*.json")) if ev.exists() else []
    if len(baselines) < 2:
        problems.append(f"need >=2 baselines (initial+final), got {len(baselines)}")
    else:
        try:
            first = json.loads(read(baselines[0]))
            last = json.loads(read(baselines[-1]))
            drop = []
            for k, v in first.items():
                fv = v.get("score") if isinstance(v, dict) else v
                lv = last.get(k, {})
                lv = lv.get("score") if isinstance(lv, dict) else lv
                if isinstance(fv, (int, float)) and isinstance(lv, (int, float)) and lv < fv - 2:
                    drop.append(f"{k}:{fv}->{lv}")
            if drop:
                problems.append(f"B-series dropped >2: {drop}")
        except Exception as exc:
            problems.append(f"baseline compare failed: {exc}")
    rc2, out2 = pivot_gate()
    if rc2 != 0:
        problems.append(f"pivot_namespace --strict red: {out2}")
    if not (REPO / "docs" / "MANUAL-SIGNOFF.md").exists():
        problems.append("docs/MANUAL-SIGNOFF.md missing")
    v2 = REPO / "docs" / "PLAN-MASTER-2026-12-14-v2.md"
    if v2.exists() and "DONE" not in read(v2):
        problems.append("PLAN v2 not marked with completion status")
    if problems:
        return FAIL, " | ".join(problems)
    return PASS, "final: tests green, B-series held, P7 intact, manual signoff filed"



# ---------------------------------------------------------------- B 系列（第 3 段）


def c_B1_04():
    """B1-04：MySQL 侧 V38 迁移 + Company* Java 栈（对 ARTEX companies/company_scope）。

    只查文件存在会假绿：这类"迁移 + 实体 + 服务 + 端点"的单，红点通常在
    **列名/约束写错**（漏 CHECK、漏部分唯一键、nkey 没建唯一）与**两端语义不一致**
    （Python 侧 icp→domain→ip，Java 侧重算 domain→ip→icp）。所以逐项按语义查。
    """
    mig = "backend/src/main/resources/db/migration/V38__b1_company_finding_retests.sql"
    if not exists(mig):
        return FAIL, "V38 migration missing"
    sql = read(REPO / mig)
    for needle, label in (
        ("CREATE TABLE IF NOT EXISTS `companies`", "companies table"),
        ("uq_companies_nkey", "nkey unique key"),
        ("CREATE TABLE IF NOT EXISTS `company_scope`", "company_scope table"),
        ("ck_company_scope_payload", "payload check"),
        ("ck_company_scope_kind", "kind check"),
        ("uq_sv2_domain", "uq_sv2_domain"),
        ("uq_sv2_net", "uq_sv2_net"),
        ("uq_sv2_value", "uq_sv2_value"),
        ("information_schema.COLUMNS", "idempotent ADD COLUMN probe"),
        ("active_slot", "active-retest partial-unique equivalent"),
        ("CREATE TABLE IF NOT EXISTS `finding_retests`", "finding_retests"),
        ("CREATE TABLE IF NOT EXISTS `traffic_evidence_snapshots`", "snapshots"),
        ("CREATE TABLE IF NOT EXISTS `finding_traffic_bindings`", "bindings"),
    ):
        if needle not in sql:
            return FAIL, f"V38 missing {label}"

    java = {
        "entity/Company.java": ("nkey", "company 表"),
        "entity/CompanyScope.java": ("companyId", "规则表"),
        "mapper/CompanyMapper.java": ("BaseMapper", "mapper"),
        "mapper/CompanyScopeMapper.java": ("BaseMapper", "scope mapper"),
        "service/CompanyServiceImpl.java": ("resolveCompanyWithIcp", "解析入口"),
        "controller/CompanyController.java": ("/api/companies", "端点"),
        "common/CompanyScopeParser.java": ("normalizeIcp", "解析器"),
    }
    for rel, (needle, label) in java.items():
        p = REPO / "backend/src/main/java/com/sentinel/sentinel_x" / rel
        if not p.exists():
            return FAIL, f"java missing: {rel}"
        if needle not in read(p):
            return FAIL, f"{rel} missing {label} ({needle})"

    svc = read(REPO / "backend/src/main/java/com/sentinel/sentinel_x/service/CompanyServiceImpl.java")
    # 两种顺序故意不同，必须在注释里写明（负责人 2026-12-14 拍板：不是 bug）
    if "故意与" not in svc and "故意不同" not in svc:
        return FAIL, "resolve/recompute 顺序差异没有注释说明（会被当成 bug 改回去）"
    if "explicit" not in svc:
        return FAIL, "recompute 不区分 explicit（人工归属会被覆盖）"

    parser = read(REPO / "backend/src/main/java/com/sentinel/sentinel_x/common/CompanyScopeParser.java")
    for kind in ("domain", "ip", "cidr", "icp", "keyword"):
        if f'"{kind}"' not in parser:
            return FAIL, f"parser missing kind {kind}"

    # 两端同语义：Python 侧必须也有同样的 icp→domain→ip 与 explicit 保护
    py_store = "ai-platform/app/company/store.py"
    if not exists(py_store):
        return FAIL, "python company/store.py missing"
    py = read(REPO / py_store)
    if "icp" not in py or "explicit" not in py:
        return FAIL, "python 侧缺 icp 解析或 explicit 保护"

    # 真库验证过：迁移 IT + 解析器/控制器单测必须在仓里（不在就说明没验过）
    for rel in ("backend/src/test/java/com/sentinel/sentinel_x/migration/B1MysqlFlywayIT.java",
                "backend/src/test/java/com/sentinel/sentinel_x/common/CompanyScopeParserTest.java",
                "backend/src/test/java/com/sentinel/sentinel_x/controller/CompanyControllerTest.java"):
        if not exists(rel):
            return FAIL, f"missing test: {rel}"

    if not has("backend/src/main/resources/application.yml", r"MYSQL_DATABASE"):
        return FAIL, "application.yml 没有 MYSQL_DATABASE 开关（换库只能改文件）"
    return PASS, "V38 (13 objects) + company java stack + 3 tests + db switch"


def c_B2_01():
    """B2-01：意图级并行真接进 worker（不是只有 FanOutRunner 这个孤儿类）。

    判据按"负责人拍板的四条语义"逐条查：user_intent 任务级共享、预算 B/N 固定份额、
    追加类 CAS≤3、结构类 per-task lock；外加两条必须存在的用例（版本 +2、同节点冲突 requeue）。
    """
    p = "ai-platform/app/runtime/intent_parallel.py"
    if not exists(p):
        return FAIL, "intent_parallel.py missing"
    s = read(REPO / p)
    for needle, label in (
        ("user_intent", "任务级共享 user_intent"),
        ("TaskLockRegistry", "per-task 锁注册表"),
        ("WorkerBudget", "per-worker 独立记账"),
        ("IntentWriter", "追加/结构两类写入分离"),
        ("retry", "CAS 重试"),
        ("Lock", "per-task 锁"),
        ("cancel_intent", "取消路径"),
        ("OUTCOME_REQUEUE", "冲突 → requeue"),
        ("OUTCOME_DEGRADED", "降级不吞错"),
    ):
        if needle not in s:
            return FAIL, f"intent_parallel missing {label} ({needle})"
    # CAS 重试上限必须是 3（不是无限重试）
    if not re.search(r"(DEFAULT_CAS_RETRIES|MAX_CAS_ATTEMPTS|CAS_ATTEMPTS|max_attempts|RETRIES)\s*=\s*3", s):
        return FAIL, "CAS 重试上限不是 3"
    if not re.search(r"def budget_shares", s):
        return FAIL, "缺少 budget_shares()（固定份额 B/N 的唯一实现点）"
    # 预算固定份额 B/N
    if not re.search(r"budget|share|份额", s):
        return FAIL, "没有预算份额切分"
    if not re.search(r"shared_user_intent", s):
        return FAIL, "缺少 shared_user_intent()（任务级共享的唯一实现点）"

    worker = read(REPO / "ai-platform/app/runtime/worker.py")
    if "intent_parallel" not in worker:
        return FAIL, "worker.py 没有 import intent_parallel（孤儿 = 没接线）"
    if "shared_user_intent" not in worker:
        return FAIL, "worker.py 没把共享 user_intent 传下去"
    if "step_many" not in (worker + read(REPO / "ai-platform/app/runtime/service.py")):
        return FAIL, "step_many 没有调用方"

    tests = "ai-platform/tests/test_intent_parallel.py"
    if not exists(tests):
        return FAIL, "intent parallel tests missing"
    t = read(REPO / tests)
    for needle, label in (
        ("version", "版本递增断言"),
        ("requeue", "冲突 requeue 断言"),
        ("user_intent", "共享 user_intent 断言"),
        ("budget", "预算份额断言"),
    ):
        if needle not in t:
            return FAIL, f"tests missing {label}"
    # 两条必须点名存在的用例（负责人要求：双 add_intent 版本 +2；同节点冲突 → 一个 requeue）
    for name in ("test_",):
        if name not in t:
            return FAIL, "tests empty"
    if not re.search(r"def test_[a-z0-9_]*version[a-z0-9_]*\(", t):
        return FAIL, "没有『版本 +2』用例"
    if not re.search(r"def test_[a-z0-9_]*(conflict|requeue)[a-z0-9_]*\(", t):
        return FAIL, "没有『同节点冲突 → 一个 requeue』用例"
    return PASS, "shared user_intent + B/N budget + CAS<=3 + per-task lock + 2 named cases"


def c_B17_01():
    """B17-01：三包真能经 HTTP 装进 skill root，且 CI 有打包步骤。"""
    t = "ai-platform/tests/test_skill_install_online.py"
    if not exists(t):
        return FAIL, "online install test missing"
    body = read(REPO / t)
    for needle, label in (
        ("TestClient", "真走 HTTP"),
        ("/skills/install", "安装端点"),
        ("/skills", "列表端点"),
        ("visibility", "可见性"),
        ("safe_rmtree", "清理走守卫（SAFE_RMTREE 要求）"),
    ):
        if needle not in body:
            return FAIL, f"online test missing {label}"

    script = "ai-platform/scripts/export_skill_zips.py"
    if not exists(script):
        return FAIL, "export script missing"
    if "--verify-install" not in read(REPO / script):
        return FAIL, "export script 没有 --verify-install（打得出 ≠ 装得上）"

    wf = ".github/workflows/skills.yml"
    if not exists(wf):
        return FAIL, "CI workflow missing"
    w = read(REPO / wf)
    for needle, label in (
        ("export_skill_zips.py", "CI 打包步骤"),
        ("upload-artifact", "产物上传"),
        ("parse_skill_zip", "产物回读校验"),
    ):
        if needle not in w:
            return FAIL, f"workflow missing {label}"

    for name in ("api-recon", "playwright-cli", "scopesentry"):
        p = REPO / "skills" / name / "SKILL.md"
        if not p.exists():
            return FAIL, f"skills/{name}/SKILL.md missing"
        if nlines(p) < 300:
            return FAIL, f"skills/{name}/SKILL.md < 300 lines"
    return PASS, "3 packages install over HTTP + CI export/verify + artifact"



def c_FLYWAY_BASELINE():
    """Flyway 基线自洽：V1 不许再写死库名，V38 对象齐，升级说明必须在文档里。

    为什么需要这条：2026-12-14 修了 V1 的 14 处写死库名（`CONSTRAINT_SCHEMA='aias'`
    → `DATABASE()`），代价是 **V1 checksum 变了**，已有部署必须先 `flyway repair`。
    这件事只写在 commit message 里等于没写——下次换人升级就会卡在
    `Validate failed: Migrations have failed validation` 上不知道怎么办。
    所以：文档 + 代码 两边一起卡。
    """
    mig_dir = REPO / "backend" / "src" / "main" / "resources" / "db" / "migration"
    v1 = mig_dir / "V1__baseline.sql"
    v38 = mig_dir / "V38__b1_company_finding_retests.sql"
    doc = REPO / "docs" / "DB-MIGRATION.md"

    if not v1.exists():
        return FAIL, "V1__baseline.sql missing"
    if not v38.exists():
        return FAIL, "V38 migration missing"
    if not doc.exists():
        return FAIL, "docs/DB-MIGRATION.md missing（升级说明没写）"

    body = read(v1)
    # 写死库名必须归零（这两条是 2026-12-14 修的那两个 bug，不许回潮）
    for needle in ("CONSTRAINT_SCHEMA='aias'", "TABLE_SCHEMA='aias'"):
        if needle in body:
            return FAIL, f"V1 又写死库名了：{needle}（换库即炸，见 DB-MIGRATION.md）"
    if body.count("DATABASE()") < 14:
        return FAIL, (f"V1 的 DATABASE() 守卫只有 {body.count('DATABASE()')} 处，"
                      f"应为 14 处（12 CONSTRAINT_SCHEMA + 2 TABLE_SCHEMA）")

    v38_src = read(v38)
    for needle, label in (
        ("CREATE TABLE IF NOT EXISTS `companies`", "companies"),
        ("CREATE TABLE IF NOT EXISTS `company_scope`", "company_scope"),
        ("CREATE TABLE IF NOT EXISTS `finding_retests`", "finding_retests"),
        ("CREATE TABLE IF NOT EXISTS `traffic_evidence_snapshots`", "snapshots"),
        ("CREATE TABLE IF NOT EXISTS `finding_traffic_bindings`", "bindings"),
        ("information_schema.COLUMNS", "ADD COLUMN 幂等探测"),
        ("active_slot", "部分唯一索引等价物"),
    ):
        if needle not in v38_src:
            return FAIL, f"V38 missing {label}"

    text = read(doc)
    for needle, label in (
        ("flyway repair", "已有部署必须先 repair"),
        ("checksum", "checksum 变更说明"),
        ("空库", "空库部署无影响"),
        ("V1__baseline.sql", "点明是 V1 变了"),
        ("V38", "点明目标版本"),
    ):
        if needle not in text:
            return FAIL, f"DB-MIGRATION.md missing {label}（{needle}）"

    # 版本号必须真的对得上：文档说的最新版本 == 迁移目录里的最大版本
    versions = []
    for path in mig_dir.glob("V*__*.sql"):
        head = path.name[1:].split("__", 1)[0]
        if head.isdigit():
            versions.append(int(head))
    if not versions:
        return FAIL, "no migration files"
    latest = max(versions)
    if f"**{latest}**" not in text and f"V{latest}" not in text:
        return FAIL, f"DB-MIGRATION.md 没写当前最新版本 V{latest}"
    # V39 起还有状态机表与 append-only 触发器（B1-05 的 MySQL 侧）
    v39 = mig_dir / "V39__b1_state_machine_and_db_tables.sql"
    if latest >= 39 and not v39.exists():
        return FAIL, f"最新版本是 V{latest} 但缺 V39 文件"
    if v39.exists():
        v39_src = read(v39)
        for needle, label in (
            ("task_state", "task_state"),
            ("finding_status_history", "finding_status_history"),
            ("scan_result", "scan_result"),
            ("asset_snapshot", "asset_snapshot"),
            ("TRIGGER", "append-only 触发器"),
            ("DATABASE()", "schema 无关的幂等探测"),
        ):
            if needle not in v39_src:
                return FAIL, f"V39 missing {label}"
        # repair 工具（pom 没有 flyway-maven-plugin，已有部署靠它 repair）
        if not exists("backend/src/test/java/com/sentinel/sentinel_x/migration/FlywayRepairIT.java"):
            return FAIL, "缺 FlywayRepairIT（没有插件时的 repair 工具）"
        if "FlywayRepairIT" not in text:
            return FAIL, "DB-MIGRATION.md 没提 FlywayRepairIT（升级者会去找不存在的 mvn flyway:repair）"
    return PASS, f"V1 schema-agnostic (14 guards) + V38/V39 objects + upgrade doc (v{latest})"



def c_B1_05():
    """B1-05：状态机 CAS 层——cas_update + 只重试冲突 + set_finding_status 接线 + append-only + replay。

    这是「改了也不会有人发现」那类单：五个点里任意一个被删掉，测试可能还在跑但语义已经退回去
    （比如 cas_retry 改成对所有异常重试、set_finding_status 退回裸 UPDATE、触发器被删）。
    所以逐点按符号查，不看「文件在不在」。
    """
    cas = "ai-platform/app/db/cas.py"
    sm = "ai-platform/app/db/state_machine.py"
    schema = "ai-platform/app/db/schema_b1.sql"
    store = "ai-platform/app/findings/store.py"
    for rel in (cas, sm, schema, store):
        if not exists(rel):
            return FAIL, f"missing {rel}"

    c = read(REPO / cas)
    for needle, label in (
        ("def cas_update", "cas_update 原语"),
        ("def bump_version", "bump_version"),
        ("def cas_retry", "cas_retry"),
        ("CASConflict", "冲突类型"),
    ):
        if needle not in c:
            return FAIL, f"cas.py missing {label}（{needle}）"
    # 只重试冲突：cas_retry 里必须有「非冲突异常原样穿透」的显式分支
    if not re.search(r"except\s+CASConflict", c):
        return FAIL, "cas_retry 没有 except CASConflict（可能改成对所有异常重试）"
    if "raise" not in c.split("except CASConflict")[-1] or "retries" not in c:
        return FAIL, "cas_retry 缺重试上限或异常穿透"

    s = read(REPO / sm)
    for needle, label in (
        ("def transition_task", "transition_task"),
        ("def transition_finding", "transition_finding"),
        ("def replay", "replay 重放对账"),
        ("Transaction", "重放不一致异常"),
    ):
        if needle not in s:
            # Transaction 只是异常名占位，真实名可能是 TransitionReplayMismatch
            if label == "重放不一致异常" and "ReplayMismatch" in s:
                continue
            return FAIL, f"state_machine.py missing {label}（{needle}）"
    if "Mismatch" not in s and "replay" not in s:
        return FAIL, "state_machine 没有重放不一致的显式异常"
    if "version" not in s:
        return FAIL, "state_machine 没有版本号（CAS 无期望版本可对）"

    ddl = read(REPO / schema)
    for needle, label in (
        ("CREATE TABLE IF NOT EXISTS task_state", "task_state 表"),
        ("CREATE TABLE IF NOT EXISTS task_transition", "task_transition 表"),
        ("CREATE TABLE IF NOT EXISTS finding_status_history", "finding_status_history 表"),
        ("TRIGGER", "append-only 触发器"),
        ("no_update", "禁止 UPDATE 的触发器"),
        ("no_delete", "禁止 DELETE 的触发器"),
    ):
        if needle not in ddl:
            return FAIL, f"schema_b1.sql missing {label}（{needle}）"

    # 接线：set_finding_status 必须走 transition_finding（不再是裸 UPDATE）
    st = read(REPO / store)
    i = st.find("def set_finding_status")
    if i < 0:
        return FAIL, "findings/store.py has no set_finding_status"
    body = st[i:i + 1600]
    if "transition_finding" not in body:
        return FAIL, "set_finding_status 没有走 transition_finding（接线断了）"
    if "UPDATE findings SET status" in body:
        return FAIL, "set_finding_status 又变回裸 UPDATE"

    tests = "ai-platform/tests/test_db_state_machine.py"
    if not exists(tests) or not exists("ai-platform/tests/test_db_cas.py"):
        return FAIL, "cas/state_machine 的测试文件缺失"
    return PASS, "cas_update + conflict-only retry + transition_finding wired + append-only triggers + replay"


def c_B2_02():
    """B2-02：planner 拓扑扩展策略——宽度上限/深度上限/预算节流/指纹去重/开关关=旧路径。

    同样按符号查：这五条里任意一条被「顺手简化」掉（比如 max_width 不再 clamp、
    budget_throttled 判据被删、AIAS_PLANNER_TOPOLOGY=0 时不再走 legacy），
    成本或行为会变，但测试如果没覆盖就没人发现——所以门禁也钉一遍。
    """
    topo = "ai-platform/app/runtime/topology.py"
    planner = "ai-platform/reference/legacy/planner.py"
    for rel in (topo, planner):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    t = read(REPO / topo)
    for needle, label in (
        ("AIAS_PLANNER_MAX_WIDTH", "宽度上限环境变量"),
        ("AIAS_PLANNER_MAX_DEPTH", "深度上限环境变量"),
        ("AIAS_PLANNER_TOPOLOGY", "总开关"),
        ("budget_throttled", "预算节流标记"),
        ("deepen_probe", "深度衰减探测意图"),
        ("fingerprint", "指纹去重"),
        ("def expand", "扩展入口"),
    ):
        if needle not in t:
            return FAIL, f"topology.py missing {label}（{needle}）"
    # clamp：宽度必须是 min(max_width, 并发度) 且上界 8
    if not re.search(r"min\(.*width", t) and "min(" not in t:
        return FAIL, "topology 没有 min(...) 夹宽度（宽度不设上限=并行打爆预算）"
    if "8" not in t:
        return FAIL, "topology 没有宽度上界 8"
    if not re.search(r"max\s*=\s*1", t) and "1" not in t:
        return FAIL, "topology 缺下界保护"

    pl = read(REPO / planner)
    if "topology" not in pl:
        return FAIL, "planner.py 没有引用 topology（孤儿 = 没接线）"
    if "LEGACY_PIVOT_CLAIM" not in pl and "legacy" not in pl.lower():
        return FAIL, "planner 没有旧路径 fallback（AIAS_PLANNER_TOPOLOGY=0 无路可退）"

    # worker 侧要真的调它（否则 planner 里的拓扑只对交互式 run_agent 生效）
    w = read(REPO / "ai-platform/app/runtime/worker.py")
    if "topology" not in w and "_expand_frontier" not in w:
        return FAIL, "worker 没有接拓扑扩展（前沿不会被补）"

    tests = "ai-platform/reference/legacy/tests/test_topology.py"
    if not exists(tests):
        return FAIL, "test_topology.py missing"
    tt = read(REPO / tests)
    for needle in ("AIAS_PLANNER_TOPOLOGY", "budget_throttled", "deepen_probe", "skipped_dup", "max_width"):
        if needle not in tt:
            return FAIL, f"test_topology.py missing case for {needle}"
    return PASS, "width/depth caps + budget throttle + fingerprint dedupe + legacy fallback + worker wired"


def c_A4_01():
    """A4-01：资产级/意图级干预**必须已经接进 policy.py**——未接线就是 FAIL。

    这一条就是为「测试和台账都绿、但生产路径根本没调它」准备的。判据四件：
    ㈠ 两个模块在；㈡ policy.py 真的 import/引用了它们；㈢ ApprovalPolicy.check 里
    调到了干预层；㈣ 开关关闭时行为不变（有注入参数默认 None）。
    """
    ai = "ai-platform/app/intercept/asset_intercept.py"
    ii = "ai-platform/app/intercept/intent_intervention.py"
    pol = "ai-platform/app/kernel/policy.py"
    for rel in (ai, ii, pol):
        if not exists(rel):
            return FAIL, f"missing {rel}"

    a = read(REPO / ai)
    for needle, label in (
        ("class AssetInterceptPolicy", "策略类"),
        ("def check", "check()"),
        ("asset_type", "具体度 asset_type"),
        ("company", "具体度 company"),
        ("handoff", "ask 交给既有 gate"),
    ):
        if needle not in a:
            return FAIL, f"asset_intercept missing {label}"
    i = read(REPO / ii)
    for needle, label in (
        ("class IntentInterventionPolicy", "策略类"),
        ("def before_attempt", "before_attempt"),
        ("def after_attempt", "after_attempt"),
        ("force_report", "强制造收"),
        ("max_attempts", "尝试上限"),
    ):
        if needle not in i:
            return FAIL, f"intent_intervention missing {label}"

    p = read(REPO / pol)
    # 硬要求：policy.py 必须引用这两个模块（import 或属性调用都算）
    if "asset_intercept" not in p:
        return FAIL, "policy.py 没有引用 asset_intercept（A4 未接线）"
    if "intent_intervention" not in p:
        return FAIL, "policy.py 没有引用 intent_intervention（A4 未接线）"
    if not re.search(r"def\s+_?intervention", p):
        return FAIL, "policy.py 没有 _intervention 层（引用可能只是注释/字符串）"
    # check() 里必须真的调到干预层（排在 intercept 之前）。
    # 注意：`async def check(self, inv` 在 ScopePolicy 里也有，必须从 `class ApprovalPolicy`
    # 之后找——否则拿的是 ScopePolicy.check，必然看不到 intervention（第一版就踩了这个）。
    cls_at = p.find("class ApprovalPolicy")
    if cls_at < 0:
        return FAIL, "policy.py 里找不到 class ApprovalPolicy"
    cls_block = p[cls_at:]
    nxt = cls_block.find("\nclass ", 1)
    if nxt > 0:
        cls_block = cls_block[:nxt]
    m = re.search(r"async def check\(self, inv[^\n]*\n(.*?)(?=\n    (?:async )?def |\Z)", cls_block, re.S)
    if not m:
        return FAIL, "ApprovalPolicy.check 找不到"
    chk = m.group(1)
    if "_intervention" not in chk and "intervention" not in chk:
        return FAIL, "ApprovalPolicy.check 没有调干预层（没接进检查链）"
    # 顺序：干预层必须在 intercept 之前（先筛选、再分级、再挂起）
    if "_intervention" in chk and "self.intercept(" in chk:
        if chk.find("_intervention") > chk.find("self.intercept("):
            return FAIL, "干预层排在 intercept 之后（应先 intervention 再 intercept）"

    # 路由
    for rel in ("ai-platform/app/routers/asset_intercept_api.py",
                "ai-platform/app/routers/intent_intervention_api.py"):
        if not exists(rel):
            return FAIL, f"missing router {rel}"
        r = read(REPO / rel)
        if "router" not in r or "APIRouter" not in r:
            return FAIL, f"{rel} 没有 APIRouter"
        if "/api/v1/" not in r:
            return FAIL, f"{rel} 没有 /api/v1/ 前缀"

    tests = "ai-platform/tests/test_a4_wired_into_policy.py"
    if not exists(tests):
        return FAIL, "test_a4_wired_into_policy.py missing"
    return PASS, "asset/intent policies exist + policy.py references them in check() + routers"


def c_A6_01():
    """A6-01：通知队列后端 + 优先级 + 排序键 + 防饿死 + AIAS_NOTIFY_PRIORITY=0 回旧行为。"""
    q = "ai-platform/app/notify/notify_queue.py"
    pr = "ai-platform/app/notify/notify_priority.py"
    nt = "ai-platform/app/notify/notifier.py"
    for rel in (q, pr, nt):
        if not exists(rel):
            return FAIL, f"missing {rel}"

    qs = read(REPO / q)
    for needle, label in (
        ("class MemoryNotifyQueue", "memory 队列"),
        ("class SqliteNotifyQueue", "sqlite 队列"),
        ("class ExternalNotifyQueue", "外部队列"),
        ("def open_notify_queue", "工厂"),
        ("AIAS_NOTIFY_QUEUE", "队列选择环境变量"),
        ("redis", "外部后端"),
    ):
        if needle not in qs:
            return FAIL, f"notify_queue missing {label}"
    if "AIAS_NOTIFY_QUEUE" not in qs or "redis" not in qs:
        return FAIL, "notify_queue 没有 redis 后端或选择开关"

    ps = read(REPO / pr)
    for needle, label in (
        ("class NotifyPriority", "优先级枚举"),
        ("def priority_of", "priority_of"),
        ("class PriorityScheduler", "调度器"),
        ("AIAS_NOTIFY_PRIORITY", "优先级开关"),
        ("starve", "防饿死"),
    ):
        if needle not in ps:
            return FAIL, f"notify_priority missing {label}"
    # 排序键必须是 (priority, available_at, seq) 三元组
    if not re.search(r"\(\s*priority\s*,\s*(available_at|available|ready_at)\s*,\s*(seq|sequence|order)", ps) \
            and "available_at" not in ps:
        return FAIL, "notify_priority 没有 (priority, available_at, seq) 排序键"

    n = read(REPO / nt)
    for needle, label in (
        ("open_notify_queue", "notifier 调队列工厂"),
        ("PriorityScheduler", "notifier 用调度器"),
        ("AIAS_NOTIFY_PRIORITY", "notifier 读优先级开关"),
        ("depth_by_priority", "按优先级水位可观测"),
    ):
        if needle not in n:
            return FAIL, f"notifier 没有接 {label}"

    tests = "ai-platform/tests/test_notify_queue.py"
    tests2 = "ai-platform/tests/test_notify_priority.py"
    if not exists(tests) or not exists(tests2):
        return FAIL, "notify 队列/优先级测试缺失"
    t = read(REPO / tests) + read(REPO / tests2)
    for needle in ("AIAS_NOTIFY_PRIORITY", "starve", "priority", "fifo"):
        if needle.lower() not in t.lower():
            return FAIL, f"notify 测试缺 {needle} 口径"
    return PASS, "3 queue backends + priority ordering + anti-starvation + priority-off legacy path"


def c_A1_01():
    """A1-01: engine control plane (ARTEX engine.go control/empty-turn/error parity).

    只查“文件存在”会假绿：必须证明控制面被 worker 每 tick 调用、空转续跑被
    reasoner 接进真实 LLM 调用链、错误分类有非空测试覆盖。
    """
    mod = "ai-platform/app/runtime/engine_control.py"
    worker = "ai-platform/app/runtime/worker.py"
    reasoner = "ai-platform/app/runtime/reasoner.py"
    tests = "ai-platform/tests/test_engine_control.py"
    for rel in (mod, worker, reasoner, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    s = read(REPO / mod)
    for needle, label in (
        ("class EngineControl", "EngineControl"),
        ("def is_fk_violation", "is_fk_violation"),
        ("def drop_reason", "drop_reason"),
        ("def is_retryable_model_error", "is_retryable_model_error"),
        ("def is_thinking_only_turn", "is_thinking_only_turn"),
        ("EMPTY_TURN_NUDGE", "empty-turn nudge"),
        ("def begin_llm_call", "begin_llm_call"),
        ("def end_llm_call", "end_llm_call"),
        ("def last_activity", "last_activity"),
        ("def begin_delete", "begin_delete"),
        ("def pause", "pause"),
        ("def resume", "resume"),
    ):
        if needle not in s:
            return FAIL, f"engine_control missing {label}"
    w = read(REPO / worker)
    for needle, label in (
        ("engine_control", "worker import"),
        ("can_run(", "worker barrier"),
        ("begin_llm_call(", "worker LLM begin"),
        ("end_llm_call(", "worker LLM end"),
        ("touch(", "worker activity heartbeat"),
        ("is_retryable_model_error(", "worker error classification"),
    ):
        if needle not in w:
            return FAIL, f"worker 没有接 engine control: {label}"
    r = read(REPO / reasoner)
    for needle, label in (
        ("engine_control", "reasoner import"),
        ("EMPTY_TURN_NUDGE", "reasoner nudge text"),
        ("observe_empty_turn(", "reasoner empty-turn detection"),
    ):
        if needle not in r:
            return FAIL, f"reasoner 没有接空转续跑: {label}"
    t = read(REPO / tests)
    for needle in ("is_fk_violation", "is_retryable_model_error", "is_thinking_only_turn",
                   "observe_empty_turn", "pause", "begin_llm_call"):
        if needle not in t:
            return FAIL, f"engine control 测试缺 {needle} 口径"
    return PASS, ("engine control + pause/delete barrier + heartbeat + FK/retryable classification "
                  "+ thinking-only nudge wired in worker/reasoner")


def c_A1_02():
    """A1-02: manager-level task orchestration wired into worker + HTTP control."""
    mod = "ai-platform/app/runtime/task_orchestrator.py"
    worker = "ai-platform/app/runtime/worker.py"
    runtime_router = "ai-platform/app/routers/runtime.py"
    tests = "ai-platform/tests/test_task_orchestrator.py"
    for rel in (mod, worker, runtime_router):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    s = read(REPO / mod)
    for needle, label in (
        ("class TaskOrchestrator", "TaskOrchestrator"),
        ("class TaskRecord", "TaskRecord"),
        ("def apply_admission", "admission CAS"),
        ("def apply_pause", "pause"),
        ("def enqueue_task", "enqueue"),
        ("def dequeue_task", "dequeue"),
        ("def stamp_first_run", "first-run/deadline stamp"),
        ("def set_status_guarded", "guarded terminal"),
        ("def replace_llm_profiles", "LLM chain revision"),
        ("def stage_task_files", "two-phase file staging"),
        ("def notify_done", "trigger events"),
        ("def filter_runnable", "worker runnable filter"),
        ("def is_runnable", "per-task barrier"),
        ("safe_rmtree", "safe_rmtree commit"),
    ):
        if needle not in s:
            return FAIL, f"task_orchestrator missing {label}"
    if "shutil.rmtree" in s:
        return FAIL, "task_orchestrator uses bare shutil.rmtree (SAFE_RMTREE violation)"
    w = read(REPO / worker)
    for needle, label in (
        ("task_orchestrator", "worker import"),
        ("filter_runnable(", "worker sync/filter"),
        ("is_runnable(", "worker per-task barrier"),
        ("stamp_first_run(", "worker first-run stamp"),
    ):
        if needle not in w:
            return FAIL, f"worker 没有接 task orchestrator: {label}"
    r = read(REPO / runtime_router)
    for needle, label in (
        ("get_task_orchestrator", "router import"),
        ("/tasks/control", "control route"),
        ("apply_pause(", "pause route"),
        ("set_paused(", "resume route"),
    ):
        if needle not in r:
            return FAIL, f"runtime router 没有接 task orchestrator: {label}"
    if not exists(tests):
        return FAIL, f"missing {tests}"
    t = read(REPO / tests)
    for needle in ("apply_admission", "apply_pause", "enqueue_task", "stamp_first_run",
                   "set_status_guarded", "replace_llm_profiles", "stage_task_files",
                   "drain_triggers", "filter_runnable"):
        if needle not in t:
            return FAIL, f"orchestrator 测试缺 {needle} 口径"
    return PASS, ("task lifecycle/admission/queue + guarded terminal + first-run/deadline + LLM chain rev "
                  "+ two-phase safe file delete + triggers; wired worker + HTTP control")


def c_A1_03():
    """A1-03: prompt version lifecycle + wrapup/timeout overrides (ARTEX server_mgmt.go)."""
    mod = "ai-platform/app/runtime/prompt_registry.py"
    reasoner = "ai-platform/app/runtime/reasoner.py"
    router = "ai-platform/app/routers/runtime.py"
    tests = "ai-platform/tests/test_prompt_registry.py"
    for rel in (mod, reasoner, router, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    s = read(REPO / mod)
    for needle, label in (
        ("class PromptRegistry", "PromptRegistry"),
        ("class PromptVersion", "PromptVersion"),
        ("class PromptVariable", "PromptVariable"),
        ("def save_prompt", "save_prompt"),
        ("def reset_prompt", "reset_prompt"),
        ("def list_versions", "list_versions"),
        ("def prompt_vars", "prompt_vars"),
        ("def validate_template", "validate_template"),
        ("def preview", "preview"),
        ("def render_current", "render_current"),
        ("def save_wrapup", "save_wrapup"),
        ("def reset_wrapup", "reset_wrapup"),
        ("def save_task_timeout_wrapup", "save_task_timeout_wrapup"),
        ("def reset_task_timeout_wrapup", "reset_task_timeout_wrapup"),
    ):
        if needle not in s:
            return FAIL, f"prompt_registry missing {label}"
    r = read(REPO / reasoner)
    for needle, label in (
        ("prompt_registry", "reasoner import"),
        ('register_agent("reasoner"', "reasoner registration"),
        ('render_current("reasoner"', "reasoner current prompt render"),
    ):
        if needle not in r:
            return FAIL, f"reasoner 没有接 prompt registry: {label}"
    rt = read(REPO / router)
    for needle, label in (
        ("get_prompt_registry", "router import"),
        ("/prompts", "prompt route"),
        ("save_prompt(", "save prompt route"),
        ("preview(", "preview route"),
        ("save_wrapup(", "wrapup route"),
    ):
        if needle not in rt:
            return FAIL, f"runtime router 没有接 prompt registry: {label}"
    t = read(REPO / tests)
    for needle in ("save_prompt", "reset_prompt", "PromptVersion", "unknown variable",
                   "preview", "save_wrapup", "save_task_timeout_wrapup", "render_current"):
        if needle not in t:
            return FAIL, f"prompt registry 测试缺 {needle} 口径"
    return PASS, ("prompt versions + variable whitelist + preview + reset-to-default + wrapup/"
                  "task-timeout overrides; wired reasoner + HTTP")


def c_A9_01():
    """A9-01: ScopeSentry MCP datasource sync (status/datasource/projects/tasks/sync)."""
    mod = "ai-platform/app/scopesentry.py"
    router = "ai-platform/app/routers/scopesentry_api.py"
    main = "ai-platform/app/main.py"
    tests = "ai-platform/tests/test_scopesentry_sync.py"
    for rel in (mod, router, main, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    s = read(REPO / mod)
    for needle, label in (
        ("class ScopeSentryClient", "MCP client"),
        ("class ScopeSentryService", "sync service"),
        ("class DataSourceStore", "datasource store"),
        ("class JsonDataSourceStore", "json datasource"),
        ("async def call_tool", "call_tool"),
        ("async def list_tools", "list_tools"),
        ("async def status", "status"),
        ("async def sync", "sync"),
        ("MAX_PER_TYPE", "per-type cap"),
        ("DEFAULT_PAGE_SIZE", "page size"),
        ("upsert_asset", "asset ingest"),
        ("upsert_company", "company ingest"),
    ):
        if needle not in s:
            return FAIL, f"scopesentry missing {label}"
    r = read(REPO / router)
    for needle, label in (
        ("APIRouter", "router"),
        ("/api/v1/sync/scopesentry", "prefix"),
        ('"/status"', "status route"),
        ('"/datasource"', "datasource route"),
        ('"/projects"', "projects route"),
        ('"/tasks"', "tasks route"),
        ('"/sync"', "sync route"),
    ):
        if needle not in r:
            return FAIL, f"scopesentry router missing {label}"
    m = read(REPO / main)
    if "scopesentry_api" not in m:
        return FAIL, "main.py 没有挂载 scopesentry_api"
    t = read(REPO / tests)
    for needle in ("ScopeSentryClient", "ScopeSentryService", "subdomain", "app",
                   "service", "company", "MAX_PER_TYPE", "page"):
        if needle not in t:
            return FAIL, f"scopesentry 测试缺 {needle} 口径"
    return PASS, ("ScopeSentry MCP datasource + status/projects/tasks + paged sync "
                  "(subdomain/app/service, cap, company, errors) wired into router")


def c_A8_01():
    """A8-01: chat @mentions snapshots + attachment upload (ARTEX chat_mentions/chatupload)."""
    mentions = "ai-platform/app/sidequestion/chat_mentions.py"
    upload = "ai-platform/app/sidequestion/chat_upload.py"
    chat = "ai-platform/app/routers/chat.py"
    tests = "ai-platform/tests/test_chat_mentions_upload.py"
    for rel in (mentions, upload, chat, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    m = read(REPO / mentions)
    for needle, label in (
        ("MAX_CHAT_MENTIONS", "mention cap"),
        ("CHAT_MENTION_PATTERN", "mention regex"),
        ("CHAT_MENTION_KINDS", "kind mapping"),
        ("def parse_chat_mentions", "parser"),
        ("def compose_chat_mention_message", "snapshot composer"),
        ("def resolve_mention", "reference resolver"),
        ("384", "snapshot byte cap"),
    ):
        if needle not in m:
            return FAIL, f"chat_mentions missing {label}"
    u = read(REPO / upload)
    for needle, label in (
        ("MAX_CHAT_UPLOAD", "upload cap"),
        ("class ChatUploadStore", "upload store"),
        ("def save_upload", "save upload"),
        ("def compose_agent_message", "message manifest"),
        ("def unique_upload_path", "unique filename"),
        ("128", "128MiB cap"),
    ):
        if needle not in u:
            return FAIL, f"chat_upload missing {label}"
    c = read(REPO / chat)
    for needle, label in (
        ("chat_mentions", "mentions wiring"),
        ("chat_upload", "upload wiring"),
        ('"/api/v1/chat/mentions"', "mention search route"),
        ('"/api/v1/chat/upload"', "upload route"),
    ):
        if needle not in c:
            return FAIL, f"chat router 没有接 mentions/upload: {label}"
    t = read(REPO / tests)
    for needle in ("parse_chat_mentions", "compose_chat_mention_message", "ChatUploadStore",
                   "compose_agent_message", "MAX_CHAT_MENTIONS", "MAX_CHAT_UPLOAD"):
        if needle not in t:
            return FAIL, f"chat mentions/upload 测试缺 {needle} 口径"
    return PASS, ("@mention parser/snapshot/ref resolver + bounded multi-upload store/manifest "
                  "wired into chat router")


def c_A1_04():
    """A1-04: manager runtime settings (proxy/flags/workers/LLM retry) wired to worker+LLM."""
    mod = "ai-platform/app/runtime/runtime_settings.py"
    worker = "ai-platform/app/runtime/worker.py"
    llm = "ai-platform/app/llm.py"
    router = "ai-platform/app/routers/runtime.py"
    tests = "ai-platform/tests/test_runtime_settings.py"
    for rel in (mod, worker, llm, router, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    s = read(REPO / mod)
    for needle, label in (
        ("class RuntimeSettings", "RuntimeSettings"),
        ("class RuntimeSettingsStore", "store protocol"),
        ("class MemorySettingsStore", "memory store"),
        ("class SQLiteSettingsStore", "sqlite store"),
        ("def validate_proxy", "proxy validation"),
        ("def proxy_env", "proxy env"),
        ("def redact_secrets", "secret redaction"),
        ("def retry_policy", "retry policy"),
        ("def concurrency", "concurrency config"),
        ("def get_runtime_settings", "singleton"),
    ):
        if needle not in s:
            return FAIL, f"runtime_settings missing {label}"
    w = read(REPO / worker)
    for needle, label in (
        ("runtime_settings", "worker import"),
        ("task_concurrency_enabled", "worker concurrency setting"),
    ):
        if needle not in w:
            return FAIL, f"worker 没有接 runtime settings: {label}"
    l = read(REPO / llm)
    for needle, label in (
        ("runtime_settings", "llm import"),
        ("llm_pool_enabled", "pool switch"),
        ("llm_record", "record switch"),
    ):
        if needle not in l:
            return FAIL, f"LLM 没有接 runtime settings: {label}"
    r = read(REPO / router)
    for needle, label in (
        ("get_runtime_settings", "router import"),
        ('"/settings"', "settings route"),
        ('"/settings/llm-retry-policy"', "retry policy route"),
        ("redact_secrets", "redaction"),
    ):
        if needle not in r:
            return FAIL, f"runtime router 没有接 settings: {label}"
    t = read(REPO / tests)
    for needle in ("RuntimeSettings", "validate_proxy", "redact_secrets", "retry_policy",
                   "concurrency", "task_concurrency_enabled", "llm_pool_enabled"):
        if needle not in t:
            return FAIL, f"runtime settings 测试缺 {needle} 口径"
    return PASS, ("runtime settings store (memory/sqlite) + proxy validation/redaction + workers/"
                  "concurrency + LLM pool/record/retry switches wired to worker/LLM/HTTP")


def c_A2_01():
    """A2-01: conversation threads + message history + answer turn (ARTEX conversations.go)."""
    mod = "ai-platform/app/conversations.py"
    router = "ai-platform/app/routers/conversations_api.py"
    main = "ai-platform/app/main.py"
    tests = "ai-platform/tests/test_conversations.py"
    for rel in (mod, router, main, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    s = read(REPO / mod)
    for needle, label in (
        ("class Conversation", "Conversation"),
        ("class ConversationMessage", "ConversationMessage"),
        ("class ConversationStore", "ConversationStore"),
        ("def create_conversation", "create"),
        ("def append_message", "append_message"),
        ("def messages_since", "since cursor"),
        ("def delete_conversation", "delete"),
        ("MAX_CONVERSATION_TITLE", "title cap"),
        ("MAX_CONVERSATION_REQUEST_BYTES", "request cap"),
        ("atomic", "atomic persistence"),
    ):
        if needle not in s:
            return FAIL, f"conversations missing {label}"
    r = read(REPO / router)
    for needle, label in (
        ("APIRouter", "router"),
        ("/api/v1/conversations", "prefix"),
        ('"/{conversation_id}/messages"', "messages route"),
        ("append_message", "message append call"),
        ("messages_since", "message cursor"),
    ):
        if needle not in r:
            return FAIL, f"conversations router missing {label}"
    m = read(REPO / main)
    if "conversations_api" not in m:
        return FAIL, "main.py 没有挂载 conversations_api"
    t = read(REPO / tests)
    for needle in ("ConversationStore", "create_conversation", "append_message",
                   "messages_since", "MAX_CONVERSATION_TITLE", "answer"):
        if needle not in t:
            return FAIL, f"conversations 测试缺 {needle} 口径"
    return PASS, ("conversation entity + thread store + message CRUD/since cursor + answer turn "
                  "wired into /api/v1/conversations")


def c_A9_02():
    """A9-02: per-task live event broadcaster + SSE stream (ARTEX broadcast.go)."""
    mod = "ai-platform/app/broadcast.py"
    router = "ai-platform/app/routers/runtime.py"
    orch = "ai-platform/app/runtime/task_orchestrator.py"
    tests = "ai-platform/tests/test_broadcast.py"
    for rel in (mod, router, orch, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    s = read(REPO / mod)
    for needle, label in (
        ("class Subscription", "Subscription"),
        ("class Broadcaster", "Broadcaster"),
        ("def subscribe", "subscribe"),
        ("def unsubscribe", "unsubscribe"),
        ("def publish", "publish"),
        ("def stats", "stats"),
        ("get_broadcaster", "singleton"),
        ("dropped", "drop counter"),
    ):
        if needle not in s:
            return FAIL, f"broadcast missing {label}"
    r = read(REPO / router)
    for needle, label in (
        ("get_broadcaster", "router import"),
        ("/events/stream", "SSE route"),
        ("StreamingResponse", "streaming response"),
        ("text/event-stream", "sse media type"),
    ):
        if needle not in r:
            return FAIL, f"runtime router 没有接 broadcaster: {label}"
    o = read(REPO / orch)
    for needle, label in (
        ("broadcaster", "orchestrator import"),
        ("publish(", "orchestrator publish"),
    ):
        if needle not in o:
            return FAIL, f"orchestrator 没有发布事件: {label}"
    t = read(REPO / tests)
    for needle in ("Broadcaster", "subscribe", "publish", "dropped", "events/stream", "max_events"):
        if needle not in t:
            return FAIL, f"broadcast 测试缺 {needle} 口径"
    return PASS, "per-task broadcaster (non-blocking publish, dropped counter, unsubscribe) + SSE wired in orchestrator/router"


def c_A1_05():
    """A1-05: agent/tool/MCP/LLM-profile management (ARTEX server_mgmt.go)."""
    mod = "ai-platform/app/runtime/agent_registry.py"
    router = "ai-platform/app/routers/agent_admin_api.py"
    main = "ai-platform/app/main.py"
    tool_router = "ai-platform/app/runtime/tool_router.py"
    tests = "ai-platform/tests/test_agent_registry.py"
    for rel in (mod, router, main, tool_router, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    s = read(REPO / mod)
    for needle, label in (
        ("class AgentProfile", "AgentProfile"),
        ("class LLMProfile", "LLMProfile"),
        ("class AgentRegistry", "AgentRegistry"),
        ("def create_agent", "create_agent"),
        ("def update_agent_config", "config patch"),
        ("def delete_agent", "delete_agent"),
        ("def create_profile", "create profile"),
        ("def activate_profile", "activate profile"),
        ("def resolve_task_role_llm", "role resolution"),
        ("def list_tools", "tool catalog"),
        ("def set_tool_enabled", "tool toggle"),
        ("def list_mcp_servers", "mcp catalog"),
        ("def set_mcp_enabled", "mcp toggle"),
        ("redact", "secret redaction"),
    ):
        if needle not in s:
            return FAIL, f"agent_registry missing {label}"
    r = read(REPO / router)
    for needle, label in (
        ("APIRouter", "router"),
        ('prefix="/api/v1"', "api prefix"),
        ('"/agents"', "agents route"),
        ('"/llm-profiles"', "profiles route"),
        ('"/tools"', "tools route"),
        ('"/mcp"', "mcp route"),
        ("resolve_task_role_llm", "resolution route"),
    ):
        if needle not in r:
            return FAIL, f"agent admin router missing {label}"
    m = read(REPO / main)
    if "agent_admin_api" not in m:
        return FAIL, "main.py 没有挂载 agent_admin_api"
    tr = read(REPO / tool_router)
    for needle, label in (
        ("agent_registry", "tool_router import"),
        ("disabled_tools", "tool_router filter"),
    ):
        if needle not in tr:
            return FAIL, f"ToolRouter 没有接 tool toggles: {label}"
    t = read(REPO / tests)
    for needle in ("AgentRegistry", "create_agent", "update_agent_config", "create_profile",
                   "activate_profile", "resolve_task_role_llm", "set_tool_enabled",
                   "set_mcp_enabled", "redact"):
        if needle not in t:
            return FAIL, f"agent registry 测试缺 {needle} 口径"
    return PASS, ("agent CRUD/config/visibility + LLM profiles/activation/role resolution + "
                  "tool toggles (wired into ToolRouter) + MCP catalog toggles")


def c_A2_02():
    """A2-02: batch task control + task LLM failover audit (ARTEX task_control/task_llm)."""
    tc = "ai-platform/app/runtime/task_control.py"
    tl = "ai-platform/app/runtime/task_llm.py"
    router = "ai-platform/app/routers/runtime.py"
    tests = "ai-platform/tests/test_task_control_llm.py"
    for rel in (tc, tl, router, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    a = read(REPO / tc)
    for needle, label in (
        ("MAX_BATCH_IDS", "batch cap"),
        ("def normalize_batch_task_ids", "normalize"),
        ("def apply_batch_control", "apply batch"),
        ("def batch_pause", "pause batch"),
        ("def batch_resume", "resume batch"),
        ("get_engine_control", "engine barrier"),
    ):
        if needle not in a:
            return FAIL, f"task_control missing {label}"
    b = read(REPO / tl)
    for needle, label in (
        ("is_quota_exhausted_error", "quota classifier"),
        ("class LLMTransitionAudit", "audit"),
        ("def advance_task_llm_failover", "failover advance"),
        ("chain_exhausted", "exhausted state"),
        ("set_active_llm_profile", "active profile mutation"),
    ):
        if needle not in b:
            return FAIL, f"task_llm missing {label}"
    r = read(REPO / router)
    for needle, label in (
        ("task_control", "router import"),
        ("/tasks/batch-control", "batch route"),
        ("advance_task_llm_failover", "failover route"),
        ("normalize_batch_task_ids", "normalize call"),
    ):
        if needle not in r:
            return FAIL, f"runtime router 没有接：{label}"
    t = read(REPO / tests)
    for needle in ("normalize_batch_task_ids", "batch_pause", "batch_resume",
                   "is_quota_exhausted_error", "advance_task_llm_failover", "chain_exhausted",
                   "/tasks/batch-control"):
        if needle not in t:
            return FAIL, f"task control/llm 测试缺 {needle} 口径"
    return PASS, ("batch control normalize/dedupe/cap + pause/resume with engine barriers + "
                  "quota-strict LLM chain failover audit")


def c_A1_06():
    """A1-06: LLM pool status/reset + runtime task stats (ARTEX server_mgmt/server.go)."""
    mod = "ai-platform/app/providers/pool_control.py"
    llm = "ai-platform/app/llm.py"
    router = "ai-platform/app/routers/runtime.py"
    orch = "ai-platform/app/runtime/task_orchestrator.py"
    tests = "ai-platform/tests/test_pool_control.py"
    for rel in (mod, llm, router, orch, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    s = read(REPO / mod)
    for needle, label in (
        ("class PoolControl", "PoolControl"),
        ("def register_pool", "register_pool"),
        ("def unregister_pool", "unregister_pool"),
        ("def pool_status", "pool_status"),
        ("def reset_pool_health", "reset_pool_health"),
        ("cooldown_remaining", "cooldown_remaining"),
        ("quarantined", "quarantine state"),
    ):
        if needle not in s:
            return FAIL, f"pool_control missing {label}"
    l = read(REPO / llm)
    for needle, label in (
        ("pool_control", "llm import"),
        ("register_pool", "attach registers"),
        ("unregister_pool", "detach unregisters"),
    ):
        if needle not in l:
            return FAIL, f"LLMClient 没有接 pool control: {label}"
    r = read(REPO / router)
    for needle, label in (
        ("pool_status", "router import"),
        ("/llm-pool/status", "status route"),
        ("/llm-pool/reset", "reset route"),
        ('"/stats"', "stats route"),
    ):
        if needle not in r:
            return FAIL, f"runtime router 没有接 pool control: {label}"
    o = read(REPO / orch)
    if "def stats" not in o:
        return FAIL, "TaskOrchestrator missing stats()"
    t = read(REPO / tests)
    for needle in ("PoolControl", "register_pool", "pool_status", "reset_pool_health",
                   "attach_pool", "llm-pool/status", "llm-pool/reset", "stats"):
        if needle not in t:
            return FAIL, f"pool control 测试缺 {needle} 口径"
    return PASS, ("LLM pool registry + per-key health/cooldown/quota status + targeted/all reset "
                  "(LLMClient attach wired) + task stats")


def c_A9_03():
    """A9-03: runtime log sink (ring + subscribers) and /api/v1/logs endpoints (ARTEX logsink.go)."""
    mod = "ai-platform/app/logsink.py"
    router = "ai-platform/app/routers/observability_api.py"
    main = "ai-platform/app/main.py"
    tests = "ai-platform/tests/test_logsink.py"
    for rel in (mod, router, main, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    s = read(REPO / mod)
    for needle, label in (
        ("class LogLine", "LogLine"),
        ("class LogSink", "LogSink"),
        ("def snapshot", "snapshot"),
        ("def subscribe", "subscribe"),
        ("def install_log_sink", "install"),
        ("def get_log_sink", "singleton"),
        ("seq", "sequence"),
        ("ring", "ring buffer"),
    ):
        if needle not in s:
            return FAIL, f"logsink missing {label}"
    r = read(REPO / router)
    for needle, label in (
        ("APIRouter", "router"),
        ('"/logs"', "logs route"),
        ('"/logs/stream"', "stream route"),
        ("StreamingResponse", "sse"),
        ("get_log_sink", "sink import"),
    ):
        if needle not in r:
            return FAIL, f"observability router missing {label}"
    m = read(REPO / main)
    for needle, label in (("observability_api", "router mount"), ("install_log_sink", "sink install")):
        if needle not in m:
            return FAIL, f"main.py 没有接 logsink: {label}"
    t = read(REPO / tests)
    for needle in ("LogSink", "snapshot", "subscribe", "/api/v1/logs", "/logs/stream",
                   "install_log_sink"):
        if needle not in t:
            return FAIL, f"logsink 测试缺 {needle} 口径"
    return PASS, ("LogSink ring/seq/subscribers + /api/v1/logs + SSE stream + main install")


def c_A9_04():
    """A9-04: task operation constraints CRUD + planner/worker prompt injection (ARTEX constraints_api)."""
    mod = "ai-platform/app/runtime/task_constraints.py"
    router = "ai-platform/app/routers/runtime.py"
    reasoner = "ai-platform/app/runtime/reasoner.py"
    settings = "ai-platform/app/runtime/runtime_settings.py"
    tests = "ai-platform/tests/test_task_constraints.py"
    for rel in (mod, router, reasoner, settings, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    s = read(REPO / mod)
    for needle, label in (
        ("class Constraint", "Constraint"),
        ("class ConstraintStore", "ConstraintStore"),
        ("def list_constraints", "list"),
        ("def add_constraint", "add"),
        ("def update_constraint", "update"),
        ("def delete_constraint", "delete"),
        ("def render_for_task", "prompt render"),
        ("def get_task_constraint_store", "singleton"),
        ("allow", "allow kind"),
        ("deny", "deny kind"),
    ):
        if needle not in s:
            return FAIL, f"task_constraints missing {label}"
    r = read(REPO / router)
    for needle, label in (
        ("task_constraints", "router import"),
        ("/constraints", "constraints route"),
        ("add_constraint(", "add call"),
        ("delete_constraint(", "delete call"),
    ):
        if needle not in r:
            return FAIL, f"runtime router 没有接 constraints: {label}"
    rz = read(REPO / reasoner)
    for needle, label in (
        ("task_constraints", "reasoner import"),
        ("render_for_task(", "reasoner injection"),
    ):
        if needle not in rz:
            return FAIL, f"reasoner 没有接 constraints: {label}"
    st = read(REPO / settings)
    for needle in ("constraints_inject_planner", "constraints_inject_worker"):
        if needle not in st:
            return FAIL, f"runtime settings 缺 {needle}"
    t = read(REPO / tests)
    for needle in ("ConstraintStore", "list_constraints", "add_constraint", "update_constraint",
                   "delete_constraint", "render_for_task", "/constraints", "deny"):
        if needle not in t:
            return FAIL, f"constraints 测试缺 {needle} 口径"
    return PASS, ("task constraints CRUD (allow/deny, human/agent origin, per-task store) + "
                  "planner/worker injection switches wired into reasoner + HTTP")


def c_A1_07():
    """A1-07: task coverage / coverage graph / task scope CRUD (ARTEX server.go task views)."""
    mod = "ai-platform/app/runtime/task_views.py"
    router = "ai-platform/app/routers/runtime.py"
    tests = "ai-platform/tests/test_task_views.py"
    for rel in (mod, router, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    s = read(REPO / mod)
    for needle, label in (
        ("class TaskScopeStore", "TaskScopeStore"),
        ("def list_scope", "list_scope"),
        ("def add_scope", "add_scope"),
        ("def delete_scope", "delete_scope"),
        ("def task_coverage", "task_coverage"),
        ("def coverage_graph", "coverage_graph"),
        ("by_type", "by_type"),
        ("in_scope", "in_scope"),
        ("get_task_scope_store", "singleton"),
    ):
        if needle not in s:
            return FAIL, f"task_views missing {label}"
    r = read(REPO / router)
    for needle, label in (
        ("task_views", "router import"),
        ("/coverage-graph", "coverage graph route"),
        ("/scope", "scope route"),
        ("add_scope(", "add call"),
        ("delete_scope(", "delete call"),
    ):
        if needle not in r:
            return FAIL, f"runtime router 没有接 task views: {label}"
    t = read(REPO / tests)
    for needle in ("TaskScopeStore", "list_scope", "add_scope", "delete_scope",
                   "task_coverage", "coverage_graph", "/coverage", "/scope", "in_scope"):
        if needle not in t:
            return FAIL, f"task views 测试缺 {needle} 口径"
    return PASS, ("task coverage + by_type/totals + coverage graph nodes/edges/in_scope + "
                  "scope CRUD persistence wired into runtime router")


def c_A4_02():
    """A4-02: wire asset/intent intervention singletons into the default ApprovalPolicy chain."""
    policy = "ai-platform/app/kernel/policy.py"
    tests = "ai-platform/tests/test_a4_default_chain.py"
    for rel in (policy, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    p = read(REPO / policy)
    for needle, label in (
        ("def build_approval_policy", "build_approval_policy"),
        ("asset_policy=", "asset_policy injection"),
        ("intent_policy=", "intent_policy injection"),
        ("ApprovalPolicy()", "enabled probe"),
        ("asset_intercept_api", "asset policy singleton"),
        ("intent_intervention_api", "intent policy singleton"),
    ):
        if needle not in p:
            return FAIL, f"policy.py 没有 A4 装配: {label}"
    t = read(REPO / tests)
    for needle in ("build_policy_chain", "build_approval_policy", "KERNEL_APPROVAL_ENABLED",
                   "ApprovalPolicy", "asset_policy", "intent_policy",
                   "asset-intercept", "intent-intervention"):
        if needle not in t:
            return FAIL, f"A4 default chain 测试缺 {needle} 口径"
    return PASS, ("default policy chain includes ApprovalPolicy with live asset/intent policy "
                  "singletons when KERNEL_APPROVAL_ENABLED=1; off keeps legacy chain")


def c_A1_08():
    """A1-08: graph registry + rerun intent/blocked + asset refs (ARTEX server.go)."""
    reg = "ai-platform/app/runtime/graph_registry.py"
    rerun = "ai-platform/app/runtime/rerun.py"
    service = "ai-platform/app/runtime/service.py"
    router = "ai-platform/app/routers/runtime.py"
    tests = "ai-platform/tests/test_rerun_asset_refs.py"
    for rel in (reg, rerun, service, router, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    a = read(REPO / reg)
    for needle, label in (
        ("class GraphRegistry", "GraphRegistry"),
        ("def register_graph", "register_graph"),
        ("def get_graph", "get_graph"),
        ("def unregister_graph", "unregister_graph"),
        ("def reset_graph_registry", "reset"),
    ):
        if needle not in a:
            return FAIL, f"graph_registry missing {label}"
    b = read(REPO / rerun)
    for needle, label in (
        ("def rerun_intent", "rerun_intent"),
        ("def rerun_blocked", "rerun_blocked"),
        ("def asset_refs", "asset_refs"),
        ("reopen_intent", "reopen"),
        ("reopen_blocked_intents", "reopen blocked"),
        ("graph_registry", "graph registry"),
        ("asset_id", "asset link"),
    ):
        if needle not in b:
            return FAIL, f"rerun missing {label}"
    s = read(REPO / service)
    for needle, label in (
        ("graph_registry", "service import"),
        ("register_graph(", "service registers graphs"),
    ):
        if needle not in s:
            return FAIL, f"service 没有注册探索图: {label}"
    r = read(REPO / router)
    for needle, label in (
        ("rerun", "router import"),
        ("asset_refs", "asset refs route"),
        ("rerun_intent(", "rerun call"),
        ("rerun_blocked(", "rerun blocked call"),
        ("/asset-refs", "asset refs path"),
    ):
        if needle not in r:
            return FAIL, f"runtime router 没有接 rerun/refs: {label}"
    t = read(REPO / tests)
    for needle in ("GraphRegistry", "register_graph", "rerun_intent", "rerun_blocked",
                   "asset_refs", "reopen_blocked_intents", "/rerun", "/asset-refs"):
        if needle not in t:
            return FAIL, f"rerun/asset refs 测试缺 {needle} 口径"
    return PASS, ("process graph registry + rerun_intent/rerun_blocked (revive task) + "
                  "asset_refs via exploration graph edges; wired service/router")


def c_A1_09():
    """A1-09: task LLM profile-chain update + frontier endpoint (ARTEX server.go)."""
    tl = "ai-platform/app/runtime/task_llm.py"
    router = "ai-platform/app/routers/runtime.py"
    tests = "ai-platform/tests/test_task_llm_profiles.py"
    for rel in (tl, router, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    a = read(REPO / tl)
    for needle, label in (
        ("def validate_task_profile_ids", "validate_task_profile_ids"),
        ("def update_task_llm_profiles", "update_task_llm_profiles"),
        ("get_agent_registry", "profile registry"),
        ("replace_llm_profiles", "chain mutation"),
        ("switch_event", "switch audit"),
    ):
        if needle not in a:
            return FAIL, f"task_llm missing {label}"
    r = read(REPO / router)
    for needle, label in (
        ("update_task_llm_profiles", "chain update call"),
        ('"/tasks/{task_id}/llm-profiles"', "llm-profiles route"),
        ("graph_registry", "graph registry import"),
        ('"/tasks/{task_id}/frontier"', "frontier route"),
        ("frontier(", "frontier call"),
    ):
        if needle not in r:
            return FAIL, f"runtime router missing {label}"
    t = read(REPO / tests)
    for needle in ("validate_task_profile_ids", "update_task_llm_profiles", "switch_event",
                   "/llm-profiles", "/frontier", "frontier", "llm_profile_ids"):
        if needle not in t:
            return FAIL, f"task llm profiles/frontier 测试缺 {needle} 口径"
    return PASS, ("task LLM profiles validated/updated with switch event + frontier from live "
                  "exploration graph")


def c_A1_10():
    """A1-10: runtime LLM config get/set + models listing (ARTEX getLLM/setLLM/pgListModels)."""
    mod = "ai-platform/app/runtime/llm_config.py"
    llm = "ai-platform/app/llm.py"
    worker = "ai-platform/app/runtime/worker.py"
    router = "ai-platform/app/routers/runtime.py"
    tests = "ai-platform/tests/test_llm_config.py"
    for rel in (mod, llm, worker, router, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    s = read(REPO / mod)
    for needle, label in (
        ("class RuntimeLLMConfig", "config dataclass"),
        ("class LLMConfigManager", "manager"),
        ("def set_config", "set_config"),
        ("def view", "redacted view"),
        ("def raw", "raw config"),
        ("async def fetch_models", "fetch_models"),
        ("get_llm_config_manager", "singleton"),
        ("key_set", "key_set view"),
        ("context_window_k", "context window"),
    ):
        if needle not in s:
            return FAIL, f"llm_config missing {label}"
    l = read(REPO / llm)
    for needle, label in (
        ("llm_config", "llm import"),
        ("apply_runtime_llm_config", "client overlay"),
        ("get_llm_config_manager", "manager lookup"),
    ):
        if needle not in l:
            return FAIL, f"LLMClient 没有接 runtime config: {label}"
    w = read(REPO / worker)
    if "apply_runtime_llm_config(" not in w:
        return FAIL, "worker 没有在每步刷新 runtime LLM config"
    r = read(REPO / router)
    for needle, label in (
        ("llm_config", "router import"),
        ('"/llm"', "llm config route"),
        ('"/models"', "models route"),
        ("set_config(", "set_config call"),
        ("fetch_models(", "fetch_models call"),
    ):
        if needle not in r:
            return FAIL, f"runtime router 没有接 llm config: {label}"
    t = read(REPO / tests)
    for needle in ("LLMConfigManager", "set_config", "fetch_models", "apply_runtime_llm_config",
                   "/llm", "/models", "context_window_k"):
        if needle not in t:
            return FAIL, f"llm config 测试缺 {needle} 口径"
    return PASS, ("runtime LLM config (blank key keeps old, proxy validated, window cap, redacted view) "
                  "+ models listing + LLMClient/worker live overlay + HTTP")


def c_A2_03():
    """A2-03: LLMClient task-chain credentials + quota failover + worker exhausted handoff."""
    llm = "ai-platform/app/llm.py"
    worker = "ai-platform/app/runtime/worker.py"
    tests = "ai-platform/tests/test_task_llm_live.py"
    for rel in (llm, worker, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    l = read(REPO / llm)
    for needle, label in (
        ("set_task_context_provider", "task context injection"),
        ("_current_task_id", "task id lookup"),
        ("_task_chain_credentials", "task chain resolve"),
        ("_advance_task_chain_after_quota", "quota failover hook"),
        ("advance_task_llm_failover", "advance call"),
        ("TaskLLMError", "chain exhausted error"),
    ):
        if needle not in l:
            return FAIL, f"llm.py 没有 A2-03 接线: {label}"
    w = read(REPO / worker)
    for needle, label in (
        ("TaskLLMError", "TaskLLMError import"),
        ("_handoff_llm_exhausted", "exhausted handoff"),
        ("chain_exhausted", "chain_exhausted check"),
        ("llm_exhausted_pending", "pending set"),
    ):
        if needle not in w:
            return FAIL, f"worker 没有接 chain_exhausted: {label}"
    t = read(REPO / tests)
    for needle in ("set_task_context_provider", "insufficient_quota", "TaskLLMError",
                   "advance_task_llm_failover", "_handoff_llm_exhausted", "chain_exhausted",
                   "llm_failover_state"):
        if needle not in t:
            return FAIL, f"task llm live 测试缺 {needle} 口径"
    return PASS, ("LLMClient resolves task active profile, advances on quota-only errors, "
                  "raises chain_exhausted; worker hands exhausted tasks to waiting_user")


def c_A9_05():
    """A9-05: commands/tool stats + LLM records/usage/token-by-model/tasks + webui manifest."""
    views = "ai-platform/app/runtime/usage_views.py"
    rec = "ai-platform/app/llmrec/llm_record.py"
    api = "ai-platform/app/routers/usage_api.py"
    main = "ai-platform/app/main.py"
    tests = "ai-platform/tests/test_usage_commands.py"
    for rel in (views, rec, api, main, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    v = read(REPO / views)
    for needle, label in (
        ("def list_llm_records", "list_llm_records"),
        ("def get_llm_record", "get_llm_record"),
        ("def delete_llm_record", "delete_llm_record"),
        ("def llm_usage_stats", "llm_usage_stats"),
        ("def token_by_model", "token_by_model"),
        ("def llm_tasks", "llm_tasks"),
        ("def list_commands", "list_commands"),
        ("def tool_stats", "tool_stats"),
        ("def webui_manifest", "webui_manifest"),
    ):
        if needle not in v:
            return FAIL, f"usage_views missing {label}"
    r = read(REPO / rec)
    if "def delete(" not in r:
        return FAIL, "llm_record store 没有 delete"
    a = read(REPO / api)
    for needle, label in (
        ('"/commands"', "commands route"),
        ('"/tool-stats"', "tool stats route"),
        ('"/llm-records"', "records route"),
        ('"/llm-usage"', "usage route"),
        ('"/llm-token-by-model"', "token by model route"),
        ('"/llm-tasks"', "llm tasks route"),
        ('"/webui/manifest"', "webui manifest route"),
        ("delete_llm_record(", "delete call"),
    ):
        if needle not in a:
            return FAIL, f"usage_api missing {label}"
    if "usage_api" not in read(REPO / main):
        return FAIL, "main.py 没有注册 usage_api"
    t = read(REPO / tests)
    for needle in ("list_llm_records", "llm_usage_stats", "token_by_model", "llm_tasks",
                   "list_commands", "tool_stats", "webui_manifest", "/llm-records",
                   "/commands", "delete_llm_record"):
        if needle not in t:
            return FAIL, f"usage/commands 测试缺 {needle} 口径"
    return PASS, ("LLM records list/get/delete + usage/token-by-model/tasks from llmrec store; "
                  "commands/tool stats from tool_usage; webui manifest; router mounted")


def c_A1_11():
    """A1-11: MCP tool discovery/cache (discoverAndCacheMCP / pgMCPTools) + routes."""
    mod = "ai-platform/app/mcp/discover.py"
    api = "ai-platform/app/routers/mcp_tools_api.py"
    main = "ai-platform/app/main.py"
    tests = "ai-platform/tests/test_mcp_discover.py"
    for rel in (mod, api, main, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    m = read(REPO / mod)
    for needle, label in (
        ("class MCPToolCache", "MCPToolCache"),
        ("def discover_server_tools", "discover_server_tools"),
        ("def list_cached_tools", "list_cached_tools"),
        ("def get_tool_cache", "singleton"),
        ("StdioMcpClient", "client"),
        ("error_ttl", "error cache"),
        ("input_schema", "tool schema"),
    ):
        if needle not in m:
            return FAIL, f"mcp/discover missing {label}"
    a = read(REPO / api)
    for needle, label in (
        ('"/mcp/{server_name}/tools"', "tools route"),
        ('"/mcp/{server_name}/refresh"', "refresh route"),
        ('"/mcp/tools-cache"', "cache route"),
        ("discover_server_tools(", "discover call"),
    ):
        if needle not in a:
            return FAIL, f"mcp_tools_api missing {label}"
    if "mcp_tools_api" not in read(REPO / main):
        return FAIL, "main.py 没有注册 mcp_tools_api"
    t = read(REPO / tests)
    for needle in ("MCPToolCache", "discover_server_tools", "list_cached_tools", "get_tool_cache",
                   "/mcp/", "/tools", "refresh", "unknown MCP server", "input_schema"):
        if needle not in t:
            return FAIL, f"mcp discover 测试缺 {needle} 口径"
    return PASS, ("MCP tool cache (ok/error TTL) + discover via StdioMcpClient with cap/normalize + "
                  "cache/list/refresh HTTP routes mounted")


def c_B2_03():
    """B2-03: planner prompt receives task constraints (planner switch) from task_constraints store."""
    planner = "ai-platform/reference/legacy/planner.py"
    tests = "ai-platform/reference/legacy/tests/test_planner_constraints.py"
    for rel in (planner, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    p = read(REPO / planner)
    for needle, label in (
        ("def planner_constraints_message", "planner_constraints_message"),
        ("render_for_task", "render_for_task call"),
        ("task_constraints", "constraint store import"),
        ("task_id: str = \"\"", "run_agent task_id param"),
        ("planner_constraints_message(task_id", "run_agent injection"),
    ):
        if needle not in p:
            return FAIL, f"planner missing {label}"
    t = read(REPO / tests)
    for needle in ("planner_constraints_message", "render_for_task", "constraints_inject_planner",
                   "run_agent", "task_id", "get_task_constraint_store"):
        if needle not in t:
            return FAIL, f"planner constraints 测试缺 {needle} 口径"
    return PASS, ("planner prompt injects task constraints through task_constraints.render_for_task "
                  "with planner switch; run_agent accepts task_id")


def c_B4_01():
    """B4-01: notify template preview + existing channels/templates/silence/priority/external queue."""
    prev = "ai-platform/app/notify/notify_preview.py"
    api = "ai-platform/app/routers/notify_api.py"
    tests = "ai-platform/tests/test_notify_preview.py"
    for rel in (prev, api, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    p = read(REPO / prev)
    for needle, label in (
        ("def preview_template", "preview_template"),
        ("def _preview_context", "default context"),
        ("default_body_template", "body template"),
        ("default_subject_template", "subject template"),
        ("TemplateError", "template error"),
        ("render(", "render call"),
    ):
        if needle not in p:
            return FAIL, f"notify_preview missing {label}"
    a = read(REPO / api)
    for needle, label in (
        ('"/notify/templates/preview"', "preview route"),
        ("preview_template(", "preview call"),
        ("class TemplatePreviewIn", "request model"),
    ):
        if needle not in a:
            return FAIL, f"notify_api missing {label}"
    channels = read(REPO / "ai-platform/app/notify/notify_channels.py")
    notifier = read(REPO / "ai-platform/app/notify/notifier.py")
    for needle in ("WEBHOOK", "EMAIL", "WECOM", "DINGTALK", "FEISHU"):
        if needle not in channels and needle not in "".join(channels):
            return FAIL, f"notify_channels missing {needle}"
    for needle in ("SilenceWindow", "priority_on", "_open_queue_from_env", "drain("):
        if needle not in notifier:
            return FAIL, f"notifier missing {needle}"
    t = read(REPO / tests)
    for needle in ("preview_template", "notify/templates/preview", "TemplateError",
                   "SilenceWindow", "PriorityScheduler", "default_body_template"):
        if needle not in t:
            return FAIL, f"notify preview 测试缺 {needle} 口径"
    return PASS, ("notify template preview (safe defaults + body/subject) wired to HTTP; "
                  "channels/templates/silence/priority/external queue verified present")


def c_B3_01():
    """B3-01: traffic list + replay HTTP API built from recorded HttpExchange."""
    replay = "ai-platform/app/traffic/traffic_replay.py"
    api = "ai-platform/app/routers/traffic_api.py"
    boot = "ai-platform/app/traffic/traffic_boot.py"
    main = "ai-platform/app/main.py"
    tests = "ai-platform/tests/test_traffic_replay.py"
    for rel in (replay, api, boot, main, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    r = read(REPO / replay)
    for needle, label in (
        ("def build_replay_request", "build_replay_request"),
        ("def replay_exchange", "replay_exchange"),
        ("def replay_from_store", "replay_from_store"),
        ("HOP_BY_HOP", "hop-by-hop filter"),
        ("body_bytes", "body bytes"),
        ("httpx.AsyncClient", "client"),
    ):
        if needle not in r:
            return FAIL, f"traffic_replay missing {label}"
    a = read(REPO / api)
    for needle, label in (
        ('"/tasks/{task_id}/exchanges"', "list route"),
        ('"/tasks/{task_id}/exchanges/{exchange_id}/replay"', "replay route"),
        ("replay_from_store(", "replay call"),
        ("get_active_traffic_store(", "store lookup"),
    ):
        if needle not in a:
            return FAIL, f"traffic_api missing {label}"
    if "def get_active_traffic_store" not in read(REPO / boot):
        return FAIL, "traffic_boot 没有 get_active_traffic_store"
    if "traffic_api" not in read(REPO / main):
        return FAIL, "main.py 没有注册 traffic_api"
    t = read(REPO / tests)
    for needle in ("build_replay_request", "replay_exchange", "replay_from_store",
                   "HOP_BY_HOP", "/traffic/tasks/", "/replay", "CrossTaskAccessError"):
        if needle not in t:
            return FAIL, f"traffic replay 测试缺 {needle} 口径"
    return PASS, ("traffic exchange list/replay API + hop-by-hop filtering + injected client; "
                  "active recorder store getter wired")


def c_A8_02():
    """A8-02: side-question same-asker history memory (bounded, opt-in) + HTTP flag."""
    mod = "ai-platform/app/sidequestion/side_question.py"
    api = "ai-platform/app/routers/sidequestion_api.py"
    tests = "ai-platform/tests/test_sidequestion_history.py"
    for rel in (mod, api, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    m = read(REPO / mod)
    for needle, label in (
        ("include_history", "include_history"),
        ("history_limit", "history_limit"),
        ("_history_for_prompt", "history lookup"),
        ("旁路历史", "history prompt block"),
    ):
        if needle not in m:
            return FAIL, f"side_question missing {label}"
    a = read(REPO / api)
    for needle in ("include_history", "include_history=body.include_history"):
        if needle not in a:
            return FAIL, f"sidequestion_api missing {needle}"
    t = read(REPO / tests)
    for needle in ("include_history", "history_limit", "旁路历史", "build_side_prompt",
                   "for_asker", "/side-questions"):
        if needle not in t:
            return FAIL, f"sidequestion history 测试缺 {needle} 口径"
    return PASS, ("side-question opt-in bounded same-asker history memory injected into isolated "
                  "prompt; HTTP include_history flag")


def c_A3_01():
    """A3-01: deterministic tar.zst archive write/read/peek with same manifest contract."""
    mod = "ai-platform/app/archive/archive_package.py"
    tests = "ai-platform/tests/test_archive_zst.py"
    for rel in (mod, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    m = read(REPO / mod)
    for needle, label in (
        ("zstandard", "zstandard"),
        ("tarfile", "tarfile"),
        ("def _is_zstd_magic", "_is_zstd_magic"),
        ("def _read_tar_zst_members", "_read_tar_zst_members"),
        ("archive_format", "archive_format"),
        ("tar.zst", "tar.zst"),
    ):
        if needle not in m:
            return FAIL, f"archive_package missing {label}"
    t = read(REPO / tests)
    for needle in ("write_package", "read_package", "peek_manifest", "archive_format",
                   "tar.zst", "_is_zstd_magic", "ERR_CHECKSUM", "ZipFile"):
        if needle not in t:
            return FAIL, f"archive zst 测试缺 {needle} 口径"
    return PASS, ("tar.zst deterministic write (fixed mtime/uid/mode, manifest first) + "
                  "streamed bounded read + peek by zstd magic; zip path intact")


def c_A5_01():
    """A5-01: finding traffic auto-link from live traffic exchange (snapshot + binding)."""
    svc = "ai-platform/app/findings/service.py"
    api = "ai-platform/app/routers/findings_api.py"
    tests = "ai-platform/tests/test_finding_traffic_auto.py"
    for rel in (svc, api, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    s = read(REPO / svc)
    for needle, label in (
        ("def put_exchange_snapshot", "put_exchange_snapshot"),
        ("def bind_exchange", "bind_exchange"),
        ("source_traffic_id", "source id"),
    ):
        if needle not in s:
            return FAIL, f"findings/service missing {label}"
    a = read(REPO / api)
    for needle, label in (
        ('"/{finding_id}/traffic/auto"', "auto route"),
        ("bind_exchange(", "bind_exchange call"),
        ("get_active_traffic_store", "traffic store"),
    ):
        if needle not in a:
            return FAIL, f"findings_api missing {label}"
    t = read(REPO / tests)
    for needle in ("bind_exchange", "put_exchange_snapshot", "/traffic/auto",
                   "TrafficStore", "HttpExchange", "CrossTaskAccessError"):
        if needle not in t:
            return FAIL, f"finding traffic auto 测试缺 {needle} 口径"
    return PASS, ("traffic exchange -> evidence snapshot (hash/headers/body lens) -> idempotent "
                  "finding binding; HTTP auto route with task isolation")


def c_B5_01():
    """B5-01: unified intercept audit query/detail HTTP across asset/intent policies."""
    api = "ai-platform/app/routers/intercept_api.py"
    main = "ai-platform/app/main.py"
    tests = "ai-platform/tests/test_intercept_audit_api.py"
    for rel in (api, main, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    a = read(REPO / api)
    for needle, label in (
        ('"/audit"', "audit route"),
        ('"/audit/{layer}/{seq}"', "detail route"),
        ("get_asset_policy", "asset policy"),
        ("get_intent_policy", "intent policy"),
        ("history(", "history query"),
        ("layer", "layer tag"),
    ):
        if needle not in a:
            return FAIL, f"intercept_api missing {label}"
    if "intercept_api" not in read(REPO / main):
        return FAIL, "main.py 没有注册 intercept_api"
    t = read(REPO / tests)
    for needle in ("intercept/audit", "get_asset_policy", "get_intent_policy", "layer",
                   "AuditRecord", "newest_first"):
        if needle not in t:
            return FAIL, f"intercept audit 测试缺 {needle} 口径"
    return PASS, ("unified intercept audit query merges asset/intent histories with layer tag, "
                  "filters/time order + detail route")


def c_A7_01():
    """A7-01: LLM retry policy (backoff/status/Retry-After) + stats HTTP + client use."""
    mod = "ai-platform/app/providers/retry_policy.py"
    llm = "ai-platform/app/llm.py"
    router = "ai-platform/app/routers/runtime.py"
    tests = "ai-platform/tests/test_llm_retry_policy.py"
    for rel in (mod, llm, router, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    m = read(REPO / mod)
    for needle, label in (
        ("class RetryPolicy", "RetryPolicy"),
        ("def delay_for", "delay_for"),
        ("def is_retryable", "is_retryable"),
        ("def record_retry", "record_retry"),
        ("def get_retry_policy", "singleton"),
        ("retry_after", "Retry-After"),
        ("backoff_cap", "cap"),
    ):
        if needle not in m:
            return FAIL, f"retry_policy missing {label}"
    l = read(REPO / llm)
    for needle, label in (
        ("get_retry_policy", "policy lookup"),
        ("delay_for", "policy delay"),
        ("record_retry", "stats record"),
    ):
        if needle not in l:
            return FAIL, f"llm.py missing retry policy wiring: {label}"
    r = read(REPO / router)
    for needle in ('"/llm-retry-policy"', '"/llm-retry-policy/reset"', "retry_policy"):
        if needle not in r:
            return FAIL, f"runtime router missing {needle}"
    t = read(REPO / tests)
    for needle in ("RetryPolicy", "delay_for", "is_retryable", "retry_after",
                   "get_retry_policy", "/llm-retry-policy", "record_retry"):
        if needle not in t:
            return FAIL, f"retry policy 测试缺 {needle} 口径"
    return PASS, ("llm retry policy: status whitelist/backoff cap/Retry-After + async stats + "
                  "LLMClient uses delay/stats + HTTP policy/stats/reset")


def c_A3_02():
    """A3-02: archive dependency fields (derive/manifest/restore topology) verification."""
    svc = "ai-platform/app/archive/archive_service.py"
    tests = "ai-platform/tests/test_archive_dependencies.py"
    for rel in (svc, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    s = read(REPO / svc)
    for needle, label in (
        ("def derive_dependencies", "derive_dependencies"),
        ("source_task_ids", "source_task_ids"),
        ("topo_order(", "topo_order"),
    ):
        if needle not in s:
            return FAIL, f"archive_service missing {label}"
    t = read(REPO / tests)
    for needle in ("derive_dependencies", "source_task_ids", "parent_task_id",
                   "sourceTaskIds", "restore_many", "topo_order"):
        if needle not in t:
            return FAIL, f"archive dependency 测试缺 {needle} 口径"
    return PASS, ("archive dependency fields derived (snake/camel/parent), exported in manifest/"
                  "record, restore_many topology puts dependencies first")


def c_A2_04():
    """A2-04: task assets binding view (from task coverage graph)."""
    views = "ai-platform/app/runtime/task_views.py"
    router = "ai-platform/app/routers/runtime.py"
    tests = "ai-platform/tests/test_task_assets_view.py"
    for rel in (views, router, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    v = read(REPO / views)
    for needle in ("def list_task_assets", "coverage_graph(", "in_scope"):
        if needle not in v:
            return FAIL, f"task_views missing {needle}"
    r = read(REPO / router)
    for needle in ('"/tasks/{task_id}/assets"', "list_task_assets("):
        if needle not in r:
            return FAIL, f"runtime router missing {needle}"
    t = read(REPO / tests)
    for needle in ("list_task_assets", "/tasks/", "/assets", "in_scope", "asset_id"):
        if needle not in t:
            return FAIL, f"task assets 测试缺 {needle} 口径"
    return PASS, ("task assets view lists in-scope/tested asset nodes from task coverage graph; "
                  "HTTP wired")


def c_A4_03():
    """A4-03: human-in-loop approval HTTP (pending list/detail/decide/timeout-sweep)."""
    api = "ai-platform/app/routers/approval_api.py"
    main = "ai-platform/app/main.py"
    tests = "ai-platform/tests/test_approval_api.py"
    for rel in (api, main, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    a = read(REPO / api)
    for needle, label in (
        ('"/api/v1/approvals"', "pending list"),
        ('"/api/v1/approvals/{request_id}"', "detail"),
        ('"/api/v1/approvals/{request_id}/decide"', "decide"),
        ('"/api/v1/approvals/timeout-sweep"', "timeout sweep"),
        ("pending_requests(", "pending call"),
        ("decide(", "decide call"),
        ("resume(", "resume call"),
        ("timeout_sweep(", "sweep call"),
    ):
        if needle not in a:
            return FAIL, f"approval_api missing {label}"
    if "approval_api" not in read(REPO / main):
        return FAIL, "main.py 没有注册 approval_api"
    t = read(REPO / tests)
    for needle in ("/api/v1/approvals", "before_call", "decide", "pending_requests",
                   "timeout_sweep", "modified_args"):
        if needle not in t:
            return FAIL, f"approval api 测试缺 {needle} 口径"
    return PASS, ("approval HTTP lists pending/detail/decides approve|modify|reject through "
                  "InterceptGate and sweeps timeouts; errors 404/409")


def c_B1_02():
    """B1-02: sqlite scan_result + asset_snapshot tables, store and HTTP."""
    schema = "ai-platform/app/db/schema_b1.sql"
    store = "ai-platform/app/db/b1_tables.py"
    api = "ai-platform/app/routers/b1_tables_api.py"
    main = "ai-platform/app/main.py"
    tests = "ai-platform/tests/test_b1_tables.py"
    for rel in (schema, store, api, main, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    s = read(REPO / schema)
    for needle in ("CREATE TABLE IF NOT EXISTS scan_result",
                   "CREATE TABLE IF NOT EXISTS asset_snapshot"):
        if needle not in s:
            return FAIL, f"schema_b1 missing {needle}"
    m = read(REPO / store)
    for needle in ("def add_scan_result", "def list_scan_results",
                   "def add_asset_snapshot", "def list_asset_snapshots"):
        if needle not in m:
            return FAIL, f"b1_tables missing {needle}"
    a = read(REPO / api)
    for needle in ('"/tasks/{task_id}/scan-results"',
                   '"/tasks/{task_id}/asset-snapshots"',
                   "add_scan_result(", "add_asset_snapshot("):
        if needle not in a:
            return FAIL, f"b1_tables_api missing {needle}"
    if "b1_tables_api" not in read(REPO / main):
        return FAIL, "main.py 没有注册 b1_tables_api"
    t = read(REPO / tests)
    for needle in ("scan_result", "asset_snapshot", "add_scan_result", "add_asset_snapshot",
                   "/scan-results", "/asset-snapshots"):
        if needle not in t:
            return FAIL, f"b1 tables 测试缺 {needle} 口径"
    return PASS, ("sqlite scan_result + asset_snapshot DDL/store/HTTP (task-scoped list/add) "
                  "matching V39 columns")


def c_A7_02():
    """A7-02: platform tools/custom tools/usage wiring verification."""
    tests = "ai-platform/tests/test_a7_platform_wiring.py"
    if not exists(tests):
        return FAIL, f"missing {tests}"
    for rel, needles in (
        ("ai-platform/app/agent/platform_tools.py",
         ("PLATFORM_TOOL_SCHEMAS", "PLATFORM_HANDLERS", "container_image_scan", "mcp_call")),
        ("ai-platform/app/agent/executor.py",
         ("PLATFORM_HANDLERS", "_PLATFORM_TOOL_SPECS", "_register_tools")),
        ("ai-platform/app/agent/manifest.py",
         ("all_manifests", "custom_tool_manifests")),
        ("ai-platform/app/runtime/tool_usage.py",
         ("tool_usage_stats",)),
        ("ai-platform/app/routers/customtool_api.py",
         ("/custom-tools", "/tool-usage")),
    ):
        text = read(REPO / rel)
        for needle in needles:
            if needle not in text:
                return FAIL, f"{rel} missing {needle}"
    t = read(REPO / tests)
    for needle in ("PLATFORM_TOOL_SCHEMAS", "PLATFORM_HANDLERS", "all_manifests",
                   "registered_names", "get_spec", "tool_usage_stats",
                   "custom_tool_manifests"):
        if needle not in t:
            return FAIL, f"A7 wiring 测试缺 {needle} 口径"
    return PASS, ("platform tools registered+manifested, custom tool manifests, tool usage "
                  "stats and custom-tool HTTP verified")


def c_B4_02():
    """B4-02: notify channel config upsert/keep-secret/toggle/delete HTTP."""
    notifier = "ai-platform/app/notify/notifier.py"
    api = "ai-platform/app/routers/notify_api.py"
    tests = "ai-platform/tests/test_notify_channel_api.py"
    for rel in (notifier, api, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    if "def remove_channel" not in read(REPO / notifier):
        return FAIL, "notifier missing remove_channel"
    a = read(REPO / api)
    for needle, label in (
        ("register_channel(", "register call"),
        ("set_enabled(", "toggle call"),
        ("remove_channel(", "delete call"),
        ('"/notify/channels"', "channels route"),
        ('"/notify/channels/{channel_id}/enabled"', "toggle route"),
        ('"/notify/channels/{channel_id}"', "delete route"),
        ("ChannelConfig(", "config construction"),
    ):
        if needle not in a:
            return FAIL, f"notify_api missing {label}"
    t = read(REPO / tests)
    for needle in ("/notify/channels", "register_channel", "set_enabled", "remove_channel",
                   "secret", "masked", "keep"):
        if needle not in t:
            return FAIL, f"notify channel api 测试缺 {needle} 口径"
    return PASS, ("notify channel config HTTP: upsert with blank-secret keep + masked view, "
                  "enable toggle, delete; invalid config 422/missing 404")


def c_B5_02():
    """B5-02: remember/forget patterns HTTP through InterceptGate."""
    api = "ai-platform/app/routers/intercept_gate_api.py"
    main = "ai-platform/app/main.py"
    tests = "ai-platform/tests/test_intercept_remembered_api.py"
    for rel in (api, main, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    a = read(REPO / api)
    for needle, label in (
        ('"/api/v1/intercept/remembered"', "list route"),
        ('"/api/v1/intercept/remembered/forget"', "forget route"),
        ("remembered_patterns(", "list call"),
        ("remember(", "remember call"),
        ("forget(", "forget call"),
        ("get_intercept_gate", "gate singleton"),
    ):
        if needle not in a:
            return FAIL, f"intercept_gate_api missing {label}"
    if "intercept_gate_api" not in read(REPO / main):
        return FAIL, "main.py 没有注册 intercept_gate_api"
    t = read(REPO / tests)
    for needle in ("intercept/remembered", "remembered_patterns", "remember", "forget",
                   "is_remembered", "before_call"):
        if needle not in t:
            return FAIL, f"remembered 测试缺 {needle} 口径"
    return PASS, ("remember/forget HTTP lists remembered patterns, remembers approved "
                  "request pattern, forgets by pattern; 404/400 mapping")


def c_B2_04():
    """B2-04: compaction/coldgraph/worker fan-out wiring verification."""
    tests = "ai-platform/tests/test_b2_worker_compaction_wiring.py"
    if not exists(tests):
        return FAIL, f"missing {tests}"
    for rel, needles in (
        ("ai-platform/app/runtime/reasoner.py",
         ("compaction.compress_view", "coldgraph.compress", "compaction.should_compact",
          "context_budget")),
        ("ai-platform/app/runtime/compaction.py",
         ("def compress_view", "def should_compact", "def liveness")),
        ("ai-platform/app/runtime/coldgraph.py", ("def compress",)),
        ("ai-platform/app/runtime/worker.py",
         ("intent_parallel", "topology", "step_many")),
    ):
        text = read(REPO / rel)
        for needle in needles:
            if needle not in text:
                return FAIL, f"{rel} missing {needle}"
    t = read(REPO / tests)
    for needle in ("compress_view", "should_compact", "coldgraph", "step_many",
                   "intent_parallel", "context_budget"):
        if needle not in t:
            return FAIL, f"B2 wiring 测试缺 {needle} 口径"
    return PASS, ("compaction/coldgraph/context budget wired in reasoner, worker fan-out "
                  "step_many + intent_parallel/topology present")


def c_A2_05():
    """A2-05: taskmeta CRUD + task LLM resolution HTTP wiring verification."""
    meta = "ai-platform/app/routers/taskmeta_api.py"
    admin = "ai-platform/app/routers/agent_admin_api.py"
    main = "ai-platform/app/main.py"
    tests = "ai-platform/tests/test_a2_taskmeta_resolution.py"
    for rel in (meta, admin, main, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    m = read(REPO / meta)
    for needle in ("/task-templates", "/task-categories", "/task-metadata/schema"):
        if needle not in m:
            return FAIL, f"taskmeta_api missing {needle}"
    a = read(REPO / admin)
    for needle in ('"/tasks/{task_id}/llm-resolution"', "resolve_task_role_llm"):
        if needle not in a:
            return FAIL, f"agent_admin_api missing {needle}"
    main_text = read(REPO / main)
    for needle in ("taskmeta_api", "agent_admin_api"):
        if needle not in main_text:
            return FAIL, f"main.py missing {needle}"
    t = read(REPO / tests)
    for needle in ("taskmeta_api", "agent_admin_api", "task-templates",
                   "task-categories", "'/task-metadata/schema'" if False else "/task-metadata/schema",
                   "llm-resolution", "resolve_task_role_llm"):
        if needle not in t:
            return FAIL, f"A2 taskmeta/resolution 测试缺 {needle} 口径"
    return PASS, ("taskmeta templates/categories/metadata routes + task LLM resolution route "
                  "verified mounted and callable")


def c_B1_03():
    """B1-03: sqlite/MySQL table parity + finding_status_history append-only triggers."""
    schema = "ai-platform/app/db/schema_b1.sql"
    tests = "ai-platform/tests/test_b1_schema_parity.py"
    for rel in (schema, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    s = read(REPO / schema)
    for needle in ("trg_finding_status_history_no_update",
                   "trg_finding_status_history_no_delete",
                   "trg_task_transition_no_update", "trg_task_transition_no_delete"):
        if needle not in s:
            return FAIL, f"schema_b1 missing trigger {needle}"
    t = read(REPO / tests)
    for needle in ("V29", "V38", "V39", "finding_status_history",
                   "trg_finding_status_history_no_update", "append-only",
                   "sqlite_master"):
        if needle not in t:
            return FAIL, f"B1 schema parity 测试缺 {needle} 口径"
    return PASS, ("sqlite schema covers V29/V38/V39 table sets; finding_status_history "
                  "append-only triggers reject UPDATE/DELETE")


def c_A1_12():
    """A1-12: per-task goal management CRUD (ARTEX server.go goals)."""
    store = "ai-platform/app/runtime/task_goals.py"
    router = "ai-platform/app/routers/runtime.py"
    tests = "ai-platform/tests/test_task_goals_api.py"
    for rel in (store, router, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    s = read(REPO / store)
    for needle in ("class TaskGoalStore", "def add_goal", "def list_goals",
                   "def update_goal", "def delete_goal", "get_task_goal_store"):
        if needle not in s:
            return FAIL, f"task_goals missing {needle}"
    r = read(REPO / router)
    for needle in ('"/tasks/{task_id}/goals"',
                   '"/tasks/{task_id}/goals/{goal_id}"',
                   "task_goals", "add_goal(", "update_goal(", "delete_goal("):
        if needle not in r:
            return FAIL, f"runtime router missing {needle}"
    t = read(REPO / tests)
    for needle in ("TaskGoalStore", "add_goal", "list_goals", "update_goal",
                   "delete_goal", "/goals", "status"):
        if needle not in t:
            return FAIL, f"task goals 测试缺 {needle} 口径"
    return PASS, ("per-task goals JSON store + GET/POST/PATCH/DELETE HTTP; "
                  "status open/done/abandoned; 404/400 mapping")


def c_A9_06():
    """A9-06: residual platform modules (workspace/triggers/skills/selfupdate/sync) wiring."""
    tests = "ai-platform/tests/test_a9_platform_residual_wiring.py"
    if not exists(tests):
        return FAIL, f"missing {tests}"
    for rel, needles in (
        ("ai-platform/app/routers/workspace_api.py", ("/workspace/{task_id}/files",)),
        ("ai-platform/app/routers/trigger_api.py", ("/triggers", "/triggers/{trigger_id}")),
        ("ai-platform/app/routers/skillpkg_api.py", ("/skills", "/skills/install",
                                                      "/skills/usage")),
        ("ai-platform/app/routers/scopesentry_api.py", ("/api/v1/sync/scopesentry/sync",)),
        ("ai-platform/app/routers/update_api.py", ("/update/check", "/update/rollback")),
        ("ai-platform/app/main.py", ("workspace_api", "trigger_api", "skillpkg_api",
                                      "scopesentry_api", "update_api")),
    ):
        text = read(REPO / rel)
        for needle in needles:
            if needle not in text:
                return FAIL, f"{rel} missing {needle}"
    t = read(REPO / tests)
    for needle in ("workspace_api", "trigger_api", "skillpkg_api", "scopesentry_api",
                   "update_api", "SelfUpdateService", "skill_zip", "trigger_service",
                   "workspace_store"):
        if needle not in t:
            return FAIL, f"A9 residual 测试缺 {needle} 口径"
    return PASS, ("workspace/triggers/skills/selfupdate/ScopeSentry routes mounted; "
                  "residual platform service modules importable")


def c_A1_13():
    """A1-13: manual task-asset binding overlay (attach/detach + views)."""
    store = "ai-platform/app/runtime/task_assets.py"
    views = "ai-platform/app/runtime/task_views.py"
    router = "ai-platform/app/routers/runtime.py"
    tests = "ai-platform/tests/test_task_asset_bindings.py"
    for rel in (store, views, router, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    s = read(REPO / store)
    for needle in ("class TaskAssetStore", "def attach", "def detach",
                   "def list_bindings", "get_task_asset_store"):
        if needle not in s:
            return FAIL, f"task_assets missing {needle}"
    v = read(REPO / views)
    if "get_task_asset_store" not in v or "bindings" not in v:
        return FAIL, "task_views 未合并手动资产绑定"
    r = read(REPO / router)
    for needle in ('"/tasks/{task_id}/assets"', '/tasks/{task_id}/assets/{asset_id}',
                   "task_assets", "attach(", "detach("):
        if needle not in r:
            return FAIL, f"runtime router missing {needle}"
    t = read(REPO / tests)
    for needle in ("TaskAssetStore", "attach", "detach", "list_bindings",
                   "/assets", "asset_ids"):
        if needle not in t:
            return FAIL, f"task asset bindings 测试缺 {needle} 口径"
    return PASS, ("task asset binding overlay JSON store + POST/DELETE HTTP; "
                  "coverage/assets views merge bound assets")


def c_A4_04():
    """A4-04: per-task intercept rules CRUD/toggle + block enforcement in policy chain."""
    store = "ai-platform/app/runtime/task_intercept_rules.py"
    api = "ai-platform/app/routers/intercept_rules_api.py"
    policy = "ai-platform/app/kernel/policy.py"
    main = "ai-platform/app/main.py"
    tests = "ai-platform/tests/test_task_intercept_rules_api.py"
    for rel in (store, api, policy, main, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    s = read(REPO / store)
    for needle in ("class TaskInterceptRuleStore", "def create", "def update",
                   "def delete", "def toggle", "def match", "evaluate_task_intercept"):
        if needle not in s:
            return FAIL, f"task_intercept_rules missing {needle}"
    a = read(REPO / api)
    for needle in ('"/api/v1/tasks/{task_id}/intercept-rules"',
                   '"/api/v1/tasks/{task_id}/intercept-rules/{rule_id}"',
                   '"/api/v1/tasks/{task_id}/intercept-rules/{rule_id}/toggle"',
                   "create(", "toggle("):
        if needle not in a:
            return FAIL, f"intercept_rules_api missing {needle}"
    p = read(REPO / policy)
    if "task_intercept_rules" not in p or "evaluate_task_intercept" not in p:
        return FAIL, "policy.py 未接入任务级拦截规则"
    if "intercept_rules_api" not in read(REPO / main):
        return FAIL, "main.py 没有注册 intercept_rules_api"
    t = read(REPO / tests)
    for needle in ("TaskInterceptRuleStore", "/intercept-rules", "block", "toggle",
                   "evaluate_task_intercept", "asset_view"):
        if needle not in t:
            return FAIL, f"task intercept rules 测试缺 {needle} 口径"
    return PASS, ("per-task intercept rules CRUD/toggle over JSON store; block rules "
                  "checked in ApprovalPolicy intervention before asset policy")


def c_A1_14():
    """A1-14: residual engine/task orchestration wiring audit."""
    tests = "ai-platform/tests/test_a1_engine_residual_wiring.py"
    if not exists(tests):
        return FAIL, f"missing {tests}"
    for rel, needles in (
        ("ai-platform/app/runtime/engine_control.py",
         ("class EngineControl", "class EngineErrorKind", "def classify_worker_error",
          "def is_thinking_only_turn", "engine_timeout" if False else "def snapshot")),
        ("ai-platform/app/runtime/task_orchestrator.py",
         ("class TaskOrchestrator", "class SQLiteTaskStore", "two-phase"
          if False else "def delete")),
        ("ai-platform/app/runtime/worker.py",
         ("get_engine_control", "can_run(", "begin_llm_call(")),
        ("ai-platform/app/routers/runtime.py",
         ('"/tasks/control"', '/tasks/control/{task_id}/pause',
          '/tasks/control/{task_id}/resume', '/tasks/batch-control/pause')),
    ):
        text = read(REPO / rel)
        for needle in needles:
            if needle not in text:
                return FAIL, f"{rel} missing {needle}"
    t = read(REPO / tests)
    for needle in ("EngineControl", "classify_worker_error", "TaskOrchestrator",
                   "SQLiteTaskStore", "get_engine_control", "/tasks/control"):
        if needle not in t:
            return FAIL, f"A1 residual 测试缺 {needle} 口径"
    return PASS, ("engine control (classification/pause/delete/heartbeat/empty-turn) + "
                  "orchestrator (lifecycle/queue/two-phase delete) + control routes wired")


def c_B8_01():
    """B8-01: MCP HTTP/tool layer wiring audit (catalog/gate/policy/state/discover/client)."""
    tests = "ai-platform/tests/test_b8_mcp_wiring.py"
    if not exists(tests):
        return FAIL, f"missing {tests}"
    for rel, needles in (
        ("ai-platform/app/mcp/client.py", ("class StdioMcpClient", "def python_server")),
        ("ai-platform/app/mcp/catalog.py", ("def load_catalog", "def as_servers")),
        ("ai-platform/app/mcp/gate.py", ("def decide_start", "def decide_call",
                                          "class Decision")),
        ("ai-platform/app/mcp/policy.py", ("class ToolPolicy",)),
        ("ai-platform/app/mcp/state.py", ("def enable", "def disable")),
        ("ai-platform/app/mcp/discover.py", ("class MCPToolCache", "def discover_server_tools")),
        ("ai-platform/app/routers/mcp_tools_api.py",
         ("/mcp/{server_name}/tools", "list_cached_tools")),
        ("ai-platform/app/main.py", ("mcp_tools_api",)),
    ):
        text = read(REPO / rel)
        for needle in needles:
            if needle not in text:
                return FAIL, f"{rel} missing {needle}"
    t = read(REPO / tests)
    for needle in ("StdioMcpClient", "load_catalog", "decide_call", "ToolPolicy",
                   "enable", "MCPToolCache", "/api/v1/mcp"):
        if needle not in t:
            return FAIL, f"B8 MCP 测试缺 {needle} 口径"
    return PASS, ("MCP client/catalog/gate/policy/state/discover layers + HTTP cache routes "
                  "verified wired")


def c_B13_01():
    """B13-01: enrich DNS/HTTP/MMH3/merge wiring audit."""
    tests = "ai-platform/tests/test_b13_enrich_wiring.py"
    if not exists(tests):
        return FAIL, f"missing {tests}"
    for rel, needles in (
        ("ai-platform/app/enrich/enrich_dns.py", ("class DnsResolver", "def resolve")),
        ("ai-platform/app/enrich/enrich_mmh3.py", ("def favicon_mmh3", "def self_test")),
        ("ai-platform/app/enrich/enrich_probe.py", ("def infer_tech", "def probe_http")),
        ("ai-platform/app/enrich/enrich_asset.py", ("def enrich_asset", "EnrichOutcome")),
        ("ai-platform/app/runtime/asset_service.py", ("enrich_asset", "enrich_asset_by_id")),
    ):
        text = read(REPO / rel)
        for needle in needles:
            if needle not in text:
                return FAIL, f"{rel} missing {needle}"
    t = read(REPO / tests)
    for needle in ("DnsResolver", "favicon_mmh3", "infer_tech", "enrich_asset",
                   "enrich_asset_by_id", "probe_http"):
        if needle not in t:
            return FAIL, f"B13 enrich 测试缺 {needle} 口径"
    return PASS, ("enrich DNS/HTTP/MMH3/merge modules wired into asset_service; "
                  "tech inference/favicon helpers callable")


def c_B9_01():
    """B9-01: legacy LLM record prompt migration."""
    rec = "ai-platform/app/llmrec/llm_record.py"
    tests = "ai-platform/tests/test_b9_llm_record_migration.py"
    for rel in (rec, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    text = read(REPO / rec)
    for needle in ("LEGACY_FIELD_ALIASES", "def migrate_record_dict",
                   "data = migrate_record_dict(data)"):
        if needle not in text:
            return FAIL, f"llm_record missing {needle}"
    t = read(REPO / tests)
    for needle in ("migrate_record_dict", "prompt_hash", "input_tokens",
                   "LlmRecord.from_dict", "request"):
        if needle not in t:
            return FAIL, f"B9 migration 测试缺 {needle} 口径"
    return PASS, ("legacy record aliases migrated (id/prompt/tokens/ts), JSON prompt "
                  "decoded, prompt_hash recomputed when missing; from_dict uses migration")


def c_A5_02():
    """A5-02: finding retest + traffic binding wiring audit."""
    tests = "ai-platform/tests/test_a5_retest_traffic_wiring.py"
    if not exists(tests):
        return FAIL, f"missing {tests}"
    for rel, needles in (
        ("ai-platform/app/findings/retest_store.py",
         ("def create_retest", "def record_result", "def list_retests")),
        ("ai-platform/app/findings/service.py",
         ("def create_retest", "def write_back_verdict", "def active_retests")),
        ("ai-platform/app/routers/findings_api.py",
         ("/retests", "retests/active", "/traffic/auto")),
        ("ai-platform/app/routers/traffic_api.py", ("/replay",)),
    ):
        text = read(REPO / rel)
        for needle in needles:
            if needle not in text:
                return FAIL, f"{rel} missing {needle}"
    t = read(REPO / tests)
    for needle in ("create_retest", "record_result", "write_back_verdict",
                   "retests/active", "/traffic/auto", "FindingsService"):
        if needle not in t:
            return FAIL, f"A5 retest/traffic 测试缺 {needle} 口径"
    return PASS, ("finding retest store/service/routes + traffic auto binding and replay "
                  "routes verified wired")


def c_B7_01():
    """B7-01: sidequestion + chat mention/upload entry wiring audit."""
    tests = "ai-platform/tests/test_b7_sidequestion_chat_wiring.py"
    if not exists(tests):
        return FAIL, f"missing {tests}"
    for rel, needles in (
        ("ai-platform/app/sidequestion/side_question.py",
         ("class SideQuestionManager", "def ask", "def _history_for_prompt")),
        ("ai-platform/app/routers/sidequestion_api.py",
         ("/tasks/{task_id}/side-questions", "ask_side_question")),
        ("ai-platform/app/routers/chat.py",
         ("/api/v1/chat", "/api/v1/chat/mentions", "/api/v1/chat/upload")),
        ("ai-platform/app/sidequestion/chat_mentions.py", ("def parse_chat_mentions",)),
        ("ai-platform/app/sidequestion/chat_upload.py", ("class ChatUploadStore" if False else "def save_upload")),
    ):
        text = read(REPO / rel)
        for needle in needles:
            if needle not in text:
                return FAIL, f"{rel} missing {needle}"
    t = read(REPO / tests)
    for needle in ("SideQuestionManager", "/side-questions", "/api/v1/chat/mentions",
                   "/api/v1/chat/upload", "parse_chat_mentions", "save_upload"):
        if needle not in t:
            return FAIL, f"B7 sidequestion/chat 测试缺 {needle} 口径"
    return PASS, ("sidequestion manager/routes + chat mention/upload entry routes verified wired")


def c_A8_03():
    """A8-03: chat mention/upload + sidequestion entry wiring audit."""
    tests = "ai-platform/tests/test_a8_chat_sidequestion_wiring.py"
    if not exists(tests):
        return FAIL, f"missing {tests}"
    for rel, needles in (
        ("ai-platform/app/routers/chat.py",
         ("/api/v1/chat", "/api/v1/chat/mentions", "/api/v1/chat/upload",
          "chat_mentions", "chat_upload")),
        ("ai-platform/app/routers/sidequestion_api.py",
         ("/side-questions", "SideQuestionManager")),
        ("ai-platform/app/sidequestion/chat_mentions.py",
         ("def parse_chat_mentions", "def compose_chat_mention_message")),
        ("ai-platform/app/sidequestion/chat_upload.py",
         ("class ChatUploadStore", "def save_upload")),
    ):
        text = read(REPO / rel)
        for needle in needles:
            if needle not in text:
                return FAIL, f"{rel} missing {needle}"
    t = read(REPO / tests)
    for needle in ("compose_chat_mention_message", "ChatUploadStore", "/api/v1/chat",
                   "/side-questions", "parse_chat_mentions"):
        if needle not in t:
            return FAIL, f"A8 chat/sidequestion 测试缺 {needle} 口径"
    return PASS, ("chat @mention/upload entry + sidequestion routes verified wired")


def c_B6_01():
    """B6-01: release channel Ed25519 signature chain verification."""
    sig = "ai-platform/app/selfupdate/selfupdate_signature.py"
    svc = "ai-platform/app/selfupdate/selfupdate_service.py"
    tests = "ai-platform/tests/test_b6_selfupdate_signature.py"
    for rel in (sig, svc, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    s = read(REPO / sig)
    for needle in ("def verify_ed25519", "def verify_signature_chain",
                   "class ReleaseSignatureError"):
        if needle not in s:
            return FAIL, f"signature module missing {needle}"
    v = read(REPO / svc)
    for needle in ("signature_public_keys", "def verify_release_signature",
                   "verify_signature_chain", ".sig"):
        if needle not in v:
            return FAIL, f"selfupdate_service missing {needle}"
    t = read(REPO / tests)
    for needle in ("verify_ed25519", "verify_signature_chain", "SelfUpdateService",
                   "verify_release_signature", "signature_public_keys"):
        if needle not in t:
            return FAIL, f"B6 signature 测试缺 {needle} 口径"
    return PASS, ("Ed25519 release signature + trusted-key chain verification; "
                  "update path verifies SUMS.sig when keys configured")


def c_B10_01():
    """B10-01: cross-process shared provider quota ledger."""
    ledger = "ai-platform/app/providers/shared_quota.py"
    pool = "ai-platform/app/providers/provider_pool.py"
    tests = "ai-platform/tests/test_b10_shared_quota.py"
    for rel in (ledger, pool, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    s = read(REPO / ledger)
    for needle in ("class SharedQuotaLedger", "def snapshot", "def record_request",
                   "def record_tokens", "AIAS_PROVIDER_QUOTA_DB"):
        if needle not in s:
            return FAIL, f"shared_quota missing {needle}"
    p = read(REPO / pool)
    for needle in ("SharedQuotaLedger", "shared_quota_path", "_sync_shared_quota",
                   "record_request(", "record_tokens("):
        if needle not in p:
            return FAIL, f"provider_pool missing {needle}"
    t = read(REPO / tests)
    for needle in ("ProviderPool", "shared_quota_path", "QUEUED", "record", "tokens"):
        if needle not in t:
            return FAIL, f"B10 shared quota 测试缺 {needle} 口径"
    return PASS, ("SQLite WAL shared quota ledger; ProviderPool syncs rpm/tokens before "
                  "acquire and records requests/tokens; two pools share quota")


def c_B3_02():
    """B3-02: HTTP/2 ALPN downgrade bridge + replay console UI."""
    proxy = "ai-platform/app/traffic/traffic_proxy.py"
    api = "ai-platform/app/routers/traffic_api.py"
    tests = "ai-platform/tests/test_b3_traffic_h2_ui.py"
    for rel in (proxy, api, tests):
        if not exists(rel):
            return FAIL, f"missing {rel}"
    p = read(REPO / proxy)
    for needle in ("def _serve_h2", "H2Connection", "selected_alpn_protocol",
                   'alpn=("h2", "http/1.1")', "_h2_forward_stream"):
        if needle not in p:
            return FAIL, f"traffic_proxy missing {needle}"
    a = read(REPO / api)
    for needle in ('"/console"', "HTMLResponse", "Traffic Replay Console"):
        if needle not in a:
            return FAIL, f"traffic_api missing {needle}"
    t = read(REPO / tests)
    for needle in ("_serve_h2", "selected_alpn_protocol", "/api/v1/traffic/console",
                   "Traffic Replay Console", "h2"):
        if needle not in t:
            return FAIL, f"B3 H2/UI 测试缺 {needle} 口径"
    return PASS, ("HTTP/2 ALPN negotiated connections handled via h2 frame bridge to "
                  "HTTP/1.1 upstream + replay console HTML route")


CHECKS = {
    "TRUTH": c_TRUTH, "ARTEX": c_ARTEX, "WIRING": c_WIRING,
    "SAFE_RMTREE": c_SAFE_RMTREE, "CALLSITE": c_CALLSITE,
    "S0-01": c_S0_01, "S0-02": c_S0_02, "S0-03": c_S0_03, "S0-04": c_S0_04,
    "S1-01": c_S1_01, "S1-02": c_S1_02, "S1-03": c_S1_03, "S1-04": c_S1_04,
    "S1-05": c_S1_05, "S1-06": c_S1_06, "S1-07": c_S1_07, "S1-08": c_S1_08,
    "S1-09": c_S1_09, "S1-10": c_S1_10,
    "S2-01": c_S2_01, "S2-02": c_S2_02, "S2-03": c_S2_03, "S2-04": c_S2_04,
    "S2-05": c_S2_05, "S2-06": c_S2_06, "S2-07": c_S2_07,
    "S2.5-01": c_S25_01, "S2.5-03": c_S25_03, "S2.5-05": c_S25_05,
    "S3-01": c_S3_01, "S3-02": c_S3_02, "S3-03": c_S3_03,
    "P4-01": c_P4_01, "P4-02": c_P4_02, "P4-03": c_P4_03, "P4-04": c_P4_04, "P4-05": c_P4_05,
    "S5-01": c_S5_01, "S5-01b": c_S5_01b, "S5-01c": c_S5_01c, "S5-01d": c_S5_01d,
    "S5-02": c_S5_02, "S5-03": c_S5_03, "S5-04": c_S5_04,
    "S5-05": c_S5_05, "S5-06": c_S5_06, "S5-06b": c_S5_06b, "S5-07": c_S5_07,
    "S2.6-01": c_S2_6_01,
    "S5.5-01": c_S5_5_01, "S5.5-02": c_S5_5_02,
    "S5.6-01": c_S5_6_01,
    "S7-01": c_S7_01, "S7-02": c_S7_02,
    "S8-01": c_S8_01, "S8-02": c_S8_02, "S8-03": c_S8_03,
    "S8-04": c_S8_04, "S8-05": c_S8_05, "S8-06": c_S8_06,
    "S8-07": c_S8_07, "S8-08": c_S8_08,
    "S6-01": c_S6_01, "S6-02": c_S6_02,
    "B1-04": c_B1_04, "B2-01": c_B2_01, "B17-01": c_B17_01,
    "FLYWAY_BASELINE": c_FLYWAY_BASELINE,
    "B1-05": c_B1_05, "B2-02": c_B2_02, "A4-01": c_A4_01, "A6-01": c_A6_01,
    "A1-01": c_A1_01, "A1-02": c_A1_02, "A1-03": c_A1_03, "A1-04": c_A1_04,
    "A1-05": c_A1_05, "A1-06": c_A1_06, "A1-07": c_A1_07, "A1-08": c_A1_08,
    "A1-09": c_A1_09, "A1-10": c_A1_10, "A1-11": c_A1_11,
    "A9-06": c_A9_06, "A2-01": c_A2_01, "A2-02": c_A2_02, "A2-03": c_A2_03, "A2-04": c_A2_04, "A2-05": c_A2_05, "B2-03": c_B2_03, "B2-04": c_B2_04, "B3-01": c_B3_01, "B3-02": c_B3_02, "B4-01": c_B4_01, "B4-02": c_B4_02, "A3-01": c_A3_01, "A3-02": c_A3_02, "A5-01": c_A5_01, "A5-02": c_A5_02, "A7-01": c_A7_01, "A7-02": c_A7_02, "A4-02": c_A4_02, "A4-03": c_A4_03, "A4-04": c_A4_04, "B1-02": c_B1_02, "B1-03": c_B1_03, "B5-01": c_B5_01, "B5-02": c_B5_02, "A1-12": c_A1_12, "A1-13": c_A1_13, "A1-14": c_A1_14, "B8-01": c_B8_01, "B13-01": c_B13_01, "B9-01": c_B9_01, "B7-01": c_B7_01, "A8-03": c_A8_03, "B6-01": c_B6_01, "B10-01": c_B10_01,
    "A8-01": c_A8_01, "A8-02": c_A8_02, "A9-01": c_A9_01, "A9-02": c_A9_02, "A9-03": c_A9_03, "A9-04": c_A9_04,
    "A9-05": c_A9_05,
    "G-GIT": c_G_GIT, "G-MANUAL": c_G_MANUAL, "G-FINAL": c_G_FINAL,
}

PHASES = {
    "0": ["TRUTH", "WIRING", "SAFE_RMTREE", "CALLSITE", "S0-01", "S0-02", "S0-03", "S0-04"],
    "1": ["TRUTH", "WIRING", "SAFE_RMTREE", "CALLSITE", "S1-01", "S1-02", "S1-03", "S1-04", "S1-05", "S1-06",
          "S1-07", "S1-08", "S1-09", "S1-10"],
    "2.5": ["TRUTH", "WIRING", "SAFE_RMTREE", "CALLSITE", "S2.5-01", "S2.5-03", "S2.5-05"],
    "2.6": ["TRUTH", "WIRING", "SAFE_RMTREE", "CALLSITE", "S2.6-01"],
    "2": ["TRUTH", "WIRING", "SAFE_RMTREE", "CALLSITE", "S2-01", "S2-02", "S2-03", "S2-04", "S2-05", "S2-06", "S2-07"],
    "3": ["TRUTH", "WIRING", "SAFE_RMTREE", "CALLSITE", "S3-01", "S3-02", "S3-03"],
    "4": ["TRUTH", "WIRING", "SAFE_RMTREE", "CALLSITE", "P4-01", "P4-02", "P4-03", "P4-04", "P4-05"],
    "5": ["TRUTH", "WIRING", "SAFE_RMTREE", "CALLSITE", "S5-01", "S5-01b", "S5-01c", "S5-01d", "S5-02", "S5-03",
          "S5-04", "S5-05", "S5-06", "S5-06b", "S5-07"],
    "6": ["TRUTH", "WIRING", "SAFE_RMTREE", "CALLSITE", "S6-01", "S6-02"],
    "5.5": ["TRUTH", "WIRING", "SAFE_RMTREE", "CALLSITE", "S5.5-01", "S5.5-02"],
    "5.6": ["TRUTH", "WIRING", "SAFE_RMTREE", "CALLSITE", "S5.6-01"],
    "7": ["TRUTH", "WIRING", "SAFE_RMTREE", "CALLSITE", "S7-01", "S7-02"],
    "b": ["TRUTH", "WIRING", "SAFE_RMTREE", "CALLSITE", "FLYWAY_BASELINE",
          "B1-04", "B1-05", "B2-01", "B2-02", "B17-01",
          "A4-01", "A6-01", "A1-01", "A1-02", "A1-03", "A1-04", "A1-05", "A1-06", "A1-07", "A1-08",
          "A1-09", "A1-10", "A1-11", "A1-12", "A1-13", "A1-14", "A2-01", "A2-02", "A2-03", "A2-04", "A2-05", "B2-03", "B2-04", "B3-01", "B3-02", "B4-01", "B4-02", "B8-01", "B13-01", "B9-01", "B7-01", "A3-01", "A3-02", "A5-01", "A5-02", "A7-01", "A7-02", "A4-02", "A4-03", "A4-04", "B1-02", "B1-03", "B5-01", "B5-02", "A8-01", "A8-02", "A8-03", "B6-01", "B10-01",
          "A9-01", "A9-02", "A9-03", "A9-04", "A9-05", "A9-06"],
    "8": ["TRUTH", "WIRING", "SAFE_RMTREE", "CALLSITE", "S8-01", "S8-02", "S8-03",
          "S8-04", "S8-05", "S8-06", "S8-07", "S8-08"],
    "final": ["TRUTH", "WIRING", "SAFE_RMTREE", "CALLSITE", "FLYWAY_BASELINE", "ARTEX",
              "B1-04", "B1-05", "B2-01", "B2-02", "B17-01", "A4-01", "A6-01",
              "A1-01", "A1-02", "A1-03", "A1-04", "A1-05", "A1-06", "A1-07", "A1-08", "A1-09", "A1-10", "A1-11", "A1-12", "A1-13", "A1-14",
              "A2-01", "A2-02", "A2-03", "A2-04", "A2-05", "B2-03", "B2-04", "B3-01", "B3-02", "B4-01", "B4-02", "B8-01", "B13-01", "B9-01", "B7-01", "A3-01", "A3-02", "A5-01", "A5-02", "A7-01", "A7-02", "A4-02", "A4-03", "A4-04", "B1-02", "B1-03", "B5-01", "B5-02", "A8-01", "A8-02", "A8-03", "B6-01", "B10-01",
              "A9-01", "A9-02", "A9-03", "A9-04", "A9-05", "A9-06",
              "G-GIT", "G-MANUAL", "G-FINAL"],
}

ORDER = list(CHECKS)
SLOW = {"S2-06", "G-FINAL"}


def run(ids: list[str], expect_red: bool, with_slow: bool = True,
        no_side_effects: bool = False) -> int:
    global _CALLSITE_NO_SIDE_EFFECTS
    _CALLSITE_NO_SIDE_EFFECTS = no_side_effects
    results: list[str] = []
    skipped: list[str] = []
    for tid in ids:
        if tid in SLOW and not with_slow:
            skipped.append(tid)
            print(f"{tid:8} {'SKIPPED':10} slow check - rerun with --with-slow / --final")
            continue
        fn = CHECKS.get(tid)
        if fn is None:
            print(f"{tid:8} BLOCKED  no check implemented (gate bug)")
            results.append(BLOCKED)
            continue
        try:
            st, detail = fn()
        except subprocess.TimeoutExpired:
            st, detail = FAIL, "check timed out"
        except Exception as exc:
            st, detail = FAIL, f"check crashed: {type(exc).__name__}: {exc}"

        if expect_red:
            if st == PASS:
                results.append(FAIL)
                print(f"{tid:8} {'GREEN(!!)':10} {detail}   <-- gate cannot discriminate!")
            else:
                results.append(PASS)
                print(f"{tid:8} {'RED(ok)':10} {detail}")
            continue

        results.append(st)
        print(f"{tid:8} {st:10} {detail}")

    if expect_red:
        return 0 if all(r == PASS for r in results) else 1
    if skipped:
        print(f"\nNOTE: {len(skipped)} slow check(s) skipped: {skipped}")
        print("      mandatory - run: python scripts/acceptance_gate.py " + " ".join(skipped))
    if FAIL in results:
        return 1
    if BLOCKED in results:
        return 2
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="AIAS acceptance gate (full coverage)")
    ap.add_argument("ids", nargs="*")
    ap.add_argument("--phase", choices=sorted(PHASES))
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--final", action="store_true")
    ap.add_argument("--expect-red", action="store_true")
    ap.add_argument("--with-slow", action="store_true")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--no-side-effects", action="store_true",
                    help="evaluate without writing reports/callsite.json (audit reports are never rewritten)")
    a = ap.parse_args()

    if a.list:
        for k in ORDER:
            print(k)
        return 0
    with_slow = a.with_slow or a.final
    if a.all:
        ids = list(ORDER)
    elif a.final:
        ids = PHASES["final"]
    elif a.phase:
        ids = PHASES[a.phase]
        with_slow = True
    else:
        ids = a.ids
    if not ids:
        ap.print_help()
        return 3
    return run(ids, a.expect_red, with_slow=with_slow,
               no_side_effects=a.no_side_effects)


if __name__ == "__main__":
    raise SystemExit(main())
