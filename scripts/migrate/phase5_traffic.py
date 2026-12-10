#!/usr/bin/env python
"""Phase 5.4（B5）：主动流量法验证 http_exchange 双写一致性（不等 24 小时）。

任务书的验收是"双写开 → 观察 24h → 行数差 0（连续 3 次采样）"。本地没有真实流量，
等 24 小时什么也等不到，所以改成**主动造流量**：

  ① 直接打产品写接口 POST /api/internal/evidence/http-exchange（这是 AI/引擎写证据的**唯一**入口，
     真按 X-User-Id + internal token 走一遍，不是往库里 INSERT）；
  ② 顺序跑若干个真任务（10 步左右，覆盖工具链写证据的路径）；
  ③ 每跑完 2–3 个任务采样一次 http_exchange / http_exchange_v2 的 COUNT(*) 与逐行内容 hash；
  ④ 三次采样 delta 全 0 才算过。

用法：
    python scripts/migrate/phase5_traffic.py --tasks 8 --writes 6 --samples 3
输出：docs/evidence/b5/dual-write-samples.json
"""
from __future__ import annotations

import argparse
import json
import pathlib
import statistics
import sys
import time

import httpx

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "e2e"))

from _lab_auth import login_with_bootstrap  # noqa: E402

BACKEND = "http://127.0.0.1:18082"
INTERNAL_TOKEN = "local_internal_token_abc"
TARGET = "http://aias-backend:8080/actuator/health"
MYSQL = ["docker", "exec", "aias-mysql", "mysql", "-uroot", "-plocal_root_123", "-N", "-B", "-e"]
OUT = ROOT / "docs" / "evidence" / "b5" / "dual-write-samples.json"


def sql(query: str) -> str:
    import subprocess

    proc = subprocess.run(MYSQL + [query], capture_output=True, text=True, timeout=120,
                          encoding="utf-8", errors="replace")
    return (proc.stdout or "").strip()


def counts() -> dict:
    v1 = int(sql("SELECT COUNT(*) FROM aias.http_exchange;").splitlines()[0] or 0)
    v2 = int(sql("SELECT COUNT(*) FROM aias.http_exchange_v2;").splitlines()[0] or 0)
    return {"v1": v1, "v2": v2, "delta": v2 - v1}


def sample(n: int = 10) -> dict:
    """逐行内容 hash 比对：v1 与 v2 同 id 的行必须完全一致。"""
    rows = sql("SELECT id FROM aias.http_exchange ORDER BY id DESC LIMIT %d;" % n).splitlines()
    mismatched = []
    for raw in rows:
        if not raw.strip():
            continue
        expr = ("SELECT SHA2(CONCAT_WS('|', id, task_id, user_id, method, url, response_status,"
                " COALESCE(body_hash,''), create_time), 256) FROM aias.%s WHERE id=%s;")
        a = sql(expr % ("http_exchange", raw) + " ").splitlines()
        b = sql(expr % ("http_exchange_v2", raw)).splitlines()
        if not a or not b or a[0] != b[0]:
            mismatched.append(raw)
    return {"sampled": len(rows), "mismatched_ids": mismatched}


def write_exchange(client: httpx.Client, token: str, index: int,
                   task_id: str) -> dict:
    """调产品自己的写函数（容器内 app.clients.backend.write_http_exchange）。

    第一版直接在本机手拼 POST，两个坑：
      ① http_exchange.task_id 是 bigint，任务号是 UUID —— 必须走 `_legacy_task_id()` 映射；
      ② 那个接口校验失败返回的是 **HTTP 200 + body.code=40002**，只看状态码会以为写成功了，
         于是 6 次"写成功"+ 采样 0=0 会凑出一个假 PASS。
    这里改成 docker cp + docker exec 调真函数，结果按 body 里的 exchangeId 判。
    """
    import subprocess

    payload = [{
        "taskUuid": task_id,
        "sessionId": f"phase5-{index}",
        "label": "phase5-dual-write",
        "method": "GET",
        "url": f"http://aias-backend:8080/actuator/health?phase5={index}",
        "requestHeaders": json.dumps({"Accept": "application/json",
                                      "Authorization": "Bearer PHASE5-MOCK-TOKEN"},
                                     ensure_ascii=False),
        "requestCookies": json.dumps({"sid": "PHASE5-MOCK-COOKIE"}, ensure_ascii=False),
        "responseStatus": 200,
        "responseHeaders": json.dumps({"Content-Type": "application/json"}),
        "responseBody": json.dumps({"phase5": index, "ok": True}),
        "elapsedMs": 5 + index,
    }]
    subprocess.run(["docker", "cp", str(ROOT / "scripts" / "migrate" / "_phase5_writer.py"),
                    "aias-ai:/tmp/_phase5_writer.py"], capture_output=True, text=True)
    proc = subprocess.run(["docker", "exec", "aias-ai", "python", "/tmp/_phase5_writer.py",
                           json.dumps(payload, ensure_ascii=False)],
                          capture_output=True, text=True, timeout=120,
                          encoding="utf-8", errors="replace")
    line = next((item for item in (proc.stdout or "").splitlines()
                 if item.startswith("PHASE5_WRITES=")), "")
    if not line:
        return {"ok": False, "error": (proc.stderr or proc.stdout or "")[:300]}
    written = json.loads(line[len("PHASE5_WRITES="):])
    result = (written[0] or {}).get("result") or {}
    exchange_id = result.get("exchangeId") or result.get("id")
    return {"ok": bool(exchange_id), "exchangeId": exchange_id, "raw": result}


