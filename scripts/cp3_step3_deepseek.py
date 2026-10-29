"""CP-3 Step 3: 用库内 BYOK key 做一次真实 DeepSeek 调用。

安全约束：
- 密文从环境变量 USER_KEY_ENC 传入（本身是密文，可安全传输）；
- 明文 key 只在进程内存中存在，不打印、不落盘；
- 输出只含 key_len / starts_sk / 响应文本前 120 字。

运行:
    docker exec -e PYTHONPATH=/app -e USER_KEY_ENC=... -w /app sentinel-ai python /tmp/cp3_step3_deepseek.py
"""
from __future__ import annotations

import asyncio
import base64
import os
import sys

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

IV_LEN = 12


def decrypt_key(cipher_b64: str, master_b64: str) -> str:
    master = base64.b64decode(master_b64)
    if len(master) != 32:
        raise ValueError(f"master key must be 32 bytes, got {len(master)}")
    raw = base64.b64decode(cipher_b64)
    iv, ct = raw[:IV_LEN], raw[IV_LEN:]
    return AESGCM(master).decrypt(iv, ct, None).decode("utf-8")


async def main() -> int:
    cipher = os.environ.get("USER_KEY_ENC", "").strip()
    master = os.environ.get("AI_CONFIG_ENCRYPT_KEY", "").strip()
    if not cipher or not master:
        print("[FAIL] USER_KEY_ENC / AI_CONFIG_ENCRYPT_KEY 缺失")
        return 2

    try:
        api_key = decrypt_key(cipher, master)
    except Exception as e:  # noqa: BLE001
        print(f"[FAIL] decrypt: {type(e).__name__}: {e}")
        return 2

    print(
        f"[INFO] decrypted key_len={len(api_key)} starts_sk={api_key.startswith('sk-')}"
    )

    from app import llm as llm_module
    from app.providers.context import UserCredentials, use

    creds = UserCredentials(provider="deepseek", api_key=api_key, model="deepseek-chat")
    try:
        with use(creds):
            resolved = llm_module.llm._resolve_credentials()
            print(f"[INFO] resolved base_url={resolved[1]} model={resolved[2]}")
            text = await llm_module.llm.chat_text(
                "You are a tester. Reply in English, one short sentence.",
                "say hi",
            )
        text = (text or "").strip()
        print(f"[PASS] chat_text len={len(text)}")
        print(f"[INFO] response={text[:120]!r}")
        print(f"[INFO] usage={llm_module.llm.last_usage} model={llm_module.llm.last_model}")
        return 0
    except Exception as e:  # noqa: BLE001
        msg = f"{type(e).__name__}: {e}"
        print(f"[FAIL] chat_text {msg[:300]}")
        return 1
    finally:
        api_key = ""


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
