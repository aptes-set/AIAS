#!/usr/bin/env python3
"""A7-5：credential.use 手工验收（需要保险箱里有一条 label=alice/basic 的凭据）。

运行（容器内）：
    docker exec -w /app -e PYTHONPATH=/app sentinel-ai python tests/manual_credential_use.py

前置：凭据可用内部接口创建/或按 docs 的测试数据插入；脚本不打印明文。
"""
from __future__ import annotations

import asyncio
import json

from app.agent.executor import _dispatch_credential_use
from app.security.egress import clear_task_targets, set_task_targets

BASE = "http://sx-lab-web:8080"


async def call(principal: str, session_id: str) -> dict:
    return await _dispatch_credential_use({
        "principal": principal,
        "kind": "basic",
        "loginUrl": f"{BASE}/login",
        "loginPayload": {"username": "{{username}}", "password": "{{password}}"},
        "roleTag": "user",
        "sessionId": session_id,
    }, user_id=1)


async def main() -> int:
    token = set_task_targets([BASE])
    failures = 0
    try:
        probe = await call("alice", "cred-probe")
        control = await call("sx-no-such-credential", "cred-control")
        probe_ok = probe.get("status") == 200 and json.loads(probe.get("body") or "{}").get("ok") is True
        control_ok = control.get("status") == 404
        failures += 0 if probe_ok else 1
        failures += 0 if control_ok else 1
        print(json.dumps({"probe": probe, "control": control,
                          "probe_ok": probe_ok, "control_ok": control_ok,
                          "failures": failures}, ensure_ascii=False))
    finally:
        clear_task_targets(token)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
