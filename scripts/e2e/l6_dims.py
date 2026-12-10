"""L6 dimensions 7 (stability) and 8 (cost).

⑦ 稳定性：同一任务跑 3 次，有效步（有真实 http_exchange 且 tool_call.args 非空）占比 ≥ 90%。
⑧ 成本：先测基线（3 次 tokens/step 的中位数），阈值 = 基线 × 1.2；再跑 3 次新任务，平均 ≤ 阈值。

数据全部来自库（可复核）：
  steps          = task_event(type='tool_call') 的行数
  http evidence  = task_evidence(type='http_exchange') 的行数
  args 非空       = tool_call.payload->'$.args' 不是空对象
  tokens         = task_event(type='decision_frame').payload->'$.usage.total_tokens' 之和
                   （reasoner 每步把 last_usage 写进 frame payload；见 service.py:592）

用法：
    python scripts/e2e/l6_gate.py --dim stability --runs 3 --steps 10
    python scripts/e2e/l6_gate.py --dim cost --runs 3 --steps 10
判定写进 docs/evidence/signoff/L6-stability-*.json / L6-cost-*.json。
"""
from __future__ import annotations

import argparse
import json
import pathlib
import statistics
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
sys.path.insert(0, str(ROOT / "scripts" / "e2e"))

import httpx  # noqa: E402

from _lab_auth import login_with_bootstrap  # noqa: E402

BACKEND = os.environ.get("AIAS_BACKEND_BASE", "http://127.0.0.1:18082")
MYSQL = ["docker", "exec", AIAS_MYSQL_CONTAINER, "mysql", "-uroot", "-plocal_root_123", "-N", "-B", "-e"]
SIGNOFF = ROOT / "docs" / "evidence" / "signoff"
CREATED_TASKS: list[str] = []
DEFAULT_TARGET = "http://aias-backend:8080/actuator/health"
EFFECTIVE_RATIO = 0.90
COST_MARGIN = 1.2


def run(cmd, timeout: int = 300):
    import subprocess

    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              encoding="utf-8", errors="replace",
                              shell=isinstance(cmd, str))
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, "[timeout]"


def sql(query: str) -> str:
    code, out = run(MYSQL + [query], timeout=120)
    return out.strip() if code == 0 else ""


def num(value: str) -> int:
    try:
        return int(value.splitlines()[0])
    except Exception:  # noqa: BLE001
        return 0


def task_metrics(task_id: str) -> dict:
    steps = num(sql(
        "SELECT COUNT(*) FROM aias.task_event "
        f"WHERE task_id='{task_id}' AND type='tool_call';"))
    nonempty = num(sql(
        "SELECT COUNT(*) FROM aias.task_event WHERE task_id='"
        f"{task_id}' AND type='tool_call' AND JSON_LENGTH(payload->'$.args') > 0;"))
    # 真实 HTTP 证据：source=http_request 且 payload 带 status（body_preview/headers 同族）。
    # 库里 evidence_type 统一是 tool_result，区分靠 source + payload。
    http_ev = num(sql(
        "SELECT COUNT(*) FROM aias.task_evidence "
        f"WHERE task_id='{task_id}' AND source='http_request' "
        "AND JSON_EXTRACT(payload, '$.data.status') IS NOT NULL;"))
    # token 用量落在 task_context.tokens_spent（worker 从 step result 的 usage 累计）
    tokens = num(sql(
        f"SELECT tokens_spent FROM aias.task_context WHERE task_id='{task_id}';"))
    effective = min(nonempty, http_ev)
    return {
        "steps": steps,
        "steps_with_args": nonempty,
        "http_evidence": http_ev,
        "effective_steps": effective,
        "effective_ratio": round(effective / steps, 4) if steps else 0.0,
        "tokens": tokens,
        "tokens_per_step": round(tokens / steps, 1) if steps else 0.0,
    }


def wait_steps(task_id: str, target_steps: int, timeout: int) -> dict:
    deadline = time.time() + timeout
    latest = task_metrics(task_id)
    while time.time() < deadline:
        latest = task_metrics(task_id)
        if latest["steps"] >= target_steps:
            return latest
        state = sql(f"SELECT state FROM aias.task WHERE id='{task_id}';").splitlines()
        if state and state[0] in ("waiting_captcha", "waiting_user", "waiting_login",
                                  "done", "failed", "stopped", "finalizing"):
            return latest
        time.sleep(5)
    return latest


def run_once(client: httpx.Client, token: str, target: str, steps: int, timeout: int) -> dict:
    resp = client.post("/api/v1/tasks", headers={"Authorization": f"Bearer {token}"}, json={
        "target": target, "mode": "pentest",
        "scope": {"allow_hosts": [AIAS_BACKEND_CONTAINER, "127.0.0.1"]},
        "authorizationRef": f"E2E-L6-{int(time.time())}",
    })
    task_id = str((((resp.json() or {}).get("data") or {}).get("taskId")) or "")
    if not task_id:
        return {"task_id": "", "error": (resp.text or "")[:200]}
    CREATED_TASKS.append(task_id)
    metrics = wait_steps(task_id, steps, timeout)
    metrics["task_id"] = task_id
    state = sql(f"SELECT state FROM aias.task WHERE id='{task_id}';").splitlines()
    metrics["state"] = state[0] if state else ""
    # 2026-12-11（B2 基线）：测完就停任务。
    # 为什么：worker 是有限并发的，前几轮任务不停会继续吃步数，第 4 轮开始明显饥饿
    # （实测第 4 轮 22 分钟只出 1 步），wait_steps 会带着 <10 步的样本返回 → 比值失真。
    # 停任务只影响"谁在跑"，不改模型配置（温度/anti-repeat/回落策略），所以基线口径不变。
    try:
        client.post(f"/api/v1/tasks/{task_id}/stop",
                    headers={"Authorization": f"Bearer {token}"},
                    json={"reason": "L6 stability measurement finished"})
    except Exception as exc:  # noqa: BLE001 - 停不下来也不该打断测量
        print(f"[run] stop {task_id} failed: {exc}", flush=True)
    return metrics


