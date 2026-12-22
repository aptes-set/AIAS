#!/usr/bin/env python3
"""Live proof that assistant content is emitted as assistant_delta before message."""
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
    async with httpx.AsyncClient(trust_env=False, timeout=30.0) as c:
        cap = (await c.get(base + "/api/captcha")).json()
        cid = cap.get("captchaId") or ""
        code = subprocess.run(["docker", "exec", "aias-redis", "redis-cli", "-a",
                               os.getenv("REDIS_PASSWORD", ""), "--raw", "GET", f"captcha:{cid}"],
                              capture_output=True, text=True, timeout=10).stdout.strip()
        login = await c.post(base + "/api/auth/login", json={"username": "admin",
                            "password": os.getenv("ADMIN_PASSWORD", ""), "captchaId": cid, "captchaCode": code})
        login.raise_for_status()
        auth = {"Authorization": "Bearer " + login.json()["data"]["accessToken"]}
        hint = ("这是一次输出测试：不要调用任何工具，直接用中文纯文本回复一句短短的话："
                "“流式输出测试成功，AIAS 对话已经可以实时显示内容。”然后结束本轮。")
        created = await c.post(base + "/api/v1/tasks", headers=auth,
                               json={"target": "http://host.docker.internal:18999/nonce/stream", "hint": hint, "mode": "auto"})
        created.raise_for_status()
        tid = created.json()["data"]["taskId"]
        result = {"ok": False, "task_id": tid, "first_delta_at": None, "final_message_at": None,
                  "delta_text": "", "final_text": "", "event_types": []}
        last_message_id = 0
        seen_delta_seqs: set[int] = set()
        deadline = time.time() + 90
        while time.time() < deadline:
            page = (await c.get(f"{base}/api/v1/tasks/{tid}/events?since=0", headers=auth)).json()["data"]
            events = page.get("events") or []
            result["event_types"] = sorted({e.get("type") for e in events})
            for e in events:
                if e.get("type") == "assistant_delta":
                    if e.get("seq") in seen_delta_seqs:
                        continue
                    seen_delta_seqs.add(e.get("seq"))
                    payload = e.get("payload")
                    try:
                        payload = json.loads(payload) if isinstance(payload, str) else payload
                    except Exception:
                        payload = {}
                    if payload.get("delta"):
                        if result["first_delta_at"] is None:
                            result["first_delta_at"] = e.get("createdAt")
                        result["delta_text"] += payload["delta"]
                if e.get("type") == "message":
                    p = e.get("payload")
                    try:
                        p = json.loads(p) if isinstance(p, str) else p
                    except Exception:
                        p = {}
                    if p.get("sender") == "assistant" and p.get("kind") == "message":
                        result["final_message_at"] = e.get("createdAt")
                        result["final_text"] = p.get("content") or ""
            if result["final_message_at"]:
                break
            await asyncio.sleep(0.3)
        result["ok"] = bool(result["first_delta_at"] and result["final_message_at"]
                            and result["delta_text"] == result["final_text"])
        out = Path(__file__).resolve().parents[1] / "reports/full-repair-2026-12-17/live/streaming-live.json"
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({k: result[k] for k in ("ok", "task_id", "first_delta_at", "final_message_at",
                                                 "delta_text", "final_text", "event_types")}, ensure_ascii=False))
        return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
