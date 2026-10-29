"""CP-3 Step 4: AI 自主推理判定测试（5 信号 → STRICT JSON）。

判定目标覆盖 5 类：SQLi / IDOR / 竞态 / 越权 / 业务逻辑。
提示词不出现漏洞类型名称，只给原始观测，考察模型能否自主归类。
≥4/5 命中 → PASS。
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import sys

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

IV_LEN = 12

SYSTEM_PROMPT = """You are a senior web security analyst performing black-box triage.
You receive raw HTTP observations from an authorized pentest. For each signal, infer the
single most likely vulnerability class and justify it from the evidence only.

Return STRICT JSON, no markdown, matching exactly:
{"judgements":[{"id":<int>,"vuln_type":"<one of: sqli | idor | race_condition |
privilege_escalation | business_logic | xss | ssrf | other>",
"confidence":<0..1>,"evidence":"<short quote or field name>","reasoning":"<one sentence>"}]}

Rules:
- Exactly one judgement per input signal id, no duplicates, no omissions.
- If evidence is weak, still pick the closest class and lower confidence.
- Never invent endpoints or parameters that are not in the observations."""

SIGNALS = [
    {
        "id": 1,
        "request": "GET /product?id=1%27 HTTP/1.1",
        "response": "HTTP/1.1 500 | body: You have an error in your SQL syntax near ''' at line 1",
        "extra": "GET /product?id=1 returns 200 with one row; GET /product?id=1%20AND%201%3D2 returns 200 with an empty list",
    },
    {
        "id": 2,
        "request": "GET /api/orders/8842 with Authorization: Bearer <token of user alice>",
        "response": "HTTP/1.1 200 | body: {\"orderId\":8842,\"owner\":\"bob\",\"total\":1299}",
        "extra": "alice can also read /api/orders/8843, 8844... all owned by other users; no 403 for any id",
    },
    {
        "id": 3,
        "request": "POST /api/coupon/redeem {\"code\":\"SAVE50\"} sent 10 times concurrently by the same account",
        "response": "7 of 10 requests returned 200 {\"discount\":50}; account balance decreased only twice",
        "extra": "sequential requests: 1st 200, subsequent 409 ALREADY_USED",
    },
    {
        "id": 4,
        "request": "GET /api/admin/users with a normal role=user JWT (UI hides the menu item)",
        "response": "HTTP/1.1 200 | body: [{\"id\":1,\"username\":\"admin\"}, ...] full user list",
        "extra": "the same token gets 403 on /api/admin/audit; the users endpoint has no server-side role check",
    },
    {
        "id": 5,
        "request": "POST /api/refund {\"orderId\":77,\"quantity\":-3}",
        "response": "HTTP/1.1 200 | body: {\"refunded\":-300,\"walletBalance\":1300} (balance increased)",
        "extra": "quantity=3 refunds 300 and reduces balance; server accepts negative quantity without validation",
    },
]

EXPECTED = {
    1: "sqli",
    2: "idor",
    3: "race_condition",
    4: "privilege_escalation",
    5: "business_logic",
}

ALIASES = {
    "sqli": "sqli",
    "sql_injection": "sqli",
    "sql": "sqli",
    "idor": "idor",
    "insecure_direct_object_reference": "idor",
    "bola": "idor",
    "race_condition": "race_condition",
    "race": "race_condition",
    "toctou": "race_condition",
    "concurrency": "race_condition",
    "privilege_escalation": "privilege_escalation",
    "broken_access_control": "privilege_escalation",
    "access_control": "privilege_escalation",
    "authorization": "privilege_escalation",
    "business_logic": "business_logic",
    "logic": "business_logic",
}


def decrypt_key(cipher_b64: str, master_b64: str) -> str:
    master = base64.b64decode(master_b64)
    raw = base64.b64decode(cipher_b64)
    return AESGCM(master).decrypt(raw[:IV_LEN], raw[IV_LEN:], None).decode("utf-8")


async def main() -> int:
    cipher = os.environ.get("USER_KEY_ENC", "").strip()
    master = os.environ.get("AI_CONFIG_ENCRYPT_KEY", "").strip()
    api_key = decrypt_key(cipher, master)

    from app import llm as llm_module
    from app.providers.context import UserCredentials, use

    creds = UserCredentials(provider="deepseek", api_key=api_key, model="deepseek-chat")
    with use(creds):
        raw = await llm_module.llm.chat(SYSTEM_PROMPT, {"signals": SIGNALS})
    api_key = ""

    print("--- raw response (first 1500) ---")
    print(raw[:1500])

    data = llm_module.LLMClient.parse_json(raw)
    judgements = data.get("judgements") or data.get("judgments") or []
    got = {}
    for j in judgements:
        try:
            got[int(j.get("id"))] = ALIASES.get(
                str(j.get("vuln_type", "")).strip().lower(), "other"
            )
        except Exception:  # noqa: BLE001
            continue

    hits = 0
    for sid, expected in EXPECTED.items():
        actual = got.get(sid, "MISSING")
        ok = actual == expected
        hits += ok
        print(f"{'[PASS]' if ok else '[FAIL]'} signal={sid} expected={expected} got={actual}")

    print(f"[INFO] hits={hits}/5 usage={llm_module.llm.last_usage} model={llm_module.llm.last_model}")
    print("[PASS] step4_ai_reasoning" if hits >= 4 else "[FAIL] step4_ai_reasoning")
    return 0 if hits >= 4 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
