"""L5 gate runner: 4 gates per stage (clean env / reproducible / negative / acceptance).

For one stage:

  1. clean_env      `docker compose down -v` then `up -d`, wait until healthy,
                    restore the scan_task demo rows (they are the RESTORE fixture
                    and must never be lost -- see DECISIONS D-008).
  2. reproducible   run scripts/acceptance.ps1 -Stage <stage> twice; the set of
                    PASS item ids and the failed count must be identical.
  3. negative       run a *real* negative probe for the stage and require it to
                    fail/bypass in the expected way (see NEGATIVES).
  4. acceptance     the stage must be fully green (failed=0, and no TODO/PLAN).

Output: docs/evidence/signoff/<stage>-l5-<ts>.json with all four gate verdicts.

Usage:
    python scripts/e2e/l5_gate.py --stage P7 [--runs 2] [--keep-up]
    python scripts/e2e/l5_gate.py --stage AUTHZ --no-rebuild

Exit 0 only when all four gates are true; every failure prints WHY.
ASCII-only output on purpose.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import subprocess
import sys
import time
import os
# 2026-12-10 (L6 ⑨)：容器名不再写死，支持 AIAS_*_CONTAINER 覆盖（默认值 = 主栈容器名）。
# 这样同一套验收脚本能在 B1（aias-ai-2 / aias-db-2 / ...）上跑，而不必改脚本。
AIAS_AI_CONTAINER = os.environ.get("AIAS_AI_CONTAINER", "aias-ai")
AIAS_MYSQL_CONTAINER = os.environ.get("AIAS_MYSQL_CONTAINER", "aias-mysql")
AIAS_ENGINE_TOOLS_CONTAINER = os.environ.get("AIAS_ENGINE_TOOLS_CONTAINER", "aias-engine-tools")
AIAS_REDIS_CONTAINER = os.environ.get("AIAS_REDIS_CONTAINER", "aias-redis")
AIAS_BACKEND_CONTAINER = os.environ.get("AIAS_BACKEND_CONTAINER", "aias-backend")

ROOT = pathlib.Path(__file__).resolve().parents[2]
COMPOSE_DIR = ROOT.parent / "AIAS-docker"
EVIDENCE = ROOT / "docs" / "evidence" / "acceptance"
SIGNOFF = ROOT / "docs" / "evidence" / "signoff"
MYSQL = ["docker", "exec", AIAS_MYSQL_CONTAINER, "mysql", "-uroot", "-plocal_root_123", "-N", "-B", "-e"]
DUMP = ["docker", "exec", AIAS_MYSQL_CONTAINER, "mysqldump", "-uroot", "-plocal_root_123"]
HEALTHY_CONTAINERS = [AIAS_AI_CONTAINER, AIAS_BACKEND_CONTAINER, AIAS_MYSQL_CONTAINER, "aias-browser-browser-handoff-1"]

# stage -> real negative probe. exit 0 of the command means "the negative case
# behaved as required". Keep these mapped to existing product-path tests.
NEGATIVES: dict[str, dict] = {
    "P45": {
        "desc": "budget overrun must pause for the user, not continue silently",
        "cwd": "ai-platform",
        "command": [sys.executable, "-m", "pytest", "-q", "--no-header",
                    "tests/test_runtime_p45_budget.py::test_budget_overrun_pauses_for_user_instead_of_finalizing"],
    },
    "P4.5": {
        "desc": "budget overrun must pause for the user, not continue silently",
        "cwd": "ai-platform",
        "command": [sys.executable, "-m", "pytest", "-q", "--no-header",
                    "tests/test_runtime_p45_budget.py::test_budget_overrun_pauses_for_user_instead_of_finalizing"],
    },
    "P5": {
        "desc": "PDF render must refuse an empty markdown (no silent empty pdf)",
        "cwd": "ai-platform",
        "command": [sys.executable, "-m", "pytest", "-q", "--no-header",
                    "tests/test_report_pdf.py::test_render_pdf_rejects_empty_markdown"],
    },
    "P6": {
        "desc": "OOB store must reject an unknown token",
        "cwd": "ai-platform",
        "command": [sys.executable, "-m", "pytest", "-q", "--no-header",
                    "tests/test_oob.py::test_store_unknown_token_rejected"],
    },
    "P7": {
        "desc": "pivot_exec must reject DELETE (write methods stay refused)",
        "cwd": "ai-platform",
        # 2026-12-10：N-25 放开 POST/PUT/PATCH 后，这条负向用例改名为 rejects_destructive_methods
        "command": [sys.executable, "-m", "pytest", "-q", "--no-header",
                    "tests/test_pivot_tools.py::test_exec_channel_rejects_destructive_methods"],
    },
    "P8": {
        "desc": "tool call without actor/scope must be refused",
        "cwd": "ai-platform",
        "command": [sys.executable, "-m", "pytest", "-q", "--no-header",
                    "tests/test_p1_gate.py::test_scope_denies_when_checker_unavailable"],
    },
    "P9": {
        "desc": "P9 page states: injected 500 must render the error state",
        "cwd": "frontend",
        "command": "npm test -- tests/p9-page-states.test.js",
    },
    "P10": {
        "desc": "legacy import scanner must go red on a planted legacy import",
        "cwd": ".",
        "command": [sys.executable, "scripts/check-matrix-rules.py"],
    },
    "P11": {
        "desc": "matrix rules: every L3+ stage must carry a negative case",
        "cwd": ".",
        "command": [sys.executable, "scripts/check-matrix-rules.py"],
    },
    "P12A": {
        "desc": "authz tool must refuse a forged/incomplete JWT",
        "cwd": "ai-platform",
        "command": [sys.executable, "-m", "pytest", "-q", "--no-header",
                    "tests/test_authz_tools.py::test_jwt_forge_rejects_incomplete_or_unsupported_input"],
    },
    "P12B": {
        "desc": "upload probes: all-rejected target must be refuted (not falsely confirmed)",
        "cwd": "ai-platform",
        "command": [sys.executable, "-m", "pytest", "-q", "--no-header",
                    "tests/test_construct_tools.py::test_upload_all_rejected_is_refuted"],
    },
    "P12C": {
        "desc": "business rules: normal flow must produce zero findings",
        "cwd": "ai-platform",
        "command": [sys.executable, "-m", "pytest", "-q", "--no-header",
                    "tests/test_business_rules.py"],
    },
    "P12D": {
        "desc": "mechanism chain must refuse unconfirmed findings",
        "cwd": "ai-platform",
        "command": [sys.executable, "-m", "pytest", "-q", "--no-header",
                    "tests/test_p12d_mechanisms_platform.py::test_chain_refuses_unconfirmed"],
    },
    "P13": {
        "desc": "pivot must be denied without an active ROE engagement",
        "cwd": "ai-platform",
        "command": [sys.executable, "-m", "pytest", "-q", "--no-header",
                    "tests/test_pivot_tools.py::test_open_channel_denied_without_roe"],
    },
    "TENANT": {
        "desc": "cross-task session/token reuse must be rejected",
        "cwd": "ai-platform",
        "command": [sys.executable, "-m", "pytest", "-q", "--no-header",
                    "tests/test_auth_flow.py::test_cross_task_token_forbidden"],
    },
    "GLOBAL": {
        "desc": "matrix rules must fail when a stage loses its negative case",
        "cwd": ".",
        "command": [sys.executable, "scripts/check-matrix-rules.py"],
    },
    "AUTHZ": {
        "desc": "injected 500 must be judged inconclusive, never refuted",
        "cwd": ".",
        "command": [sys.executable, "scripts/e2e/verify_authz.py", "--case", "3"],
    },
    "LAB-IDOR": {
        "desc": "safe lab must deny alice->bob with 403",
        "cwd": ".",
        "command": [sys.executable, "scripts/e2e/verify_lab_idor.py", "--case", "1"],
    },
    "LAB-PH": {
        "desc": "placeholder chain must reject a missing token",
        "cwd": ".",
        "command": [sys.executable, "scripts/e2e/verify_lab_placeholder.py", "--case", "2"],
    },
    "LAB-RL": {
        "desc": "wrong captcha must stay 429",
        "cwd": ".",
        "command": [sys.executable, "scripts/e2e/verify_lab_ratelimit.py", "--case", "3"],
    },
    "PIVOT": {
        "desc": "pivot_exec must still refuse destructive verbs (DELETE/CONNECT/TRACE)",
        "cwd": "ai-platform",
        "command": [sys.executable, "-m", "pytest", "-q", "--no-header",
                    "tests/test_pivot_tools.py::test_exec_channel_rejects_destructive_methods"],
    },
    "TRIVY": {
        "desc": "trivy must degrade instead of reporting zero vulns when the DB is missing",
        "cwd": ".",
        "command": [sys.executable, "scripts/e2e/verify_trivy_db.py"],
    },
    "MCP": {
        "desc": "MCP server outside the catalog is refused (fail-closed) and dangerous tool names stay denied",
        "cwd": ".",
        "command": [sys.executable, "scripts/e2e/verify_mcp.py", "--only", "MCP-05"] if False else
                   ["docker", "exec", "-w", "/app", "-e", "PYTHONPATH=/app", AIAS_AI_CONTAINER,
                    "python", "scripts/e2e/verify_mcp.py"],
    },
    "PROTO": {
        "desc": "a proto target without a service must fail fast (no hang)",
        "cwd": ".",
        "command": [sys.executable, "scripts/e2e/verify_proto.py"],
    },
    "ROE": {
        "desc": "replay outside the engagement window is denied with layer=poe_replay",
        "cwd": ".",
        "command": [sys.executable, "scripts/e2e/verify_roe.py", "--all"],
    },
    "PH": {
        "desc": "undefined placeholder must be an explicit error (never silently empty)",
        "cwd": "ai-platform",
        "command": [sys.executable, "-m", "pytest", "-q", "--no-header",
                    "tests/test_placeholder.py", "-k", "undefined or cycle"],
    },
    "EXP": {
        "desc": "coverage hint must not force a tool switch (no dead loop)",
        "cwd": "ai-platform",
        "command": [sys.executable, "-m", "pytest", "-q", "--no-header",
                    "tests/test_coverage_bias.py", "-k", "stagnation or force or bounded"],
    },
    "TREE": {
        "desc": "a conclusion without evidence must not create a tree edge",
        "cwd": "ai-platform",
        "command": [sys.executable, "-m", "pytest", "-q", "--no-header",
                    "reference/legacy/tests/test_tree_feedback.py", "-k", "evidence or refuted"],
    },
    "BYOK": {
        "desc": "no key must pause for the user instead of running silently",
        "cwd": "ai-platform",
        "command": [sys.executable, "-m", "pytest", "-q", "--no-header",
                    "tests/test_byok_invalid_key.py", "-k", "not credential"],
    },
    "P3B": {
        "desc": "business rules must stay silent on the legal flow",
        "cwd": "ai-platform",
        "command": [sys.executable, "-m", "pytest", "-q", "--no-header",
                    "tests/test_business_rules.py", "-k", "no_finding or clean or normal"],
    },
}

# Stages whose matrix carries a declared PENDING-HUMAN item (human visual /
# release sign-off).  They are allowed with -AllowManual; the human item is
# reported separately and never counted as PASS.
ALLOW_MANUAL = {"P9", "P11"}

# Stages whose rebuild does not need the browser sidecar.
NO_BROWSER = {"P45", "P5", "P6", "P10", "P11", "P12D", "AUTHZ", "LAB-PH", "LAB-RL"}


def run(cmd, cwd: pathlib.Path | None = None, timeout: int = 3600) -> tuple[int, str]:
    """Run a command. A string means shell=True (needed for npm/npx .cmd shims on
    Windows, which CreateProcess cannot execute directly)."""
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd or ROOT),
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
            shell=isinstance(cmd, str),
        )
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")
    except subprocess.TimeoutExpired:
        label = cmd if isinstance(cmd, str) else " ".join(cmd)
        return 124, f"[timeout after {timeout}s] {label}"


def tail(text: str, lines: int = 12) -> str:
    return "\n".join(text.strip().splitlines()[-lines:])


def db_counts() -> dict:
    code, out = run(MYSQL + ["SELECT COUNT(*) FROM aias.task; SELECT COUNT(*) FROM aias.scan_task;"], timeout=120)
    numbers = [line.strip() for line in out.splitlines() if line.strip().isdigit()]
    if code != 0 or len(numbers) < 2:
        return {"task": None, "scan_task": None, "raw": tail(out, 3)}
    return {"task": int(numbers[0]), "scan_task": int(numbers[1])}


def dump_scan_task(path: pathlib.Path) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    # stderr must NOT be merged into the dump: mysqldump prints its password
    # warning on stderr, and mixing it in makes the file a syntax error
    # (`ERROR 1064 ... near 'mysqldump: [Warning] ...'` — really happened).
    with path.open("wb") as handle:
        proc = subprocess.run(
            DUMP + ["--no-create-info", "--complete-insert", "--skip-add-locks", "aias", "scan_task"],
            stdout=handle,
            stderr=subprocess.PIPE,
            timeout=300,
        )
    if proc.returncode != 0:
        print(f"      [warn] scan_task dump failed: "
              f"{tail(proc.stderr.decode('utf-8', 'replace'), 3)}")
        return False
    return path.stat().st_size > 0


def restore_scan_task(path: pathlib.Path) -> bool:
    """Feed the dump to the container over stdin (a `SOURCE` inside -e cannot
    reach the host file, and shelling the SQL through argv would break on
    quotes)."""
    if not path.exists():
        return False
    with path.open("rb") as handle:
        proc = subprocess.run(
            ["docker", "exec", "-i", AIAS_MYSQL_CONTAINER, "mysql", "-uroot", "-plocal_root_123", "aias"],
            stdin=handle,
            capture_output=True,
            timeout=300,
        )
    if proc.returncode != 0:
        print(f"      [warn] scan_task restore failed: {tail(proc.stderr.decode('utf-8', 'replace'), 3)}")
    return proc.returncode == 0


def clear_must_change_password() -> dict:
    """清掉新卷管理员的 must_change_password（改一次再改回默认口令）。

    为什么放在"干净环境"关：这是环境属性，不是某个阶段的职责。放在这里一次，
    所有"直接登录 + 写接口"的 verify_* 就不用各写一遍 bootstrap。
    """
    import sys as _sys

    try:
        import httpx

        _sys.path.insert(0, str(ROOT / "scripts" / "e2e"))
        from _lab_auth import DEFAULT_PASSWORD, login_with_bootstrap

        with httpx.Client(base_url="http://127.0.0.1:18082", timeout=30, trust_env=False) as client:
            token, password = login_with_bootstrap(client)
        return {"ok": bool(token), "password_restored": password == DEFAULT_PASSWORD}
    except Exception as exc:  # noqa: BLE001 - 清不掉不阻断 clean_env，但要写进 signoff
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def wait_healthy(containers: list[str], timeout: int = 480) -> tuple[bool, dict]:
    deadline = time.time() + timeout
    status: dict[str, str] = {}
    while time.time() < deadline:
        all_ok = True
        for name in containers:
            code, out = run(
                ["docker", "inspect", "--format", "{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}", name],
                timeout=60,
            )
            state = (out or "").strip() or "missing"
            status[name] = state
            if state not in ("healthy", "running"):
                all_ok = False
        if all_ok:
            return True, status
        time.sleep(5)
    return False, status


def compose(*args: str, timeout: int = 1800) -> tuple[int, str]:
    return run(["docker", "compose", *args], cwd=COMPOSE_DIR, timeout=timeout)


def gate_clean_env(stage: str, rebuild: bool, dump_path: pathlib.Path) -> dict:
    if not rebuild:
        return {"method": "reused_running_stack", "ok": True, "note": "clean env skipped on request"}
    before = db_counts()
    dumped = dump_scan_task(dump_path)
    code, out = compose("down", "-v")
    if code != 0:
        return {"method": "down_-v", "ok": False, "detail": tail(out, 6)}
    code, out = compose("up", "-d")
    if code != 0:
        return {"method": "down_-v", "ok": False, "detail": tail(out, 6)}
    if stage not in NO_BROWSER:
        # the browser sidecar lives behind `profiles: ["browser"]`, so a plain
        # `up -d` on that file selects no service ("no service selected");
        # name the service explicitly instead of relying on a profile.
        code, out = compose("-f", "docker-compose.browser.yml", "up", "-d", "browser-handoff")
        if code != 0:
            return {"method": "down_-v", "ok": False,
                    "detail": "browser up failed: " + tail(out, 4)}
    ok, status = wait_healthy(HEALTHY_CONTAINERS)
    restored = restore_scan_task(dump_path) if dumped else False
    after = db_counts()
    # 2026-12-10：新卷上的管理员带 must_change_password=1，任何"直接登录 + 写接口"的
    # verify_* 都会 403 40301（P4.5/P5/P6/P9 在干净栈上全红的真因）。
    # 在"干净环境"这一关里统一清掉这个标志（改密一次再改回默认），后面的阶段脚本就不用各自 bootstrap。
    admin_bootstrap = clear_must_change_password()
    return {
        "method": "down_-v",
        "ok": bool(ok),
        "containers": status,
        "scan_task_dump": dumped,
        "scan_task_restored": restored,
        "admin_bootstrap": admin_bootstrap,
        "db_before": before,
        "db_after": after,
        "detail": "" if ok else "not all containers became healthy within 240s",
    }


def run_stage_once(stage: str) -> dict:
    started = time.time()
    command = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
               "-File", "scripts\\acceptance.ps1", "-Stage", stage]
    if stage in ALLOW_MANUAL:
        command.append("-AllowManual")
    code, out = run(command, timeout=3600)
    elapsed = round(time.time() - started, 1)
    path = None
    match = re.search(r"-> (\S+\.json)", out)
    if match:
        candidate = pathlib.Path(match.group(1))
        path = candidate if candidate.is_absolute() else ROOT / candidate
    if path is None or not path.exists():
        newest = sorted(EVIDENCE.glob(f"{stage.replace('-', '_')}-*.json"), key=lambda p: p.stat().st_mtime)
        path = newest[-1] if newest else None
    payload = {}
    if path and path.exists():
        payload = json.loads(path.read_text(encoding="utf-8"))
    results = payload.get("results") or []
    passed = sorted(str(item.get("id", "?")) for item in results if item.get("status") == "PASS")
    failed = sorted(str(item.get("id", "?")) for item in results if item.get("status") == "FAIL")
    other = sorted(str(item.get("id", "?")) for item in results
                   if item.get("status") not in ("PASS", "FAIL"))
    return {
        "exit": code,
        "elapsed_s": elapsed,
        "evidence": str(path.relative_to(ROOT)) if path else "",
        "passed": passed,
        "failed": failed,
        "other": other,
        "summary": payload.get("summary") or {},
        "output_tail": tail(out, 8),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stage", default=None, help="one stage (kept for compatibility)")
    parser.add_argument("--stages", default=None,
                        help="comma separated stages: one clean env, then every stage gets "
                             "its own 2 runs + negative case (no state carried over)")
    parser.add_argument("--runs", type=int, default=2)
    parser.add_argument("--no-rebuild", action="store_true", help="skip down -v (fast re-check)")
    args = parser.parse_args()
    stages = [s.strip() for s in (args.stages or args.stage or "").split(",") if s.strip()]
    if not stages:
        parser.error("pass --stage X or --stages A,B,C")
    SIGNOFF.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    dump_path = SIGNOFF / f"scan_task-{stamp}.sql"

    if len(stages) > 1:
        clean = gate_clean_env(stages[0], not args.no_rebuild, dump_path)
        print(f"[{'PASS' if clean['ok'] else 'FAIL'}] clean_env(multi) method={clean['method']} "
              f"containers={clean.get('containers')}")
        results = {}
        for stage in stages:
            results[stage] = run_one_stage(stage, args.runs, clean, args.no_rebuild,
                                          dump_path, multi=True, stamp=stamp)
        achieved = [s for s, level in results.items() if level == "L5"]
        print(f"multi summary: L5={len(achieved)}/{len(stages)} -> {achieved}")
        return 0 if len(achieved) == len(stages) else 1
    return run_one_stage(stages[0], args.runs, None, args.no_rebuild, dump_path,
                         multi=False, stamp=stamp)


def run_one_stage(stage: str, runs_count: int, clean: dict | None, no_rebuild: bool,
                  dump_path: pathlib.Path, *, multi: bool, stamp: str) -> str:
    print(f"=== L5 gate: {stage} ===")
    if clean is None:
        clean = gate_clean_env(stage, not no_rebuild, dump_path)
        print(f"[{'PASS' if clean['ok'] else 'FAIL'}] clean_env method={clean['method']} "
              f"containers={clean.get('containers')}")
        if not clean["ok"]:
            print(f"      detail={clean.get('detail')}")
    elif not clean["ok"]:
        print(f"[FAIL] clean_env(multi) detail={clean.get('detail')}")

    runs = []
    for index in range(1, runs_count + 1):
        result = run_stage_once(stage)
        runs.append(result)
        print(f"[run {index}] exit={result['exit']} passed={len(result['passed'])} "
              f"failed={result['failed']} other={result['other']} {result['elapsed_s']}s")
        print(f"      evidence={result['evidence']}")

    reproducible = {
        "runs": len(runs),
        "items_equal": len({tuple(r["passed"]) for r in runs}) == 1,
        "failed_equal": len({len(r["failed"]) for r in runs}) == 1,
        "passed": sorted(set(runs[0]["passed"])) if runs else [],
        "differences": [],
    }
    if not reproducible["items_equal"]:
        left = set(runs[0]["passed"])
        for run_payload in runs[1:]:
            reproducible["differences"].append(
                {"only_in_run1": sorted(left - set(run_payload["passed"])),
                 "only_in_run_n": sorted(set(run_payload["passed"]) - left)}
            )
    print(f"[{'PASS' if reproducible['items_equal'] and reproducible['failed_equal'] else 'FAIL'}] "
          f"reproducible runs={reproducible['runs']} items_equal={reproducible['items_equal']}")

    negative = NEGATIVES.get(stage)
    if negative is None:
        negative_result = {"case": "unmapped", "ok": False, "detail": "no negative probe registered for this stage"}
    else:
        code, out = run(negative["command"], cwd=ROOT / negative["cwd"], timeout=3600)
        negative_result = {
            "case": negative["desc"],
            "command": " ".join(negative["command"]),
            "cwd": negative["cwd"],
            "ok": code == 0,
            "exit": code,
            "output_tail": tail(out, 10),
        }
    print(f"[{'PASS' if negative_result['ok'] else 'FAIL'}] negative {negative_result.get('case')}")

    acceptance_ok = bool(runs) and all(not r["failed"] and r["summary"].get("fail", 1) == 0 for r in runs)
    manual = sorted({item for r in runs for item in r["other"]})
    print(f"[{'PASS' if acceptance_ok else 'FAIL'}] acceptance failed={[r['failed'] for r in runs]} "
          f"pending_human={manual}")

    level = "L5" if (clean["ok"] and reproducible["items_equal"] and reproducible["failed_equal"]
                     and negative_result["ok"] and acceptance_ok) else "BELOW-L5"
    payload = {
        "stage": stage,
        "level": level,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "gate": {
            "clean_env": clean,
            "reproducible": reproducible,
            "negative": negative_result,
            "acceptance": {
                "json": [r["evidence"] for r in runs],
                "failed": sum(len(r["failed"]) for r in runs),
                "passed": len(runs[0]["passed"]) if runs else 0,
                "other": sum(len(r["other"]) for r in runs),
            },
        },
        "items": {
            "total": len(runs[0]["passed"]) + len(runs[0]["failed"]) + len(runs[0]["other"]) if runs else 0,
            "passed": len(runs[0]["passed"]) if runs else 0,
        },
        "notes": "",
        "runs": [{k: v for k, v in r.items() if k != "output_tail"} for r in runs],
    }
    out_path = SIGNOFF / f"{stage}-l5-{stamp}.json"
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"level={level} signoff={out_path.relative_to(ROOT).as_posix()}")
    return level


if __name__ == "__main__":
    sys.exit(main())
