#!/usr/bin/env python
"""B3 验收证据：一次**真实**的重复调用日志（duplicate_of + hint），不是单测桩。

做法：
  1. 用真实后端接口建一个任务（宿主侧，带登录 token）；
  2. 把 `_dup_step_probe.py` copy 进 aias-ai 容器，用容器内的 ReasoningRuntime 对同一任务
     连续执行两次**完全相同**的动作（tool_args 显式给定，不依赖模型）；
  3. 断言第二次被拒且返回 duplicate_of{step,action,result,diff} + hint；
  4. 落盘证据 JSON，并停掉任务（不留垃圾任务，G-06 要求 task=0）。

用法：
    python scripts/e2e/verify_l6_action_memory.py [--keep]
"""
from __future__ import annotations

import argparse
import json
import pathlib
import subprocess
import sys
import time

import httpx

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "e2e"))

from _lab_auth import login_with_bootstrap  # noqa: E402

BACKEND = "http://127.0.0.1:18082"
AI_CONTAINER = "aias-ai"
TARGET = "http://aias-backend:8080/actuator/health"
OUT = ROOT / "docs" / "evidence" / "l6-action-memory-duplicate.json"


def run(cmd: list[str], timeout: int = 180) -> tuple[int, str]:
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                          encoding="utf-8", errors="replace")
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep", action="store_true", help="不清理任务（调试用）")
    args = parser.parse_args()

    with httpx.Client(base_url=BACKEND, timeout=30, trust_env=False) as client:
        token, _pw = login_with_bootstrap(client)
        if not token:
            print("[BLOCKED] 登录失败，无法造任务")
            return 1
        resp = client.post("/api/v1/tasks", headers={"Authorization": f"Bearer {token}"}, json={
            "target": TARGET, "mode": "pentest",
            "scope": {"allow_hosts": ["aias-backend", "127.0.0.1"]},
            "authorizationRef": f"E2E-L6-DUP-{int(time.time())}",
        })
        task_id = str((((resp.json() or {}).get("data") or {}).get("taskId")) or "")
        if not task_id:
            print(f"[BLOCKED] 建任务失败：{resp.text[:200]}")
            return 1
        print(f"task={task_id}")

        code, out = run(["docker", "cp", str(ROOT / "scripts" / "e2e" / "_dup_step_probe.py"),
                         f"{AI_CONTAINER}:/tmp/_dup_step_probe.py"])
        if code != 0:
            print(f"[FAIL] copy probe 失败：{out[:300]}")
            return 1
        code, out = run(["docker", "exec", AI_CONTAINER, "python", "/tmp/_dup_step_probe.py",
                         task_id], timeout=240)
        marker = "DUP_PROBE_JSON="
        line = next((item for item in out.splitlines() if item.startswith(marker)), "")
        if not line:
            print(f"[FAIL] 探针没有输出：{out[:800]}")
            return 1
        probe = json.loads(line[len(marker):])

        if not args.keep:
            client.post(f"/api/v1/tasks/{task_id}/stop",
                        headers={"Authorization": f"Bearer {token}"},
                        json={"reason": "L6 duplicate probe finished"})

    second = (probe.get("second") or {})
    observation = second.get("observation") or {}
    note = observation.get("duplicate_of") or {}
    hint = observation.get("hint") or ""
    checks = {
        "second_rejected": bool(second.get("duplicate")),
        "error_is_duplicate": observation.get("error") == "duplicate fingerprint",
        "duplicate_of_has_step": isinstance(note.get("step"), int) and note.get("step", 0) >= 1,
        "duplicate_of_has_action": bool(note.get("action")),
        "duplicate_of_has_result": note.get("result") not in (None, ""),
        "duplicate_of_has_diff": bool(note.get("diff")),
        "hint_present": bool(hint),
        "tried_actions_recorded": bool(probe.get("tried_actions")),
    }
    payload = {
        "batch": "B3",
        "what": "真实重复调用日志（duplicate_of + hint）",
        "task_id": task_id,
        "checks": checks,
        "observation": observation,
        "tried_actions": probe.get("tried_actions"),
        "raw": probe,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    ok = all(checks.values())
    print(json.dumps({"checks": checks, "duplicate_of": note, "hint": hint},
                     ensure_ascii=False, indent=2))
    print(f"[{'PASS' if ok else 'FAIL'}] duplicate feedback evidence -> {OUT.as_posix()}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
