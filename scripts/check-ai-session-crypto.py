"""Check whether ai_session.encrypted_data is readable with the current
AI_CONFIG_ENCRYPT_KEY and whether its envelope is the same AES-256-GCM
format that auth_session.cookies_enc / headers_enc use.

C3 evidence probe. Prints only structural facts -- never decrypted values,
never the key, never a password. Used to answer one question before any
merge work: can the old blob be re-encrypted mechanically, or does it need
a legacy key / a different algorithm?

  python scripts/check-ai-session-crypto.py

Output (2026-12-09, ai_session 17 rows): envelope identical, 17/17 decrypt
to JSON with keys {autoLogin, cookies, headers, loginPayload, loginUrl,
password, username}. auth_session is empty (0 rows).
"""

from __future__ import annotations

import base64
import json
import os
import re
import sys
from pathlib import Path

import pymysql
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ENV_CANDIDATES = [
    Path(os.environ.get("AIAS_ENV_FILE", r"D:\projects\AIAS-docker\.env")),
    Path(__file__).resolve().parents[1] / ".env",
]


def env_value(key: str) -> str:
    for path in ENV_CANDIDATES:
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            m = re.match(r"^%s=(.*)$" % re.escape(key), line.strip())
            if m:
                return m.group(1).strip().strip('"').strip("'")
    return ""


def main() -> int:
    key_b64 = env_value("AI_CONFIG_ENCRYPT_KEY")
    if not key_b64:
        print("AI_CONFIG_ENCRYPT_KEY not found (checked: %s)" %
              ", ".join(str(p) for p in ENV_CANDIDATES))
        return 2
    key = base64.b64decode(key_b64)
    print("key: AI_CONFIG_ENCRYPT_KEY present, decoded bytes = %d (expect 32)" % len(key))
    if len(key) != 32:
        return 2
    aes = AESGCM(key)

    conn = pymysql.connect(
        host=os.environ.get("MYSQL_HOST", "127.0.0.1"),
        port=int(os.environ.get("MYSQL_PORT", "3307")),
        user=os.environ.get("MYSQL_USER", "root"),
        password=os.environ.get("MYSQL_ROOT_PASSWORD", "local_root_123"),
        database=os.environ.get("MYSQL_DATABASE", "aias"),
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
    )
    ok = bad = 0
    key_sets: dict[tuple, int] = {}
    with conn.cursor() as cur:
        cur.execute("SELECT id, user_id, role_tag, encrypted_data FROM ai_session ORDER BY id")
        rows = cur.fetchall()
        print("ai_session rows: %d" % len(rows))
        for row in rows:
            cipher = row["encrypted_data"]
            if not cipher:
                print("  id=%-6s user=%-3s decrypt=null" % (row["id"], row["user_id"]))
                continue
            raw = base64.b64decode(cipher)
            try:
                doc = json.loads(aes.decrypt(raw[:12], raw[12:], None).decode("utf-8"))
                ok += 1
                keys = tuple(sorted(doc.keys()))
                key_sets[keys] = key_sets.get(keys, 0) + 1
                print("  id=%-6s user=%-3s cipher_len=%-4d decrypt=ok keys=%d has_cookies=%s has_headers=%s"
                      % (row["id"], row["user_id"], len(cipher), len(keys),
                         bool(doc.get("cookies")), bool(doc.get("headers"))))
            except Exception as exc:  # noqa: BLE001
                bad += 1
                print("  id=%-6s cipher_len=%-4d decrypt=FAIL %s"
                      % (row["id"], len(cipher), type(exc).__name__))
        print("decrypt ok=%d fail=%d" % (ok, bad))
        for keys, n in sorted(key_sets.items(), key=lambda kv: -kv[1]):
            print("  %2d x plaintext keys: %s" % (n, ", ".join(keys)))
        cur.execute("SELECT COUNT(*) AS n, SUM(cookies_enc IS NOT NULL) AS with_cookies, "
                    "SUM(headers_enc IS NOT NULL) AS with_headers FROM auth_session")
        print("auth_session:", cur.fetchone())
    conn.close()
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