def create_task(client: httpx.Client, token: str) -> str:
    resp = client.post("/api/v1/tasks", headers={"Authorization": f"Bearer {token}"}, json={
        "target": TARGET, "mode": "pentest",
        "scope": {"allow_hosts": ["aias-backend", "127.0.0.1"]},
        "authorizationRef": f"E2E-PHASE5-{int(time.time())}",
    })
    return str((((resp.json() or {}).get("data") or {}).get("taskId")) or "")


def steps_of(task_id: str) -> int:
    out = sql(f"SELECT COUNT(*) FROM aias.task_event WHERE task_id='{task_id}' "
              f"AND type='tool_call';").splitlines()
    try:
        return int(out[0])
    except (IndexError, ValueError):
        return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tasks", type=int, default=8)
    parser.add_argument("--writes", type=int, default=6)
    parser.add_argument("--samples", type=int, default=3)
    parser.add_argument("--steps", type=int, default=6)
    parser.add_argument("--interleave", type=int, default=0,
                        help="每次采样之间再补写 N 条证据，让行数在采样之间真的增长")
    args = parser.parse_args()

    samples: list[dict] = []
    task_ids: list[str] = []
    started = time.time()

    with httpx.Client(base_url=BACKEND, timeout=60, trust_env=False) as client:
        token, _pw = login_with_bootstrap(client)
        if not token:
            print("[BLOCKED] 登录失败")
            return 1
        before = counts()
        print(f"before dual-write samples: {before}", flush=True)

        # 写接口需要真实 taskId，所以先建一个任务给它挂（这个任务也计入流量任务）。
        anchor_task = create_task(client, token)
        if not anchor_task:
            print("[BLOCKED] 无法创建锚任务，写接口会因 taskId 必填而拒绝")
            return 1
        task_ids.append(anchor_task)

        write_results = []
        for index in range(1, args.writes + 1):
            result = write_exchange(client, token, index, anchor_task)
            write_results.append(result)
            if not result["ok"]:
                print(f"[WARN] 写接口第 {index} 次失败：{result}", flush=True)

        per_batch = max(1, args.tasks // args.samples)
        for index in range(1, args.tasks + 1):
            task_id = create_task(client, token)
            if not task_id:
                print(f"[WARN] 第 {index} 个任务创建失败", flush=True)
                continue
            task_ids.append(task_id)
            deadline = time.time() + 240
            while time.time() < deadline and steps_of(task_id) < args.steps:
                time.sleep(5)
            client.post(f"/api/v1/tasks/{task_id}/stop",
                        headers={"Authorization": f"Bearer {token}"},
                        json={"reason": "phase5 traffic"})
            print(f"[task {index}/{args.tasks}] {task_id} steps={steps_of(task_id)}", flush=True)
            if index % per_batch == 0 and len(samples) < args.samples:
                # 采样之间补写：让 v1 行数在两次采样之间真的增长，
                # 否则 8=8 这种"静态相等"说明不了双写在写。
                for extra in range(1, args.interleave + 1):
                    write_results.append(
                        write_exchange(client, token, 100 + index * 10 + extra, anchor_task))
                snapshot = counts()
                snapshot["after_tasks"] = index
                snapshot["content"] = sample(10)
                samples.append(snapshot)
                print(f"[sample {len(samples)}] {snapshot}", flush=True)

        while len(samples) < args.samples:
            snapshot = counts()
            snapshot["after_tasks"] = len(task_ids)
            snapshot["content"] = sample(10)
            samples.append(snapshot)
            print(f"[sample {len(samples)}] {snapshot}", flush=True)

    payload = {
        "batch": "B5",
        "what": "http_exchange 双写一致性（主动流量法，不等 24h）",
        "before": before,
        "samples": samples,
        "tasks": task_ids,
        "write_results": write_results,
        "writes": args.writes,
        "all_deltas_zero": all(item["delta"] == 0 for item in samples),
        "all_content_match": all(not item["content"]["mismatched_ids"] for item in samples),
        # 0 行的 "delta=0" 是假绿：必须证明真的写了行，采样才算有意义。
        "min_rows": min((item["v1"] for item in samples), default=0),
        "rows_written": samples[-1]["v1"] - before["v1"] if samples else 0,
        "elapsed_seconds": int(time.time() - started),
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    meaningful = payload["rows_written"] > 0
    ok = payload["all_deltas_zero"] and payload["all_content_match"] and meaningful
    print(json.dumps({k: payload[k] for k in ("before", "samples", "all_deltas_zero",
                                              "all_content_match", "rows_written",
                                              "elapsed_seconds")},
                     ensure_ascii=False, indent=2))
    if not meaningful:
        print("[FAIL] 采样期间 v1 一行没长 —— delta=0 只能说明'根本没写'，不是一致性证据")
    print(f"[{'PASS' if ok else 'FAIL'}] dual-write samples -> {OUT.as_posix()}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