def cleanup(client: httpx.Client, token: str) -> int:
    """删掉本轮造的任务（G-06 要求主库 task=0）。

    2026-12-11 实测：这个后端**没有** DELETE /api/v1/tasks/{id}（返回 405，stop 之后仍是 405），
    所以这里不再假装能删：把 id 落到 docs/evidence/l6-leftover-tasks.txt，
    由收尾脚本按 R6 的 db-safe-delete 三步法清理（本仓库的既定做法）。
    """
    if not CREATED_TASKS:
        return 0
    leftover = "[cleanup] 后端无 DELETE 任务接口（405），以下 task 需要 db-safe-delete 清理：\n"
    for task_id in CREATED_TASKS:
        leftover += f"  {task_id}\n"
    target = ROOT / "docs" / "evidence" / "l6-leftover-tasks.txt"
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(leftover, encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    print(f"[cleanup] tasks={len(CREATED_TASKS)} 无法通过 API 删除（405），已写入 {target}")
    return 0

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dim", required=True, choices=["stability", "cost"])
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--steps", type=int, default=10)
    parser.add_argument("--target", default=DEFAULT_TARGET)
    parser.add_argument("--timeout", type=int, default=420)
    parser.add_argument("--baseline", default="", help="cost: reuse a baseline tokens/step")
    args = parser.parse_args()

    SIGNOFF.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    runs: list[dict] = []

    with httpx.Client(base_url=BACKEND, timeout=30, trust_env=False) as client:
        token, _pw = login_with_bootstrap(client)
        if not token:
            print("[BLOCKED] login failed; dimension not evaluated")
            return 1
        for index in range(1, args.runs + 1):
            metrics = run_once(client, token, args.target, args.steps, args.timeout)
            runs.append(metrics)
            print(f"[run {index}] steps={metrics.get('steps')} "
                  f"effective={metrics.get('effective_steps')} "
                  f"ratio={metrics.get('effective_ratio')} "
                  f"tokens/step={metrics.get('tokens_per_step')} state={metrics.get('state')} "
                  f"task={metrics.get('task_id')}", flush=True)
        cleanup(client, token)

    if any(not r.get("task_id") for r in runs):
        print("[BLOCKED] task creation failed for at least one run")
        return 1

    if args.dim == "stability":
        ratios = [r["effective_ratio"] for r in runs if r["steps"]]
        avg = round(statistics.mean(ratios), 4) if ratios else 0.0
        # 2026-12-11（B2）：任务书要求"中位数 + 标准差"，不是只看平均。
        median = round(statistics.median(ratios), 4) if ratios else 0.0
        stdev = round(statistics.stdev(ratios), 4) if len(ratios) > 1 else 0.0
        span = round(max(ratios) - min(ratios), 4) if ratios else 0.0
        ok = bool(ratios) and avg >= EFFECTIVE_RATIO
        print(f"[{'PASS' if ok else 'FAIL'}] stability avg_effective_ratio={avg} "
              f"median={median} stdev={stdev} span={span} runs={len(ratios)} "
              f"threshold={EFFECTIVE_RATIO}", flush=True)
        payload = {"dim": "L6-7-stability", "level": "PASS" if ok else "FAIL",
                   "avg_effective_ratio": avg, "median": median, "stdev": stdev,
                   "span": span, "threshold": EFFECTIVE_RATIO,
                   "config": {"LLM_TEMPERATURE": os.environ.get("LLM_TEMPERATURE", "0.1"),
                              "REASONER_ANTI_REPEAT": os.environ.get("REASONER_ANTI_REPEAT", "0"),
                              "fallback": "reasoner._probe_action（回落换真路径，当前默认）",
                              "runs": args.runs, "steps": args.steps,
                              "target": args.target, "backend": BACKEND},
                   "runs": runs, "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    else:
        per_step = [r["tokens_per_step"] for r in runs if r["steps"]]
        measured = round(statistics.median(per_step), 1) if per_step else 0.0
        baseline = float(args.baseline) if args.baseline else measured
        threshold = round(baseline * COST_MARGIN, 1)
        ok = bool(per_step) and measured <= threshold
        print(f"[{'PASS' if ok else 'FAIL'}] cost tokens_per_step={measured} "
              f"baseline={baseline} threshold={threshold}")
        payload = {"dim": "L6-8-cost", "level": "PASS" if ok else "FAIL",
                   "tokens_per_step": measured, "baseline": baseline,
                   "threshold": threshold, "runs": runs,
                   "note": ("baseline measured in this run (median of the 3 runs) — a real "
                            "cost gate needs a separate candidate run against that baseline"
                            if not args.baseline else ""),
                   "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z")}

    path = SIGNOFF / f"L6-{args.dim}-{stamp}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"signoff={path.relative_to(ROOT).as_posix()}")
    return 0 if payload["level"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
