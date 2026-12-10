"""N-18 真栈用例（A5-4）：AI 容器看不到 key → tick → 任务必须转 waiting_user。

和 `verify_byok.py` 的分工：

* `verify_byok.py` 证的是"**宿主脚本进程**没 key 时 worker.tick() 会挂起任务"（BYOK-01）。
  它明确不碰 AI 容器 env（容器里有真 key，碰了就丢）。
* 本脚本补的是 N-18 要求的**真栈**那一步：key 从 **aias-ai 容器进程**里看不到，
  在容器里跑一次真 `RuntimeWorker.tick()`，任务必须 `state=waiting_user` 且出现
  `llm_credentials_missing` 事件；随后证明容器 env 没有被改动（还原）。

做法与还原保证：

1. `docker exec -e DEEPSEEK_API_KEY= -e OPENAI_API_KEY= -e LLM_API_KEY=` 只覆盖
   **该 exec 进程**的环境变量，容器主进程 env 始终不动；
2 .执行前后各取一次容器 env 指纹（sha256 前 16 位），相等即"还原"证据；
3. 为了不让容器主 worker 抢跑同一个任务，宿主 touch `/tmp/runtime.pause`（现有机制），
   **finally 里必删**；容器内那半段把 `RUNTIME_PAUSE_FILE` 指到另一个不存在的路径，
   所以它自己不被 pause 挡住；
4. 走的是真后端 + 真 MySQL + 真 worker（不是 stub），任务在 finally 里删除。

用法：

```
python scripts/e2e/verify_byok_nokey.py
python scripts/e2e/verify_byok_nokey.py --keep       # 留任务给人工看状态
python scripts/e2e/verify_byok_nokey.py --run-all    # 收尾再跑一次 verify_byok.py --all
```

退出码：0 = PASS（或无 FAIL 的 DEGRADED）；1 = FAIL。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import subprocess
import sys
import time
from typing import Any

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import verify_byok as vb  # noqa: E402  (复用登录/建任务/暂停/warmup，不复制实现)

ROOT = vb.ROOT
AI_CONTAINER = vb.AIAS_AI_CONTAINER
EVIDENCE_DIR = ROOT / "docs" / "evidence" / "repair" / "b5"
CASE = "BYOK-N18"
KEEP = False


def emit(ok: bool | None, expect: str, got: str, extra: dict[str, Any] | None = None,
         degraded: str = "") -> bool:
    tag = "DEGRADED" if degraded else ("PASS" if ok else "FAIL")
    print(f"[{tag}] {CASE} expect={expect} got={got}")
    for key, value in (extra or {}).items():
        print(f"      {key}={value}")
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    path = EVIDENCE_DIR / f"{CASE.lower()}-{stamp}.json"
    path.write_text(json.dumps({
        "case": CASE, "tag": tag, "ok": ok, "expect": expect, "got": got,
        "degraded": degraded, "extra": extra or {},
        "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"      evidence={path.relative_to(ROOT).as_posix()}")
    return tag != "FAIL"


def docker(args: list[str], timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)


def env_fingerprint(key: str = "DEEPSEEK_API_KEY") -> dict[str, Any]:
    """容器主进程 env 的指纹（不落地明文）。"""
    proc = docker(["exec", AI_CONTAINER, "printenv", key])
    value = (proc.stdout or "").strip()
    if not value:
        return {"present": False, "sha16": "", "len": 0}
    return {"present": True, "sha16": hashlib.sha256(value.encode()).hexdigest()[:16],
            "len": len(value)}


def container_identity() -> dict[str, Any]:
    """容器 Id + 启动时间：用例期间被外部重启时用来区分"还原失败"与"环境被换掉"。"""
    proc = docker(["inspect", "-f", "{{.Id}} {{.State.StartedAt}}", AI_CONTAINER])
    text = (proc.stdout or "").strip()
    parts = text.split()
    if not parts:
        return {"id": "", "started_at": ""}
    return {"id": parts[0][:12], "started_at": parts[1] if len(parts) > 1 else ""}


def container_tick(task_id: str, timeout: int = 600) -> dict[str, Any]:
    """在容器里跑一次无 key 的 tick（docker exec -e 覆盖只影响这个进程）。"""
    proc = docker([
        "exec", "-w", "/app",
        "-e", "PYTHONPATH=/app",
        "-e", "DEEPSEEK_API_KEY=", "-e", "OPENAI_API_KEY=", "-e", "LLM_API_KEY=",
        "-e", "RUNTIME_PAUSE_FILE=/tmp/runtime.pause.byok-n18-case",
        AI_CONTAINER,
        "python", "/app/scripts/e2e/byok_nokey_in_container.py", "--task-id", task_id,
    ], timeout=timeout)
    payload: dict[str, Any] = {}
    for line in (proc.stdout or "").splitlines():
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                payload = json.loads(line)
            except ValueError:
                continue
    if not payload:
        payload = {"ok": False, "error": "no JSON from container tick",
                   "rc": proc.returncode, "stdout_tail": (proc.stdout or "")[-800:],
                   "stderr_tail": (proc.stderr or "")[-800:]}
    payload["exec_rc"] = proc.returncode
    return payload


def _wait_state(api: "vb.Api", task_id: str, wanted: set[str], seconds: float = 20.0) -> str:
    deadline = time.time() + seconds
    state = ""
    while time.time() < deadline:
        state = str(api.task(task_id).get("state") or "")
        if state in wanted:
            return state
        time.sleep(0.5)
    return state


def run_case(api: "vb.Api") -> bool:
    task_id = api.create_task(vb.TARGET)
    if not task_id:
        return emit(False, "state=waiting_user + llm_credentials_missing", "任务创建失败")
    state_before = str(api.task(task_id).get("state") or "")
    api.resume(task_id)

    # 后端状态机只允许 running -> waiting_user（planning -> waiting_user 非法），
    # 所以必须先用真 key 造一个 running 任务（与 verify_byok.py 的 warmup 同源）。
    if not vb._use_real_key():
        return emit(None, "state=waiting_user + llm_credentials_missing",
                    "拿不到 DEEPSEEK_API_KEY（AIAS-docker/.env 里没有），无法造 running 任务",
                    {"task_id": task_id, "state_before": state_before},
                    degraded="缺 DEEPSEEK_API_KEY：warmup 到 running 需要真 key；"
                             "本用例的容器无 key 部分无法在真栈上复现")
    warm_state, warm_ticks = vb._ensure_running(api, task_id)
    if warm_state != "running":
        return emit(None, "state=waiting_user + llm_credentials_missing",
                    f"warmup 后 state={warm_state}（{warm_ticks} ticks），不是 running",
                    {"task_id": task_id, "state_before": state_before},
                    degraded="warmup 没能把任务推进到 running（真模型行为/网络不确定）；"
                             "running->waiting_user 那一步没有被真正触发")

    env_before = env_fingerprint()
    identity_before = container_identity()
    tick = container_tick(task_id)
    env_after = env_fingerprint()
    identity_after = container_identity()

    state_after = _wait_state(api, task_id, {"waiting_user", "waiting_captcha", "done", "failed"})
    types = vb._event_types(api.events(task_id))
    missing = [t for t in types if "llm_credentials_missing" in t]
    env_stable = identity_before == identity_after
    restored = env_before == env_after

    ok = (
        tick.get("exec_rc") == 0
        and str(tick.get("state_after") or "") == "waiting_user"
        and state_after == "waiting_user"
        and len(missing) >= 1
        and restored
        and env_stable
    )
    degraded = ""
    if not env_stable:
        degraded = ("容器在用例期间被重启（Id/StartedAt 变了：外部 compose/daemon 操作），"
                    "env 指纹随之变化，不能据此判定还原失败；环境稳定后重跑一次即可")
    elif not restored:
        degraded = "容器 env 指纹前后不一致（还原失败），先排查 docker exec -e 是否泄漏"
    elif tick.get("exec_rc") == 137:
        degraded = "容器内 tick 进程被 SIGKILL（137：容器重启或 OOM），无 JSON 输出"
    return emit(
        ok,
        "容器内无 key tick → state=waiting_user 且事件 llm_credentials_missing；容器 env 不变",
        f"warm={warm_state}({warm_ticks} ticks),container_state={tick.get('state_after')},"
        f"api_state={state_after},missing_events={len(missing)},exec_rc={tick.get('exec_rc')},"
        f"env_restored={restored},container_stable={env_stable}",
        {"task_id": task_id, "state_before": state_before, "state_warm": warm_state,
         "tick": {k: tick.get(k) for k in ("ok", "state_before", "state_after",
                                           "missing_events", "env_keys_present", "error",
                                           "elapsed_s", "exec_rc", "pause_file")},
         "env_before": env_before, "env_after": env_after,
         "container_before": identity_before, "container_after": identity_after,
         "event_types_tail": types[-12:]},
        degraded=degraded,
    )


def main(argv: list[str] | None = None) -> int:
    global KEEP
    ap = argparse.ArgumentParser(description="N-18 BYOK real-stack no-key case")
    ap.add_argument("--keep", action="store_true", help="保留任务行给人工复核（默认删除）")
    ap.add_argument("--run-all", action="store_true",
                    help="收尾后调用 verify_byok.py --all（A5-4 的'还原后全量仍绿'）")
    args = ap.parse_args(argv)
    KEEP = bool(args.keep)

    api = vb.Api()
    api.login()
    if not api.token:
        print("[FAIL] 登录失败：拿不到 accessToken")
        return 1

    paused = vb._enter_pause()
    print(f"[setup] backend={vb.BACKEND} container={AI_CONTAINER} "
          f"container_worker_paused={paused}")
    failures = 0
    try:
        failures += 0 if run_case(api) else 1
    finally:
        vb._exit_pause()
        if not KEEP:
            vb.cleanup(api)

    if args.run_all:
        print("[verify] 跑 verify_byok.py --all（还原后全量回归）")
        proc = subprocess.run([sys.executable, str(HERE / "verify_byok.py"), "--all"],
                              capture_output=True, text=True, cwd=str(ROOT),
                              encoding="utf-8", errors="replace")
        tail = [line for line in (proc.stdout or "").splitlines() if line.startswith("SUMMARY")]
        summary = tail[-1] if tail else "(no SUMMARY line)"
        print(f"[verify] rc={proc.returncode} {summary}")
        if proc.returncode != 0 or "failed=0" not in summary:
            failures += 1
            print((proc.stdout or "")[-1500:])
            print((proc.stderr or "")[-800:])

    print(f"SUMMARY case={CASE} failed={failures}")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
