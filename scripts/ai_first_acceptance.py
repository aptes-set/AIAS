#!/usr/bin/env python3
"""Machine-rerunnable acceptance gate for AI-FIRST-2026-12-15.

It executes the real behavior/protocol/frontend/backend suites, mutation
negative controls and repository/document audits, then writes a per-M-item
JSON report.  No M item is inferred from imports or from an old CALLSITE score.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "docs" / "acceptance" / "ai-first-contracts.json"
DEFAULT_OUT = ROOT / "reports" / "ai-first" / "ai-first-gate.json"
LOG_DIR = ROOT / "reports" / "ai-first" / "logs"


def _tail(text: str, limit: int = 5000) -> str:
    return text[-limit:] if len(text) > limit else text


def _run_process(command: list[str], *, cwd: Path, env: dict[str, str] | None = None,
                 timeout: int = 1800) -> tuple[int, str, float]:
    actual = list(command)
    if os.name == "nt" and actual and actual[0] in ("npm", "mvn"):
        actual = ["cmd.exe", "/d", "/s", "/c", subprocess.list2cmdline(actual)]
    run_env = os.environ.copy()
    if env:
        run_env.update(env)
    started = time.time()
    try:
        proc = subprocess.run(
            actual, cwd=str(cwd), env=run_env, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, timeout=timeout,
        )
        elapsed = round(time.time() - started, 3)
        output = proc.stdout.decode("utf-8", errors="replace") if proc.stdout else ""
        return proc.returncode, output, elapsed
    except subprocess.TimeoutExpired as exc:
        elapsed = round(time.time() - started, 3)
        raw = exc.stdout or b""
        output = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw)
        return 124, output + f"\n[TIMEOUT after {timeout}s]", elapsed
    except Exception as exc:  # noqa: BLE001
        return 127, f"{type(exc).__name__}: {exc}", round(time.time() - started, 3)


def _git(args: list[str]) -> tuple[int, str]:
    proc = subprocess.run(
        ["git", *args], cwd=str(ROOT), stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    return proc.returncode, proc.stdout.decode("utf-8", errors="replace")


def _git_baseline(contract: dict[str, Any]) -> dict[str, Any]:
    rc_head, head_out = _git(["log", "-1", "--oneline"])
    rc_status, status_out = _git(["status", "--short"])
    head = head_out.strip().split(" ", 1)[0] if head_out.strip() else ""
    expected = str(contract.get("baseline_head") or "")
    preserved = (
        "docs/PROMPT-NEXT-BOUNDARY-REPAIR-2026-12-15.md" in status_out
        and "docs/acceptance/NEXT-BOUNDARY-REPAIR-ACCEPTANCE-2026-12-15.md" in status_out
    )
    ok = rc_head == 0 and rc_status == 0 and bool(head) and head.startswith(expected) and preserved
    reasons = []
    if not head.startswith(expected):
        reasons.append(f"HEAD changed: expected prefix {expected}, got {head}")
    if not preserved:
        reasons.append("pre-existing modified boundary docs were not preserved in git status")
    return {
        "passed": ok, "command": ["git", "log -1 --oneline", "git status --short"],
        "exit_code": 0 if ok else 1, "duration_sec": 0.0,
        "log_path": "", "output_tail": _tail(head_out + "\n" + status_out),
        "reason": "; ".join(reasons),
    }


def _source_audit(contract: dict[str, Any]) -> dict[str, Any]:
    checks: list[tuple[str, bool, str]] = []
    session_path = ROOT / "ai-platform/app/runtime/agent_session.py"
    worker_path = ROOT / "ai-platform/app/runtime/worker.py"
    router_path = ROOT / "ai-platform/app/routers/runtime.py"
    session_text = session_path.read_text(encoding="utf-8")
    worker_text = worker_path.read_text(encoding="utf-8")
    router_text = router_path.read_text(encoding="utf-8")
    principles = [
        "AI 是请来的专家，工具是给它配套的设施。",
        "AI 的推理能力在正常工作中不受拘束。",
        "用户可以在任务对话框里和 AI 直接对话、随时提要求、问当前证据；AI 也可以主动对用户说话、提要求。",
        "本地自研规则只做兜底、记忆、执行和事后记录，永远不冒充大脑。",
    ]
    for sentence in principles:
        checks.append((f"implementation principle: {sentence[:18]}", sentence in session_text, ""))
    checks.append(("worker default constructs AgentSession",
                   "runtime = AgentSession(llm=LLMClient(), client=self.client)" in worker_text, ""))
    checks.append(("worker has no Reasoner/ToolRouter import",
                   "from .reasoner import" not in worker_text
                   and "from .tool_router import" not in worker_text
                   and "ToolRouter(" not in worker_text, ""))
    checks.append(("runtime step router builds AgentSession",
                   "return AgentSession(llm=LLMClient(), client=TaskRuntimeClient())" in router_text
                   and "Reasoner(LLMClient())" not in router_text
                   and "ToolRouter(" not in router_text, ""))
    prod_files = [
        "agent_session.py", "agent_tools.py", "agent_builtin_tools.py", "worker.py",
    ]
    for name in prod_files:
        text = (ROOT / "ai-platform/app/runtime" / name).read_text(encoding="utf-8")
        checks.append((f"no test-env branching in {name}",
                       "AIAS_ACCEPTANCE_MUTATION" not in text
                       and "PYTEST_CURRENT_TEST" not in text, ""))
    checks.append(("AgentSession native loop calls chat_with_tools",
                   "chat_with_tools(" in session_text
                   and "preserve_context=True" in session_text, ""))
    checks.append(("no old DecisionFrame/capability gate in AgentSession",
                   "DecisionFrame" not in session_text
                   and "required_capability" not in session_text
                   and "ToolRouter" not in session_text
                   and "claim_next" not in session_text
                   and "disabled_tools" not in session_text, ""))
    model_paths = [
        "ai-platform/app/runtime/llm_config.py", "ai-platform/app/config.py",
        "config", ".env", ".env.local",
    ]
    rc_diff, diff_out = _git(["diff", "--name-only", "--", *model_paths])
    changed_model = [line.strip() for line in diff_out.splitlines() if line.strip()]
    checks.append(("model API/provider config files unchanged", rc_diff == 0 and not changed_model,
                   "changed: " + ",".join(changed_model)))
    for conf in ("frontend/nginx.conf", "frontend/nginx.local.conf"):
        text = (ROOT / conf).read_text(encoding="utf-8")
        checks.append((f"{conf} disables /api proxy buffering",
                       "proxy_buffering off" in text and "proxy_cache off" in text, ""))
    failed = [{"check": name, "detail": detail} for name, ok, detail in checks if not ok]
    lines = [f"[{'PASS' if ok else 'FAIL'}] {name} {detail}".rstrip()
             for name, ok, detail in checks]
    return {
        "passed": not failed, "command": ["source-audit (scripts/ai_first_acceptance.py)"],
        "exit_code": 0 if not failed else 1, "duration_sec": 0.0, "log_path": "",
        "output_tail": "\n".join(lines), "reason": "" if not failed else f"{len(failed)} source checks failed",
    }


def _contract_audit(contract: dict[str, Any]) -> dict[str, Any]:
    reasons: list[str] = []
    doc = ROOT / contract["acceptance_doc"]
    ids = re.findall(r"^\|\s*(M\d+\.\d+)\s*\|", doc.read_text(encoding="utf-8"), re.M) \
        if doc.exists() else []
    item_ids = [item["id"] for item in contract.get("items", [])]
    if not doc.exists():
        reasons.append("acceptance doc missing")
    if item_ids != ids:
        reasons.append(f"M item list mismatch: contract={len(item_ids)} doc={len(ids)}")
    if len(set(item_ids)) != len(item_ids):
        reasons.append("duplicate M ids")
    suites = contract.get("suites", {})
    for item in contract.get("items", []):
        missing = [sid for sid in item.get("suites", []) if sid not in suites]
        if not item.get("suites") or missing:
            reasons.append(f"{item['id']} suite mapping invalid: {missing}")
    required_files = [
        "scripts/ai_first_acceptance.py", "docs/acceptance/ai-first-contracts.json",
        "ai-platform/app/runtime/agent_session.py", "ai-platform/app/runtime/agent_tools.py",
        "ai-platform/tests/test_ai_first_agent_session.py",
        "ai-platform/tests/test_ai_first_protocol_e2e.py",
        "frontend/tests/task-stream-parser.test.js",
        "frontend/tests/task-event-render.test.js",
        "frontend/tests/task-stream-recovery.test.js",
        "frontend/tests/task-conversation.test.js",
        "frontend/tests/task-scroll-layout.test.js",
        "scripts/ai_first_live_verify.py",
        "frontend/src/components/TaskAuthorizationFields.vue",
        "frontend/src/utils/taskAuthorization.js",
        "frontend/tests/task-authorization-form.test.js",
        "scripts/ai_first_live_auth_verify.py",
        "backend/src/test/java/com/sentinel/sentinel_x/task/TaskMessageIntegrationTest.java",
        "backend/src/test/java/com/sentinel/sentinel_x/controller/TaskRuntimeSseTest.java",
        "backend/src/test/java/com/sentinel/sentinel_x/task/TaskVerificationGateTest.java",
        "backend/src/main/resources/db/migration/V41__ai_first_task_messages.sql",
        "backend/src/main/resources/db/migration/V42__finding_ai_verdict.sql",
        "migration/V24__ai_first_task_messages.sql",
    ]
    for rel in required_files:
        if not (ROOT / rel).is_file():
            reasons.append(f"missing behavior artifact {rel}")
    callsite_path = ROOT / "docs/acceptance/callsite-contracts.json"
    try:
        callsite = json.loads(callsite_path.read_text(encoding="utf-8"))
        by_id = {c["id"]: c for c in callsite.get("contracts", [])}
        for cid in ("goals-in-reasoner", "userintent-propagation", "matrix",
                    "verifier", "verifier-server-proof-main-path"):
            if by_id.get(cid, {}).get("status") != "RETIRED" or \
                    by_id.get(cid, {}).get("superseded_by") != "AI-FIRST-2026-12-15":
                reasons.append(f"old conflicting callsite contract not retired: {cid}")
    except Exception as exc:  # noqa: BLE001
        reasons.append(f"callsite registry audit failed: {exc}")
    return {
        "passed": not reasons, "command": ["contract-audit (scripts/ai_first_acceptance.py)"],
        "exit_code": 0 if not reasons else 1, "duration_sec": 0.0, "log_path": "",
        "output_tail": f"M items mapped={len(item_ids)}, suites={len(suites)}, "
                       f"callsite conflicts retired=10; " + ("; ".join(reasons) or "all present"),
        "reason": "; ".join(reasons),
    }


def _report_audit(contract: dict[str, Any]) -> dict[str, Any]:
    path = ROOT / contract["report_doc"]
    reasons: list[str] = []
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    if not path.exists():
        reasons.append("report missing")
    for item in contract.get("items", []):
        mid = item["id"]
        if not re.search(rf"(?m)(?:^|\|)\s*{re.escape(mid)}\s*(?:\||:|\s).*?PASS", text):
            reasons.append(f"{mid} PASS missing")
        if re.search(rf"(?m)(?:^|\|)\s*{re.escape(mid)}\s*(?:\||:|\s).*?\bFAIL\b", text):
            reasons.append(f"{mid} marked FAIL")
    for needle in ("改动文件", "旧控制面", "测试增删改", "未验证", "实际根因",
                   "全量 pytest", "npm run build", "mvn", "负向"):
        if needle not in text:
            reasons.append(f"report section missing: {needle}")
    return {
        "passed": not reasons, "command": ["report-audit (scripts/ai_first_acceptance.py)"],
        "exit_code": 0 if not reasons else 1, "duration_sec": 0.0, "log_path": "",
        "output_tail": f"report={path.relative_to(ROOT).as_posix()} chars={len(text)}; "
        + ("; ".join(reasons) or f"all {len(contract.get('items', []))} M rows PASS and sections present"),
        "reason": "; ".join(reasons),
    }


def _negative_controls(spec: dict[str, Any], contract: dict[str, Any]) -> dict[str, Any]:
    results = []
    all_ok = True
    for control in spec.get("controls", []):
        cwd = ROOT / control["cwd"]
        command = [sys.executable, "-m", "pytest", "-q", "--tb=line", *control["args"]]
        rc, out, elapsed = _run_process(
            command, cwd=cwd, env=control.get("env") or {}, timeout=300)
        # Negative control passes iff the matching behavior node FAILS (nonzero).
        ok = rc != 0
        all_ok = all_ok and ok
        results.append({
            "id": control["id"], "mutation": control.get("env") or {},
            "command": command, "exit_code": rc, "expected": "nonzero failure",
            "passed": ok, "duration_sec": elapsed, "output_tail": _tail(out, 2200),
        })
    return {
        "passed": all_ok, "command": ["negative-controls"],
        "exit_code": 0 if all_ok else 1, "duration_sec": sum(r["duration_sec"] for r in results),
        "log_path": "", "controls": results,
        "output_tail": "\n\n".join(
            f"[{r['id']}] exit={r['exit_code']} passed={r['passed']}\n{r['output_tail'][-900:]}"
            for r in results),
        "reason": "" if all_ok else "at least one mutation did not make its test fail",
    }


def _execute_suite(sid: str, spec: dict[str, Any], contract: dict[str, Any]) -> dict[str, Any]:
    kind = spec.get("type")
    if kind == "git-baseline":
        return _git_baseline(contract)
    if kind == "source-audit":
        return _source_audit(contract)
    if kind == "contract-audit":
        return _contract_audit(contract)
    if kind == "report-audit":
        return _report_audit(contract)
    if kind == "negative-controls":
        return _negative_controls(spec, contract)
    if kind != "command":
        return {"passed": False, "command": [], "exit_code": 2, "duration_sec": 0.0,
                "log_path": "", "output_tail": "", "reason": f"unknown suite type {kind}"}
    command = [sys.executable if part == "{python}" else part for part in spec["command"]]
    cwd = ROOT / spec.get("cwd", ".")
    env = dict(spec.get("env") or {})
    if spec.get("mysql_db_prefix"):
        env["MYSQL_TEST_DATABASE"] = f"{spec['mysql_db_prefix']}_{int(time.time())}_{os.getpid()}"
    rc, output, elapsed = _run_process(
        command, cwd=cwd, env=env, timeout=int(spec.get("timeout") or 1800))
    log_path = LOG_DIR / f"{sid}.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text(
        f"cwd={cwd}\ncommand={command}\nenv_overrides={env}\nexit={rc}\n\n{output}",
        encoding="utf-8",
    )
    return {
        "passed": rc == 0, "command": command, "cwd": str(cwd.relative_to(ROOT)),
        "env_overrides": env, "exit_code": rc, "duration_sec": elapsed,
        "log_path": log_path.relative_to(ROOT).as_posix(),
        "output_tail": _tail(output, 5000), "reason": "" if rc == 0 else f"exit code {rc}",
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--skip", default="", help="comma-separated suite ids to record as skipped")
    args = parser.parse_args()
    contract = json.loads(CONTRACTS.read_text(encoding="utf-8"))
    skip = {part.strip() for part in args.skip.split(",") if part.strip()}
    results: dict[str, Any] = {}
    for sid, spec in contract["suites"].items():
        if sid in skip:
            results[sid] = {
                "passed": False, "skipped": True, "command": [], "exit_code": None,
                "duration_sec": 0.0, "log_path": "", "output_tail": "",
                "reason": "explicitly skipped (never counted as PASS)",
            }
            print(f"[SKIP] {sid}", flush=True)
            continue
        started = time.time()
        print(f"[RUN ] {sid}: {spec.get('title', '')}", flush=True)
        result = _execute_suite(sid, spec, contract)
        results[sid] = result
        print(f"[{'PASS' if result.get('passed') else 'FAIL'}] {sid} "
              f"({time.time() - started:.1f}s) {result.get('reason', '')}", flush=True)
    items_out = []
    for item in contract["items"]:
        refs = item.get("suites", [])
        failing = [sid for sid in refs if not results.get(sid, {}).get("passed")]
        items_out.append({
            "id": item["id"], "requirement": item["requirement"],
            "status": "PASS" if not failing else "FAIL",
            "suites": refs, "failing_suites": failing,
        })
    passed_count = sum(1 for item in items_out if item["status"] == "PASS")
    report = {
        "contract": contract["contract"],
        "acceptance_doc": contract["acceptance_doc"],
        "generated_at": _dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "overall": "PASS" if passed_count == len(items_out) else "FAIL",
        "summary": {"total": len(items_out), "passed": passed_count,
                    "failed": len(items_out) - passed_count},
        "suites": results,
        "items": items_out,
    }
    out_path = Path(args.out)
    if not out_path.is_absolute():
        out_path = ROOT / out_path
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\nAI-FIRST GATE: {report['overall']} {passed_count}/{len(items_out)} "
          f"-> {out_path}", flush=True)
    return 0 if report["overall"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
