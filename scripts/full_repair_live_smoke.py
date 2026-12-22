#!/usr/bin/env python3
"""FULL-REPAIR live smoke: login -> create task -> real tools -> evidence -> done."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx


def load_env(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:18082")
    ap.add_argument("--target", required=True)
    ap.add_argument("--hint", default=(
        "用 http_request 对目标 URL 发一次 GET；拿到响应后只调用一次 finish_task，"
        "把包含响应正文 nonce 的简短结论写进 finish_task 的 summary 字段并结束任务。"
        "不要调用 say_to_user，不要做其他探测。"))
    ap.add_argument("--out", default="")
    ap.add_argument("--timeout", type=int, default=180)
    ap.add_argument("--env-file", default=str(Path(__file__).resolve().parents[2] / "AIAS-docker" / ".env"))
    args = ap.parse_args()
    load_env(Path(args.env_file))
    password = os.getenv("ADMIN_PASSWORD", "")
    async with httpx.AsyncClient(trust_env=False, timeout=30.0) as client:
        token = os.getenv("AIAS_LIVE_TOKEN", "").strip()
        if not token:
            captcha = (await client.get(args.base + "/api/captcha")).json()
            captcha_id = captcha.get("captchaId") or ""
            redis_password = os.getenv("REDIS_PASSWORD", "")
            code_proc = subprocess.run(
                ["docker", "exec", "aias-redis", "redis-cli", "-a", redis_password,
                 "--raw", "GET", f"captcha:{captcha_id}"],
                capture_output=True, text=True, timeout=10,
            )
            captcha_code = code_proc.stdout.strip()
            login = await client.post(args.base + "/api/auth/login",
                                      json={"username": "admin", "password": password,
                                            "captchaId": captcha_id, "captchaCode": captcha_code})
            login.raise_for_status()
            token = ((login.json().get("data") or {}).get("accessToken") or "")
            if not token:
                print(json.dumps({"ok": False, "error": "no access token", "body": login.text[:500]}))
                return 2
        auth = {"Authorization": f"Bearer {token}"}
        created = await client.post(args.base + "/api/v1/tasks", headers=auth,
                                    json={"target": args.target, "hint": args.hint, "mode": "auto"})
        created.raise_for_status()
        task = (created.json().get("data") or {})
        task_id = task.get("taskId") or task.get("task_id")
        report = {"ok": False, "task_id": task_id, "target": args.target,
                  "started_at": time.time(), "state_timeline": []}
        deadline = time.time() + args.timeout
        last_state = ""
        while time.time() < deadline:
            tr = await client.get(f"{args.base}/api/v1/tasks/{task_id}", headers=auth)
            tr.raise_for_status()
            view = tr.json().get("data") or {}
            state = str(view.get("state") or "")
            if state != last_state:
                report["state_timeline"].append({"t": time.time(), "state": state,
                                                 "heartbeatAt": view.get("heartbeatAt")})
                last_state = state
            if state in ("done", "stopped", "failed"):
                break
            await asyncio.sleep(1.5)
        inv = await client.get(f"{args.base}/api/v1/tasks/{task_id}/investigation", headers=auth)
        inv.raise_for_status()
        data = inv.json().get("data") or {}
        report["final"] = data
        report["messages"] = (await client.get(f"{args.base}/api/v1/tasks/{task_id}/messages?since=0&limit=500", headers=auth)).json().get("data", {}).get("items", [])
        report["events"] = (await client.get(f"{args.base}/api/v1/tasks/{task_id}/events?since=0", headers=auth)).json().get("data", {}).get("events", [])
        evidence = data.get("evidence") or []
        text_blob = json.dumps(data, ensure_ascii=False)
        report["finished_at"] = time.time()
        report["ok"] = bool(data.get("task", {}).get("state") == "done" and evidence)
        if args.out:
            Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({
            "ok": report["ok"], "task_id": task_id, "state": data.get("task", {}).get("state"),
            "agents": [(a.get("id"), a.get("status")) for a in data.get("agents", [])],
            "attempts": len(data.get("attempts", [])), "evidence": len(evidence),
            "findings": len(data.get("findings", [])), "elapsed": round(report["finished_at"] - report["started_at"], 1),
            "evidence_ids": [e.get("evidence_id") for e in evidence[:8]],
        }, ensure_ascii=False))
        return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
