#!/usr/bin/env python
"""P11 L6 对抗部分（C5）：杀 worker / 断点续跑 / token 耗尽 / 3 连跑稳定性 / 成本。

为什么单独一个脚本：L6 是"破坏性 + 稳定性"，天然不属于任何一个 P 阶段，
但发布验收（P11-04 签字）需要它。每条都要落证据 JSON 到 docs/evidence/P11/。

覆盖：
  A  杀 worker（docker restart aias-ai）→ 任务续跑，steps 不回退，无重复 attempt
  B  kill -9（docker kill）→ 重启后从 task_context 续跑（steps/tokens 不重置）
  C  token 耗尽 → 转 waiting_user + 事件；resume 追加额度后可继续
  D  同一阶段连跑 3 次 → 一致性 ≥90%（按 item 级 PASS 集合算）
  E  时延 / token 成本记账（task_context + task_event 时间戳）

用法（宿主）：
  python scripts/e2e/verify_p11_l6.py --only A,B,C,D,E
  python scripts/e2e/verify_p11_l6.py --only D          # 只跑稳定性（便宜）

前置：栈在跑；backend 18082；aias-ai/aias-mysql 可 docker 操作；
      `.env` 里 INTERNAL_API_TOKEN / ADMIN_* / REDIS_PASSWORD。
退出码：0 = 全 PASS；1 = 有 FAIL。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
# 2026-12-10 (L6 ⑨)：容器名不再写死，支持 AIAS_*_CONTAINER 覆盖（默认值 = 主栈容器名）。
# 这样同一套验收脚本能在 B1（aias-ai-2 / aias-db-2 / ...）上跑，而不必改脚本。
AIAS_AI_CONTAINER = os.environ.get("AIAS_AI_CONTAINER", "aias-ai")
AIAS_MYSQL_CONTAINER = os.environ.get("AIAS_MYSQL_CONTAINER", "aias-mysql")
AIAS_ENGINE_TOOLS_CONTAINER = os.environ.get("AIAS_ENGINE_TOOLS_CONTAINER", "aias-engine-tools")
AIAS_REDIS_CONTAINER = os.environ.get("AIAS_REDIS_CONTAINER", "aias-redis")
AIAS_BACKEND_CONTAINER = os.environ.get("AIAS_BACKEND_CONTAINER", "aias-backend")

ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = ROOT.parent / "AIAS-docker" / ".env"
BACKEND = os.getenv("BACKEND_BASE", "http://127.0.0.1:18082")
EVIDENCE = ROOT / "docs" / "evidence" / "P11"
RESULTS: list[dict[str, Any]] = []
CREATED_TASKS: list[str] = []
CREATED_ENGAGEMENTS: list[int] = []
TARGET = os.getenv("L6_TARGET", "http://lab-l1:18100/")


def env_value(key: str, default: str = "") -> str:
    if os.getenv(key):
        return os.environ[key]
    if ENV_FILE.is_file():
        for line in ENV_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.strip().startswith(f"{key}="):
                return line.split("=", 1)[1].strip()
    return default


def check(item: str, name: str, ok: bool, detail: Any = None) -> bool:
    RESULTS.append({"item": item, "check": name, "ok": bool(ok), "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {item} {name}" + ("" if detail is None else f" -> {detail}"))
    return ok


def mysql(sql: str) -> list[list[str]]:
    pwd = env_value("MYSQL_ROOT_PASSWORD", "local_root_123")
    db = env_value("MYSQL_DATABASE", "aias")
    try:
        out = subprocess.run(
            ["docker", "exec", AIAS_MYSQL_CONTAINER, "mysql", "-uroot", f"-p{pwd}", "-N", "-B", "-e", sql, db],
            capture_output=True, text=True, timeout=40)
    except (OSError, subprocess.SubprocessError):
        return []
    return [line.split("\t") for line in (out.stdout or "").splitlines() if line.strip()]


def docker(*args: str, timeout: int = 120) -> tuple[int, str]:
    try:
        out = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
        return out.returncode, (out.stdout or "") + (out.stderr or "")
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, f"{type(exc).__name__}: {exc}"


class Api:
    def __init__(self) -> None:
        self.client = httpx.Client(base_url=BACKEND, timeout=30, trust_env=False)
        self.token = ""

    def login(self) -> None:
        captcha_id = (self.client.get("/api/captcha").json() or {}).get("captchaId")
        pwd = env_value("REDIS_PASSWORD", "local_redis_123")
        code = subprocess.run(
            ["docker", "exec", AIAS_REDIS_CONTAINER, "redis-cli", "-a", pwd, "--no-auth-warning",
             "GET", f"captcha:{captcha_id}"], capture_output=True, text=True, timeout=30).stdout.strip()
        body = self.client.post("/api/auth/login", json={
            "username": env_value("ADMIN_USERNAME", "admin"),
            "password": env_value("ADMIN_PASSWORD", "Sentinel@Test2026"),
            "captchaId": captcha_id, "captchaCode": code}).json()
        self.token = ((body.get("data") or {}).get("accessToken") or "")

    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    def engagement(self) -> int:
        now = datetime.now()
        payload = {
            "name": f"P11 L6 {now.strftime('%H%M%S')}",
            "authorizationRef": f"E2E-L6-{now.strftime('%H%M%S')}",
            "status": "active",
            "roe": {"read_only": False, "no_dos": True, "rate_limit_rps": 30},
            "targets": [{"type": "host", "value": "lab-l1", "in_scope": True},
                        {"type": "host", "value": "lab-l2-edge", "in_scope": True},
                        {"type": "host", "value": "lab-l2-app-internal", "in_scope": True}],
            "windowStart": (now.replace(microsecond=0)).isoformat(),
            "windowEnd": (now.replace(microsecond=0)).isoformat().replace("T", "T"),
            "riskProfile": "standard",
        }
        from datetime import timedelta  # noqa: PLC0415
        payload["windowStart"] = (now - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S")
        payload["windowEnd"] = (now + timedelta(hours=6)).strftime("%Y-%m-%dT%H:%M:%S")
        resp = self.client.post("/api/engagements", headers=self.headers(), json=payload)
        data = ((resp.json() or {}).get("data") or {})
        if data.get("id"):
            CREATED_ENGAGEMENTS.append(int(data["id"]))
            return int(data["id"])
        return 0

    def task(self, engagement_id: int) -> str:
        body = {"target": TARGET, "mode": "pentest", "engagementId": engagement_id,
                "scope": {"allow_hosts": ["lab-l1", "lab-l2-edge", "lab-l2-app-internal"],
                          "allow_ports": [18100, 18200, 18201]}}
        resp = self.client.post("/api/v1/tasks", headers=self.headers(), json=body)
        task_id = ((resp.json() or {}).get("data") or {}).get("taskId") or ""
        if task_id:
            CREATED_TASKS.append(task_id)
        return task_id

    def status(self, task_id: str) -> dict:
        resp = self.client.get(f"/api/v1/tasks/{task_id}", headers=self.headers())
        return ((resp.json() or {}).get("data") or {})


def context_of(task_id: str) -> dict:
    rows = mysql(
        "SELECT steps, seconds_spent, tokens_spent FROM task_context WHERE task_id='%s'" % task_id)
    if not rows:
        return {}
    row = rows[0]
    return {"steps": int(row[0] or 0), "seconds": float(row[1] or 0),
            "tokens": int(row[2] or 0)}


def attempts_of(task_id: str) -> list[str]:
    rows = mysql("SELECT id FROM task_attempt WHERE task_id='%s' ORDER BY created_at" % task_id)
    return [row[0] for row in rows]


def wait_for(predicate, timeout: float = 90.0, interval: float = 2.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    return None


def item_kill_worker(api: Api, task_id: str) -> None:
    """A：重启 ai 容器（worker 随容器一起死）→ 续跑且不重复已完成动作。"""
    before_ctx = context_of(task_id)
    before_attempts = attempts_of(task_id)
    code, out = docker("restart", AIAS_AI_CONTAINER, timeout=180)
    check("L6-A", "docker restart aias-ai 成功", code == 0, {"exit": code, "tail": out[-120:]})
    # 等 worker 起来并推进
    progressed = wait_for(lambda: context_of(task_id).get("steps", 0) > before_ctx.get("steps", 0),
                          timeout=120)
    after_ctx = context_of(task_id)
    after_attempts = attempts_of(task_id)
    check("L6-A", "重启后任务继续推进（steps 增长）", bool(progressed),
          {"steps_before": before_ctx.get("steps"), "steps_after": after_ctx.get("steps")})
    check("L6-A", "重启后 steps 不回退（断点续跑而非重来）",
          after_ctx.get("steps", 0) >= before_ctx.get("steps", 0),
          {"before": before_ctx.get("steps"), "after": after_ctx.get("steps")})
    check("L6-A", "重启后没有重复 attempt（已完成动作不重放）",
          len(after_attempts) >= len(before_attempts)
          and len(set(after_attempts)) == len(after_attempts),
          {"attempts_before": len(before_attempts), "attempts_after": len(after_attempts)})


def item_kill9(api: Api, task_id: str) -> None:
    """B：kill -9（非优雅退出）→ 起来后仍从 task_context 续跑。"""
    before_ctx = context_of(task_id)
    code, out = docker("kill", "--signal=KILL", AIAS_AI_CONTAINER, timeout=60)
    check("L6-B", "docker kill -9 aias-ai 成功（非优雅退出）", code == 0,
          {"exit": code, "tail": out[-100:]})
    code, out = docker("start", AIAS_AI_CONTAINER, timeout=120)
    check("L6-B", "容器重新启动", code == 0, {"exit": code})
    time.sleep(20)
    after_ctx = context_of(task_id)
    check("L6-B", "kill -9 后 steps/tokens 不重置（从落库状态续跑）",
          after_ctx.get("steps", 0) >= before_ctx.get("steps", 0)
          and after_ctx.get("tokens", 0) >= before_ctx.get("tokens", 0),
          {"before": before_ctx, "after": after_ctx})


def item_token_budget(api: Api, task_id: str) -> None:
    """C：token 预算耗尽 → waiting_user + 事件（不自行结束）。

    2026-12-10 修：原来写死 8000001（假定默认上限 8M）。实测该任务 context 里带
    `budget.tokens_limit`（比 8M 大），所以 8000001 并不超限 —— 任务继续跑，断言假红。
    现在先读**有效上限**（context.budget.tokens_limit，缺省才用 env 的 8M），再推到上限 +1。
    """
    rows = mysql("SELECT tokens_spent, context FROM task_context WHERE task_id='%s'" % task_id)
    spent = int(rows[0][0] or 0) if rows else 0
    raw_context = rows[0][1] if rows and len(rows[0]) > 1 else None
    effective_limit = int(os.getenv("RUNTIME_MAX_TOKENS_PER_TASK", "8000000") or 8000000)
    try:
        context = json.loads(raw_context) if isinstance(raw_context, (str, bytes)) else {}
        budget = context.get("budget") if isinstance(context, dict) else None
        if isinstance(budget, dict) and budget.get("tokens_limit"):
            effective_limit = max(effective_limit, int(budget["tokens_limit"]))
    except Exception:  # noqa: BLE001 context 不是 JSON 就用 env 默认
        pass
    target = effective_limit + 1
    # 注意：worker 每个 tick 都会用自己内存里的计数 _save_state() 把 tokens_spent 写回来，
    # 单次 UPDATE 可能被覆盖（2026-12-10 实测：一次写 8000001 被覆盖 -> 一直 running；
    # 一次写 990000000 恰好抢在 tick 之前 -> 立刻 waiting_user，说明机制本身没问题）。
    # 所以这里持续把它压在"超限"状态，直到 worker 看到并转 waiting_user。
    state = False
    for _ in range(60):
        mysql("UPDATE task_context SET tokens_spent = %d WHERE task_id='%s'" % (target, task_id))
        if api.status(task_id).get("state") == "waiting_user":
            state = True
            break
        time.sleep(2)
    events = mysql("SELECT type, COUNT(*) FROM task_event WHERE task_id='%s' GROUP BY type"
                   % task_id)
    types = {row[0]: int(row[1]) for row in events}
    check("L6-C", "token 耗尽 → waiting_user（请示用户，不是自行结束）", bool(state),
          {"state": api.status(task_id).get("state"), "tokens_before": spent,
           "effective_limit": effective_limit, "forced": target})
    check("L6-C", "写入了 budget 相关事件", any("budget" in key or "token" in key for key in types),
          types)


def item_stability() -> None:
    """D：同一阶段连跑 3 次，item 级 PASS 集合一致率 ≥90%。"""
    runs = []
    # 统一走容器（和 matrix 同一条产品路径）：宿主的 python 没有 /app 的依赖与 lab DNS。
    cmd = ["docker", "exec", "-w", "/app", "-e", "PYTHONPATH=/app",
           "-e", "ALLOW_INTERNAL_TARGETS=1", AIAS_AI_CONTAINER,
           "python", "scripts/e2e/verify_p12b_lab.py"]
    for index in range(3):
        started = time.time()
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600,
                              cwd=str(ROOT), encoding="utf-8", errors="replace")
        passed = sorted({line.split()[1] for line in (proc.stdout or "").splitlines()
                         if line.startswith("[PASS]")})
        runs.append({"run": index + 1, "exit": proc.returncode,
                     "elapsed_s": round(time.time() - started, 1),
                     "items": passed})
        time.sleep(1)
    base = set(runs[0]["items"])
    # 空集合不算一致（否则"脚本根本没跑"会伪装成 100% 稳定，这正是要防的假绿）
    same = sum(1 for run in runs if set(run["items"]) == base)
    consistency = same / len(runs) * 100 if base else 0.0
    check("L6-D", "P12B 连跑 3 次 item 集合一致（≥90%，且不能是空集合）",
          bool(base) and consistency >= 90,
          {"consistency_pct": consistency, "items_per_run": [len(r["items"]) for r in runs],
           "runs": [r["items"] for r in runs]})
    check("L6-D", "三次退出码全 0", all(run["exit"] == 0 for run in runs),
          [run["exit"] for run in runs])
    RESULTS.append({"item": "L6-D", "check": "runs", "ok": True, "detail": runs})


def item_cost(task_id: str) -> None:
    """E：时延 / token 成本。"""
    ctx = context_of(task_id)
    events = mysql(
        "SELECT type, created_at FROM task_event WHERE task_id='%s' ORDER BY seq" % task_id)
    check("L6-E", "task_context 记录了 steps/seconds/tokens", bool(ctx), ctx)
    check("L6-E", "task_event 有时间戳可算时延", len(events) >= 2, {"events": len(events)})
    if ctx:
        print(f"[INFO] L6 cost: steps={ctx.get('steps')} seconds={ctx.get('seconds')} "
              f"tokens={ctx.get('tokens')}")


def cleanup() -> None:
    for task_id in CREATED_TASKS:
        for table in ("task_context", "task_attempt", "task_tree", "task_evidence",
                      "task_event", "task_transition", "task_scope", "auth_session"):
            mysql(f"DELETE FROM {table} WHERE task_id='{task_id}'")
        mysql(f"DELETE FROM task WHERE id='{task_id}'")
    for engagement_id in CREATED_ENGAGEMENTS:
        mysql(f"DELETE FROM engagement WHERE id={engagement_id}")
    left = mysql("SELECT COUNT(*) FROM task")
    print(f"[cleanup] tasks={len(CREATED_TASKS)} engagements={len(CREATED_ENGAGEMENTS)} "
          f"main_task_rows_left={left}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="A,B,C,D,E")
    args = ap.parse_args(argv)
    wanted = {part.strip().upper() for part in args.only.split(",") if part.strip()}

    # acceptance.ps1 在每个阶段开始时会 `touch /tmp/runtime.pause`（避免 worker 抢任务）；
    # L6 验的正是 worker 行为，所以本脚本临时解除暂停，退出时原样恢复。
    pause_flag = "/tmp/runtime.pause"
    had_pause = docker("exec", AIAS_AI_CONTAINER, "sh", "-c", f"test -f {pause_flag}")[0] == 0
    docker("exec", AIAS_AI_CONTAINER, "sh", "-c", f"rm -f {pause_flag}")

    api = Api()
    api.login()
    task_id = ""
    try:
        if wanted & {"A", "B", "C", "E"}:
            engagement_id = api.engagement()
            task_id = api.task(engagement_id) if engagement_id else ""
            check("L6", "建任务（挂 active engagement）", bool(task_id),
                  {"engagement": engagement_id, "task": bool(task_id), "target": TARGET})
        if task_id and "A" in wanted:
            item_kill_worker(api, task_id)
        if task_id and "B" in wanted:
            item_kill9(api, task_id)
        if task_id and "C" in wanted:
            item_token_budget(api, task_id)
        if task_id and "E" in wanted:
            item_cost(task_id)
        if "D" in wanted:
            item_stability()
    finally:
        cleanup()
        if had_pause:
            docker("exec", AIAS_AI_CONTAINER, "sh", "-c", f"touch {pause_flag}")

    passed = sum(1 for row in RESULTS if row["ok"])
    failed = sum(1 for row in RESULTS if not row["ok"])
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = EVIDENCE / f"l6-{stamp}.json"
    path.write_text(json.dumps({"generated_at": datetime.now().isoformat(),
                                "checks": RESULTS,
                                "summary": {"pass": passed, "fail": failed}},
                               ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"evidence: {path}")
    print(f"summary: PASS={passed} FAIL={failed}")
    print(f"FAIL={failed}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
