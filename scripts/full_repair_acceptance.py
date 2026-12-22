#!/usr/bin/env python3
"""FULL-REPAIR machine gate.  No hard-coded success: every status is computed."""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reports" / "full-repair-2026-12-17"
OUT.mkdir(parents=True, exist_ok=True)


def run(name: str, cmd: list[str], cwd: Path, timeout: int = 1800, env: dict | None = None) -> dict:
    started = time.time()
    merged = os.environ.copy()
    merged.setdefault("PYTHONIOENCODING", "utf-8")
    merged.setdefault("NO_PROXY", "127.0.0.1,localhost")
    if env:
        merged.update(env)
    try:
        p = subprocess.run(cmd, cwd=str(cwd), env=merged, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        log = OUT / "logs" / f"{name}.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text((p.stdout or "") + "\n" + (p.stderr or ""), encoding="utf-8")
        return {"name": name, "ok": p.returncode == 0, "exit_code": p.returncode,
                "duration": round(time.time() - started, 2), "log": str(log.relative_to(ROOT)),
                "tail": ((p.stdout or "") + "\n" + (p.stderr or ""))[-800:]}
    except Exception as e:  # noqa: BLE001
        return {"name": name, "ok": False, "exit_code": 127, "duration": round(time.time() - started, 2),
                "log": "", "tail": f"{type(e).__name__}: {e}"}


def check(name: str, ok: bool, detail: str = "") -> dict:
    return {"name": name, "ok": bool(ok), "detail": detail[:1000]}


def static_checks() -> list[dict]:
    checks = []
    app = ROOT / "ai-platform" / "app"
    compose = ROOT.parent / "AIAS-docker" / "docker-compose.yml"
    srcs = "\n".join(p.read_text(encoding="utf-8", errors="ignore") for p in app.rglob("*.py")
                     if "reference" not in p.parts and "bench" not in p.parts)
    for flag in ("ALLOW_INTERNAL_TARGETS", "SANDBOX_EGRESS_ENABLED", "SANDBOX_EGRESS_ALLOW", "KERNEL_EGRESS_ENABLED"):
        checks.append(check(f"static.no_{flag}", flag not in srcs, "app production sources"))
    ctext = compose.read_text(encoding="utf-8", errors="ignore") if compose.exists() else ""
    checks.append(check("static.compose_no_egress_flags",
                        not any(x in ctext for x in ("ALLOW_INTERNAL_TARGETS", "SANDBOX_EGRESS_ENABLED", "KERNEL_EGRESS_ENABLED"))))
    fe = "\n".join(p.read_text(encoding="utf-8", errors="ignore") for p in (ROOT / "frontend" / "src").rglob("*")
                   if p.suffix in (".vue", ".js", ".ts"))
    forbidden = ["先处理需要你介入的任务", "石墨层级", "不使用纯黑霓虹", "全部按真人处理",
                 "把安全工作整理成", "不把思考过程伪装成", "不会伪造任务状态", "AI 可能会在对话里向你询问"]
    found = [s for s in forbidden if s in fe]
    checks.append(check("static.ai_slogans_removed", not found, ",".join(found)))
    init = (app / "runtime" / "__init__.py").read_text(encoding="utf-8", errors="ignore")
    checks.append(check("static.runtime_init_no_legacy_imports",
                        not any(x in init for x in ("Reasoner", "ToolRouter", "ReasoningRuntime", ".service")), init))
    tree = (ROOT / "backend/src/main/java/com/sentinel/sentinel_x/task/TaskTreeService.java").read_text(encoding="utf-8")
    checks.append(check("static.no_template_h1", "先建立目标业务模型，再验证最可能的攻击面" not in tree))
    conftest = (ROOT / "ai-platform/tests/conftest.py").read_text(encoding="utf-8")
    checks.append(check("static.conftest_no_egress_bypass",
                        not any(x in conftest for x in ("ALLOW_INTERNAL_TARGETS", "SANDBOX_BACKEND", "KERNEL_EGRESS_ENABLED"))))
    for rel in ("ai-platform/app/runtime/subagents.py", "backend/src/main/resources/db/migration/V43__agent_runtime_and_heartbeat.sql",
                "backend/src/main/resources/db/migration/V44__task_agent_composite_key.sql"):
        checks.append(check(f"static.exists_{Path(rel).name}", (ROOT / rel).exists()))
    return checks


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--full", action="store_true", help="run full Python/backend/frontend suites")
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--target", default="http://host.docker.internal:18999/nonce/acceptance")
    args = ap.parse_args()
    results: list[dict] = static_checks()
    py = ROOT / "ai-platform"
    results.append(run("python_runtime_tests", [sys.executable, "-m", "pytest", "-q", "--tb=short",
                        "tests/test_full_repair_runtime.py", "tests/test_ai_first_agent_session.py",
                        "tests/test_egress.py", "tests/test_p4_egress.py", "tests/test_sandbox_policy.py"],
                       py, timeout=300))
    if args.full:
        results.append(run("python_full_pytest", [sys.executable, "-m", "pytest", "-q", "--tb=short"], py, timeout=2400))
    fe = ROOT / "frontend"
    npm = ["cmd.exe", "/d", "/s", "/c", "npm test -- --reporter=dot"]
    results.append(run("frontend_tests", npm, fe, timeout=600))
    results.append(run("frontend_build", ["cmd.exe", "/d", "/s", "/c", "npm run build"], fe, timeout=600))
    if args.full:
        results.append(run("backend_full_tests",
                           ["cmd.exe", "/d", "/s", "/c", "mvnw.cmd -q test"], ROOT / "backend",
                           timeout=1800, env={"MYSQL_TEST_DATABASE": "aias_test_full_repair_gate"}))
    if args.live:
        sm = run("live_private_nonce", [sys.executable, str(ROOT / "scripts/full_repair_live_smoke.py"),
                  "--target", args.target, "--out", str(OUT / "live/acceptance-smoke.json"), "--timeout", "120"],
                 ROOT, timeout=150)
        results.append(sm)
        live_file = OUT / "live/acceptance-smoke.json"
        if live_file.exists():
            data = json.loads(live_file.read_text(encoding="utf-8"))
            final = data.get("final") or {}
            agents = {a.get("id"): a.get("status") for a in final.get("agents", [])}
            results.append(check("live.state_done", (final.get("task") or {}).get("state") == "done"))
            results.append(check("live.evidence_present", len(final.get("evidence", [])) >= 1))
            results.append(check("live.main_agent_done", agents.get("main") == "done", str(agents)))
            results.append(check("live.attempts_present", len(final.get("attempts", [])) >= 1))
    overall = all(r["ok"] for r in results)
    gate = {"contract": "FULL-REPAIR-2026-12-17", "generated_at": time.time(), "overall": overall,
            "passed": sum(1 for r in results if r["ok"]), "total": len(results), "results": results}
    (OUT / "gate.json").write_text(json.dumps(gate, ensure_ascii=False, indent=2), encoding="utf-8")
    for r in results:
        print(("PASS " if r["ok"] else "FAIL ") + r["name"] + (" :: " + str(r.get("detail", ""))[:160] if not r["ok"] else ""))
    print(f"FULL-REPAIR GATE: {'PASS' if overall else 'FAIL'} {gate['passed']}/{gate['total']}")
    return 0 if overall else 1


if __name__ == "__main__":
    sys.exit(main())
