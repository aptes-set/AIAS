"""CP-2 1.12：真实 SQLi 端到端闭环（容器内跑）。

链路：backend 建任务 → ReconAgent → PlannerAgent → 分支化验证（LLM 生成分支 + http_request 执行）
      → BranchIntegrator → Finding 落库 → attack_state.verificationPlan.branches

运行：
  docker exec -e PYTHONPATH=/app -e USER_KEY_ENC=... -e TARGET_URL=... \
    -w /app sentinel-ai python /tmp/cp2_e2e_sqli.py
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import sys

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

IV_LEN = 12


def decrypt_key(cipher_b64: str, master_b64: str) -> str:
    master = base64.b64decode(master_b64)
    raw = base64.b64decode(cipher_b64)
    return AESGCM(master).decrypt(raw[:IV_LEN], raw[IV_LEN:], None).decode("utf-8")


async def main() -> int:
    api_key = decrypt_key(os.environ["USER_KEY_ENC"], os.environ["AI_CONFIG_ENCRYPT_KEY"])
    target = os.environ.get("TARGET_URL", "http://cp2-sqli-target:8000/product?id=1")

    from app.agents import runner
    from app.providers.context import UserCredentials

    creds = UserCredentials(provider="deepseek", api_key=api_key, model="deepseek-chat")
    api_key = ""

    run = await runner.start_pentest(
        url=target,
        user_id=1,
        creds=creds,
        max_exploits=1,
        task_name="cp2-e2e-sqli",
        branch_verification=True,
    )
    print(f"[INFO] task_id={run.task_id} url={target}")
    try:
        await asyncio.wait_for(run.asyncio_task, timeout=300)
    except asyncio.TimeoutError:
        print("[FAIL] 任务超时 300s")
        return 2

    print(f"[INFO] state={run.state} stats={json.dumps(run.stats, ensure_ascii=False)} error={run.error}")
    for ev in run.events:
        print("[EV]", json.dumps(ev, ensure_ascii=False)[:260])

    # 直接查 backend 内部接口，确认落库
    import httpx

    token = os.environ.get("INTERNAL_API_TOKEN", "")
    async with httpx.AsyncClient(
        base_url="http://backend:8080",
        headers={"X-Internal-Token": token, "X-User-Id": "1"},
        timeout=20,
    ) as c:
        nodes = (await c.get(f"/api/internal/attack-state/{run.task_id}")).json().get("data") or []
        findings = (await c.get(f"/api/internal/finding/{run.task_id}")).json().get("data") or []

    print(f"[INFO] attack_state nodes={len(nodes)} findings={len(findings)}")
    for n in nodes:
        plan = n.get("verificationPlan") or {}
        branches = plan.get("branches") if isinstance(plan, dict) else None
        if branches:
            print(f"[BRANCH] node={n.get('nodeId')} status={n.get('status')} "
                  f"count={len(branches)} verdicts={[b.get('local_verdict') for b in branches]}")
            for b in branches:
                print("   ", json.dumps({k: b.get(k) for k in
                        ("branch_type", "local_verdict", "confidence", "evidence_ref", "hypothesis")},
                        ensure_ascii=False)[:260])

    for f in findings:
        print(f"[FINDING] id={f.get('id')} type={f.get('vulnType')} sev={f.get('severity')} "
              f"status={f.get('status')} conf={f.get('confidence')} evidence={f.get('evidenceIds')}")

    ok = bool(findings) and any((n.get("verificationPlan") or {}).get("branches") for n in nodes)
    print("[PASS] cp2_e2e_sqli" if ok else "[FAIL] cp2_e2e_sqli")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
