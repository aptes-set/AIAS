# P10 归档（2026-12-09）：本文件断言的是已删除的旧栈 app.agents.finding_persister。
# 对应能力现由 发现落库改由 backend findings API，能力并入 P12；本目录被 tests/conftest.py 的 collect_ignore 排除收集，保留断言原文以备追溯。
"""0.3 E2E：真实 backend，走完整 Finding 生命周期"""
from __future__ import annotations

import asyncio

from app.agents.finding_persister import FindingPersister

TASK_ID = 1002
USER_ID = 1


async def main():
    async with FindingPersister(task_id=TASK_ID, user_id=USER_ID) as p:
        f = {
            "vuln_type": "ssti",
            "severity": "high",
            "confidence": 0.85,
            "location_url": "http://target/e2e",
            "location_method": "POST",
            "location_param": "q",
            "injection_point": "q=*",
            "title": "E2E SSTI",
            "description": "e2e test",
            "evidence_ids": [10, 11],
            "attack_chain": [{"step": 1, "action": "probe"}],
            "reference_urls": ["https://ref"],
        }
        r1 = await p.create(f)
        print(f"[1] create: id={r1['id']} status={r1['status']} fp={r1['fingerprint'][:16]}...")
        fid = r1["id"]
        fp = r1["fingerprint"]
        assert r1["status"] == "candidate"

        r2 = await p.create(f)
        print(f"[2] idempotent: id={r2['id']} fp_same={r2['fingerprint'] == fp}")
        assert r2["id"] == fid

        r3 = await p.patch(fid, severity="critical",
                           attack_chain=[{"step": 1}, {"step": 2, "action": "rce"}],
                           poc_curl="curl -d q={{7*7}} http://target/e2e")
        print(f"[3] patch: severity={r3['severity']} ac1={r3['attackChain'][1]['action']}")
        assert r3["severity"] == "critical"

        r4 = await p.transition(fid, "confirmed", from_status="candidate", verified_by="human")
        print(f"[4] transition: status={r4['status']} by={r4['verifiedBy']}")
        assert r4["status"] == "confirmed"

        try:
            await p.transition(fid, "candidate", from_status="confirmed")
            print("[5] FAIL — 应拒绝 confirmed→candidate")
            raise SystemExit(1)
        except Exception as e:
            print(f"[5] expected error: {type(e).__name__}")

        r6 = await p.list(severity="critical", status="confirmed")
        print(f"[6] list critical+confirmed: {len(r6)}")
        assert len(r6) == 1

        r7 = await p.get(fid)
        print(f"[7] get: id={r7['id']} status={r7['status']}")
        assert r7["id"] == fid

    print("\n[PASS] 0.3 E2E PASSED")


if __name__ == "__main__":
    asyncio.run(main())