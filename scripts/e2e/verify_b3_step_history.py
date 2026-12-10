#!/usr/bin/env python
"""B3（N-39）真栈验收探针：跨步占位符摘要落 task_context + 重启 `aias-ai` 后续跑。

对应验收 A3-2 / A3-3 / A3-4（宿主侧操作 + 容器内探针）：

  1. 暂停 runtime worker（`/tmp/runtime.pause`）→ 建一个**真**任务（后端 API，带登录 token）
  2. `_b3_step_history_probe.py fill`：容器内连跑 5 步（每步不同 URL）
  3. A3-2：`SELECT context FROM task_context WHERE task_id=...` → `context.step_history`
     存在、条数 ≤20、每条 ≤2KB
  4. `docker restart aias-ai` + 等 healthy → 进程内存缓存确实没了
  5. `_b3_step_history_probe.py resume`：第 6 步用 `{{step4.url}}`（必须解析成第 4 步真实 URL）；
     第 7 步用 `{{step99.url}}`（越界，必须显式 placeholder_undefined）
  6. 停任务 + 恢复 worker + 落证据 `docs/evidence/repair/b3/restart-resume.json`

用法（宿主，需 docker + 后端可登录）：
    python scripts/e2e/verify_b3_step_history.py [--keep] [--no-restart]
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
MYSQL_CONTAINER = "aias-mysql"
TARGET = "http://aias-backend:8080/actuator/health"
PAUSE_FILE = "/tmp/runtime.pause"
PROBE_LOCAL = ROOT / "scripts" / "e2e" / "_b3_step_history_probe.py"
PROBE_REMOTE = "/tmp/_b3_step_history_probe.py"
OUT = ROOT / "docs" / "evidence" / "repair" / "b3" / "restart-resume.json"
PROBE_MARKER = "B3_PROBE_JSON="


def run(cmd: list[str], timeout: int = 300) -> tuple[int, str]:
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                          encoding="utf-8", errors="replace")
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def mysql_query(sql: str) -> str:
    """在 mysql 容器里执行一条 SQL（SQL 走环境变量，避免二次转义）。"""
    docker = ["docker", "exec", "-e", f"B3_SQL={sql}", MYSQL_CONTAINER, "sh", "-lc",
              'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -N -B aias -e "$B3_SQL"']
    code, out = run(docker, timeout=120)
    lines = [line for line in out.splitlines()
             if "Using a password on the command line" not in line]
    return "\n".join(lines).strip()


def probe(task_id: str, mode: str) -> dict:
    code, out = run(["docker", "exec", AI_CONTAINER, "python", PROBE_REMOTE, task_id, mode],
                    timeout=600)
    line = next((item for item in out.splitlines() if item.startswith(PROBE_MARKER)), "")
    if not line:
        raise RuntimeError(f"探针没有输出（mode={mode}）：{out[:1200]}")
    return json.loads(line[len(PROBE_MARKER):])


def wait_healthy(timeout: int = 180) -> str:
    deadline = time.time() + timeout
    status = ""
    while time.time() < deadline:
        code, out = run(["docker", "inspect", "-f", "{{.State.Health.Status}}", AI_CONTAINER],
                        timeout=60)
        status = out.strip().splitlines()[-1] if out.strip() else ""
        if status == "healthy":
            return status
        time.sleep(3)
    return status or "unknown"


def _as_context(raw: str) -> dict:
    """mysql -N -B 输出的一行长 JSON → dict（解析不了就按空处理，让 checks 报 False）。"""
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def step_history_summary(context: dict | None) -> dict:
    entries = (context or {}).get("step_history")
    entries = entries if isinstance(entries, list) else []
    sizes = [len(json.dumps(item, ensure_ascii=False).encode("utf-8")) for item in entries]
    return {
        "count": len(entries),
        "steps": [item.get("step") for item in entries],
        "max_entry_bytes": max(sizes) if sizes else 0,
        "entries": entries,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep", action="store_true", help="不清理任务（默认 stop）")
    parser.add_argument("--no-restart", action="store_true", help="不重启 aias-ai（调试用）")
    args = parser.parse_args()

    evidence: dict = {"batch": "B3", "what": "N-39 跨步占位符摘要落 task_context + 重启可续",
                      "started": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "checks": {}}
    task_id = ""
    paused = False
    try:
        code, out = run(["docker", "exec", AI_CONTAINER, "touch", PAUSE_FILE], timeout=60)
        paused = code == 0
        print(f"[1/6] worker 暂停={paused}")

        with httpx.Client(base_url=BACKEND, timeout=30, trust_env=False) as client:
            token, _pw = login_with_bootstrap(client)
            if not token:
                print("[BLOCKED] 登录失败，无法造任务")
                return 1
            resp = client.post("/api/v1/tasks", headers={"Authorization": f"Bearer {token}"},
                               json={
                                   "target": TARGET, "mode": "pentest",
                                   "scope": {"allow_hosts": ["aias-backend", "127.0.0.1"]},
                                   "authorizationRef": f"E2E-B3-N39-{int(time.time())}",
                               })
            task_id = str((((resp.json() or {}).get("data") or {}).get("taskId")) or "")
            if not task_id:
                print(f"[BLOCKED] 建任务失败：{resp.text[:300]}")
                return 1
            print(f"[2/6] task={task_id}")
            evidence["task_id"] = task_id

            code, out = run(["docker", "cp", str(PROBE_LOCAL), f"{AI_CONTAINER}:{PROBE_REMOTE}"])
            if code != 0:
                print(f"[FAIL] copy probe 失败：{out[:300]}")
                return 1

            before = probe(task_id, "fill")
            evidence["before_restart"] = before
            print(f"[3/6] fill 完成：steps="
                  f"{[item.get('status') for item in before.get('steps', [])]}")

            context_json = mysql_query(
                f"select context from task_context where task_id='{task_id}'")
            history_before = step_history_summary(_as_context(context_json))
            evidence["a3_2_sql"] = {
                "query": f"SELECT context FROM task_context WHERE task_id='{task_id}'",
                "raw_len": len(context_json),
                "step_history": history_before,
                "sizes_ok": history_before["max_entry_bytes"] <= 2048,
            }
            (OUT.parent / "task-context-before-restart.json").write_text(
                context_json, encoding="utf-8")
            print(f"[4/6] A3-2：step_history 条数={history_before['count']} "
                  f"步号={history_before['steps']} 单条最大={history_before['max_entry_bytes']}B")

            if not args.no_restart:
                code, out = run(["docker", "restart", AI_CONTAINER], timeout=180)
                print(f"[5/6] docker restart {AI_CONTAINER} -> code={code}")
                evidence["restart"] = {"command": f"docker restart {AI_CONTAINER}",
                                       "exit": code, "health": wait_healthy()}
            else:
                evidence["restart"] = {"command": "skipped", "health": "unchanged"}

            after = probe(task_id, "resume")
            evidence["after_restart"] = after
            context_json_after = mysql_query(
                f"select context from task_context where task_id='{task_id}'")
            (OUT.parent / "task-context-after-restart.json").write_text(
                context_json_after, encoding="utf-8")
            evidence["a3_2_sql_after"] = step_history_summary(_as_context(context_json_after))

            if not args.keep:
                client.post(f"/api/v1/tasks/{task_id}/stop",
                            headers={"Authorization": f"Bearer {token}"},
                            json={"reason": "B3 N-39 restart-resume probe finished"})
    finally:
        if paused:
            run(["docker", "exec", AI_CONTAINER, "rm", "-f", PAUSE_FILE], timeout=60)

    steps = (evidence.get("after_restart") or {}).get("steps") or []
    resume = steps[0] if steps else {}
    overflow = steps[1] if len(steps) > 1 else {}
    before_entries = {int(item.get("step")): item
                      for item in (evidence.get("before_restart") or {}).get("step_history") or []}
    step4_url = str((before_entries.get(4) or {}).get("url") or "")
    resolved = [item for item in (resume.get("placeholders_resolved") or [])
                if str(item.get("placeholder", "")).startswith("step4")]
    checks = {
        "a3_2_step_history_present": bool((evidence.get("a3_2_sql") or {})
                                          .get("step_history", {}).get("count")),
        "a3_2_count_within_20": 0 < int((evidence.get("a3_2_sql") or {})
                                        .get("step_history", {}).get("count", 0)) <= 20,
        "a3_2_each_entry_le_2kb": bool((evidence.get("a3_2_sql") or {}).get("sizes_ok")),
        "a3_2_tried_actions_coexist": "tried_actions" in (
            (evidence.get("before_restart") or {}).get("context_keys") or []),
        "a3_3_restart_healthy": (evidence.get("restart") or {}).get("health") == "healthy",
        "a3_3_step4_url_recorded": bool(step4_url),
        "a3_3_placeholder_resolved": bool(resolved) and str(resolved[0].get("value")) == step4_url,
        "a3_3_request_hit_that_url": str(resume.get("data_url") or "") == step4_url,
        "a3_3_no_undefined": resume.get("error") in (None, ""),
        "a3_4_overflow_is_undefined": overflow.get("error") == "placeholder_undefined",
        "a3_4_overflow_has_available": bool(overflow.get("available")),
    }
    payload = {
        **evidence,
        "checks": checks,
        "step4_url": step4_url,
        "resume": resume,
        "overflow": overflow,
        "finished": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str),
                   encoding="utf-8")
    ok = all(checks.values())
    print(json.dumps({"task_id": task_id, "checks": checks,
                      "resume": {k: resume.get(k) for k in
                                 ("error", "data_url", "placeholders_resolved")},
                      "overflow": {k: overflow.get(k) for k in ("error", "available")}},
                     ensure_ascii=False, indent=2, default=str))
    print(f"[{'PASS' if ok else 'FAIL'}] B3 evidence -> {OUT.as_posix()}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
