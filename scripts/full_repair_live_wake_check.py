#!/usr/bin/env python3
"""Live verify waiting_user -> message -> running wake -> finish."""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx


def load_env(path: Path) -> None:
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


async def main() -> int:
    load_env(Path(__file__).resolve().parents[2] / "AIAS-docker/.env")
    base = "http://127.0.0.1:18082"
    task_id = "93064792-fa3b-48aa-85aa-e83d248adda0"
    async with httpx.AsyncClient(trust_env=False, timeout=30.0) as c:
        cap = (await c.get(base + "/api/captcha")).json()
        cid = cap.get("captchaId") or ""
        code = subprocess.run(["docker", "exec", "aias-redis", "redis-cli", "-a", os.getenv("REDIS_PASSWORD", ""),
                               "--raw", "GET", f"captcha:{cid}"], capture_output=True, text=True, timeout=10).stdout.strip()
        login = await c.post(base + "/api/auth/login", json={"username": "admin", "password": os.getenv("ADMIN_PASSWORD", ""),
                            "captchaId": cid, "captchaCode": code})
        login.raise_for_status()
        auth = {"Authorization": "Bearer " + login.json()["data"]["accessToken"]}
        before = (await c.get(f"{base}/api/v1/tasks/{task_id}", headers=auth)).json()["data"]
        result = {"ok": False, "task_id": task_id, "before_state": before.get("state")}
        t0 = time.time()
        msg = await c.post(f"{base}/api/v1/tasks/{task_id}/messages", headers=auth,
                           json={"content": "请现在调用 finish_task，summary 写成“消息唤醒成功”，结束任务。"})
        msg.raise_for_status()
        result["message_posted_at"] = time.time()
        woke_at = None
        last = before.get("state")
        deadline = time.time() + 60
        while time.time() < deadline:
            view = (await c.get(f"{base}/api/v1/tasks/{task_id}", headers=auth)).json()["data"]
            last = view.get("state")
            if woke_at is None and last == "running":
                woke_at = time.time()
                result["woke_at"] = woke_at
                result["wake_delay_s"] = round(woke_at - t0, 3)
            if last in ("done", "stopped", "failed") and woke_at is not None:
                break
            await asyncio.sleep(0.15)
        result["after_state"] = last
        result["state_timeline"] = [last]
        result["ok"] = bool(woke_at and result.get("wake_delay_s", 99) < 3.0 and last == "done")
        out = Path(__file__).resolve().parents[1] / "reports/full-repair-2026-12-17/live/wake-live.json"
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
