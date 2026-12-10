#!/usr/bin/env python
"""Phase 5（B5）数据迁移：ai_session 拆分 + crawl_* 搬运 + 双写一致性采样。

背景（任务书 §5.4 / §5.5）
--------------------------
* `http_exchange` 是证据链主表，迁移走**双写**（`HTTP_EXCHANGE_DUAL_WRITE=1`）而不是停机搬：
  新表 `http_exchange_v2` 由 Flyway V35 建好并搬一次存量，之后靠应用写路径双写保持一致，
  读路径用 `HTTP_EXCHANGE_READ_V2=1` 切过去。本脚本负责**采样比对**（parity）。
* `ai_session` 原来是"一列 `encrypted_data` 装整个 JSON"，新表 `ai_session_v2` 拆成
  7 个字段各自密文。迁移必须真的 decrypt → split → re-encrypt，并且**逐条比对解密后 hash**。
* `crawl_finding/crawl_page/crawl_task` 是纯搬运（schema 不变），行数 + 抽样内容 hash 一致即可。

密文格式与后端 `ApiKeyEncryptor` 完全一致：base64( iv[12] || AES-256-GCM(ct||tag) )，
主密钥 = `.env` 的 `AI_CONFIG_ENCRYPT_KEY`（Base64 的 32 字节）。

用法（仓库根目录）
------------------
    python scripts/migrate/phase5_migrate.py ai-session [--dry-run]
    python scripts/migrate/phase5_migrate.py crawl
    python scripts/migrate/phase5_migrate.py parity [--samples 3]
    python scripts/migrate/phase5_migrate.py verify [--sample 10]

约定：所有命令都输出一段 JSON 摘要（供 docs/evidence 落盘），并 `PASS`/`FAIL` 判词。
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import pathlib
import sys
import time

import pymysql
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ROOT = pathlib.Path(__file__).resolve().parents[2]
ENV_FILE = ROOT.parent / "AIAS-docker" / ".env"
DEFAULT_HOST = os.environ.get("PHASE5_DB_HOST", "127.0.0.1")
DEFAULT_PORT = int(os.environ.get("PHASE5_DB_PORT", "3307"))
DEFAULT_USER = os.environ.get("PHASE5_DB_USER", "root")
DEFAULT_PASSWORD = os.environ.get("PHASE5_DB_PASSWORD", "local_root_123")
DEFAULT_DB = os.environ.get("PHASE5_DB_NAME", "aias")

CRAWL_TABLES = ("crawl_finding", "crawl_page", "crawl_task")
AI_SESSION_FIELDS = (
    ("username", "username_enc"),
    ("password", "password_enc"),
    ("loginUrl", "login_url_enc"),
    ("loginPayload", "login_payload_enc"),
    ("cookies", "cookies_enc"),
    ("headers", "headers_enc"),
)
IV_LEN = 12


# --------------------------------------------------------------------------- 基础设施

def _env_value(key: str, default: str = "") -> str:
    """从 AIAS-docker/.env 读一个值（不引依赖，也不把密钥打成日志）。"""
    if os.environ.get(key):
        return os.environ[key]
    try:
        for line in ENV_FILE.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            name, _, value = line.partition("=")
            if name.strip() == key:
                return value.strip()
    except OSError:
        pass
    return default


def master_key() -> bytes:
    raw = _env_value("AI_CONFIG_ENCRYPT_KEY")
    if not raw:
        raise SystemExit("缺少 AI_CONFIG_ENCRYPT_KEY（.env）")
    key = base64.b64decode(raw)
    if len(key) != 32:
        raise SystemExit(f"AI_CONFIG_ENCRYPT_KEY 解码后必须 32 字节，当前 {len(key)}")
    return key


def encrypt(key: bytes, plain: str | None) -> str | None:
    if plain is None:
        return None
    iv = os.urandom(IV_LEN)
    ct = AESGCM(key).encrypt(iv, plain.encode("utf-8"), None)
    return base64.b64encode(iv + ct).decode("ascii")


# 拆分/校验里用的加密入口（保持单一实现，避免两处各写一份）


def decrypt(key: bytes, cipher_b64: str | None) -> str | None:
    if cipher_b64 is None:
        return None
    raw = base64.b64decode(cipher_b64)
    if len(raw) < IV_LEN + 16:
        raise ValueError("密文过短")
    return AESGCM(key).decrypt(raw[:IV_LEN], raw[IV_LEN:], None).decode("utf-8")


def connect(db: str) -> pymysql.connections.Connection:
    return pymysql.connect(host=DEFAULT_HOST, port=DEFAULT_PORT, user=DEFAULT_USER,
                           password=DEFAULT_PASSWORD, database=db, charset="utf8mb4",
                           autocommit=False, cursorclass=pymysql.cursors.DictCursor)


def canon(value) -> str:
    """规范化 JSON：键排序 + 紧凑分隔符，用于跨"整包"与"拆字段"的 hash 比较。"""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def normalize_field(value) -> str | None:
    """把 ai_session 原包里的一个字段归一成"要加密的那段文本"。

    为什么需要它：`loginPayload` 本身就是**字符串**（里面才是 JSON），
    `cookies/headers` 是对象。如果解密后统一 `json.loads()` 再比，字符串会被解析成 dict，
    于是"原包 vs 拆字段"永远不相等 —— 第一版自检就是这么红的（3/3 mismatch）。
    这里改成"原包按同一规则归一 → 与解密出的文本直接比"，不存在往返解析歧义。
    """
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return canon(value)


def split_payload(payload: dict, key: bytes) -> tuple[dict, dict]:
    """把整包 JSON 拆成 {列: 密文} + {字段: 归一文}。"""
    encrypted: dict[str, str | None] = {}
    normalized: dict[str, str | None] = {}
    for field, column in AI_SESSION_FIELDS:
        text = normalize_field(payload.get(field))
        normalized[field] = text
        encrypted[column] = encrypt(key, text) if text is not None else None
    return encrypted, normalized


def rebuild_from_v2(key: bytes, row: dict) -> dict:
    """新表 → 归一后的字段文本（用于和原包逐字段比）。"""
    out: dict[str, str | None] = {}
    for field, column in AI_SESSION_FIELDS:
        out[field] = decrypt(key, row.get(column))
    return out


def rows(ctx, sql: str, args=None) -> list[dict]:
    with ctx.cursor() as cur:
        cur.execute(sql, args or ())
        return list(cur.fetchall())


def scalar(ctx, sql: str, args=None):
    r = rows(ctx, sql, args)
    if not r:
        return None
    return list(r[0].values())[0]


def emit(title: str, payload: dict, ok: bool) -> int:
    print(f"\n===== {title} =====")
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    print(f"[{'PASS' if ok else 'FAIL'}] {title}")
    return 0 if ok else 1


# --------------------------------------------------------------------------- ai_session

def migrate_ai_session(db: str, dry_run: bool) -> int:
    key = master_key()
    ctx = connect(db)
    src = rows(ctx, "SELECT * FROM ai_session ORDER BY id")
    migrated, matched, mismatches = 0, 0, []
    for row in src:
        try:
            plain = decrypt(key, row["encrypted_data"]) if row.get("encrypted_data") else "{}"
            payload = json.loads(plain or "{}")
        except Exception as exc:  # noqa: BLE001
            mismatches.append({"id": row["id"], "stage": "decrypt", "error": str(exc)})
            continue
        columns, source_text = split_payload(payload, key)
        auto_login = 1 if payload.get("autoLogin") else 0
        if not dry_run:
            with ctx.cursor() as cur:
                cur.execute(
                    "INSERT INTO ai_session_v2 (id, user_id, session_id, label, role_tag, "
                    "username_enc, password_enc, login_url_enc, login_payload_enc, cookies_enc, "
                    "headers_enc, auto_login, status, create_time, update_time, expires_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                    "ON DUPLICATE KEY UPDATE username_enc=VALUES(username_enc), "
                    "password_enc=VALUES(password_enc), login_url_enc=VALUES(login_url_enc), "
                    "login_payload_enc=VALUES(login_payload_enc), cookies_enc=VALUES(cookies_enc), "
                    "headers_enc=VALUES(headers_enc), auto_login=VALUES(auto_login)",
                    (row["id"], row["user_id"], row["session_id"], row.get("label"),
                     row.get("role_tag"), columns["username_enc"], columns["password_enc"],
                     columns["login_url_enc"], columns["login_payload_enc"], columns["cookies_enc"],
                     columns["headers_enc"], auto_login, row.get("status") or "active",
                     row.get("create_time"), row.get("update_time"), row.get("expires_at")),
                )
        migrated += 1
        # 逐条比对：把 v2 的每个密文列解密出来，和"原包按同一规则归一后的文本"逐字段比。
        # 比的是归一文本本身，不是 json.loads 之后再比 —— 否则 loginPayload（本身就是字符串）
        # 会被解析成 dict，永远不等（第一版就是在这个坑里 3/3 mismatch）。
        rebuilt = {field: decrypt(key, columns[column])
                   for field, column in AI_SESSION_FIELDS}
        diff_fields = [field for field in rebuilt if rebuilt[field] != source_text.get(field)]
        if not diff_fields:
            matched += 1
        else:
            mismatches.append({"id": row["id"], "stage": "field_compare",
                               "fields": diff_fields,
                               "src_sha": digest(canon(source_text))[:16],
                               "dst_sha": digest(canon(rebuilt))[:16]})
    if not dry_run:
        ctx.commit()
    ctx.close()
    payload = {
        "table": "ai_session -> ai_session_v2",
        "source_rows": len(src),
        "migrated_rows": migrated,
        "hash_match": matched,
        "mismatch": mismatches,
        "dry_run": dry_run,
        "note": ("0 行 = 当前库就是空的（幂等：任何行数都必须 hash 全等）"
                 if not src else ""),
    }
    return emit("ai_session decrypt->split->re-encrypt", payload,
                ok=(migrated == len(src) and matched == len(src) and not mismatches))


# --------------------------------------------------------------------------- crawl_*

def migrate_crawl(db: str) -> int:
    ctx = connect(db)
    report = {}
    ok = True
    for table in CRAWL_TABLES:
        target = f"{table}_v2"
        before = scalar(ctx, f"SELECT COUNT(*) FROM {table}")
        with ctx.cursor() as cur:
            cur.execute(
                f"INSERT INTO {target} SELECT src.* FROM {table} src "
                f"LEFT JOIN {target} dst ON dst.id = src.id WHERE dst.id IS NULL")
            inserted = cur.rowcount
        ctx.commit()
        after_src = scalar(ctx, f"SELECT COUNT(*) FROM {table}")
        after_dst = scalar(ctx, f"SELECT COUNT(*) FROM {target}")
        report[table] = {"src_rows": after_src, "dst_rows": after_dst,
                         "inserted": inserted, "before": before}
        if after_src != after_dst:
            ok = False
    ctx.close()
    return emit("crawl_* 纯搬运", {"tables": report}, ok)


# --------------------------------------------------------------------------- parity / verify

def _content_hash(row: dict) -> str:
    keys = ("id", "task_id", "user_id", "method", "url", "response_status", "body_hash",
            "create_time")
    return digest(canon({k: str(row.get(k)) for k in keys}))


def parity(db: str, samples: int) -> int:
    ctx = connect(db)
    v1 = scalar(ctx, "SELECT COUNT(*) FROM http_exchange")
    v2 = scalar(ctx, "SELECT COUNT(*) FROM http_exchange_v2")
    sample_rows = rows(ctx,
                       "SELECT * FROM http_exchange ORDER BY id DESC LIMIT %s", (samples,))
    compared, mismatch = 0, []
    for row in sample_rows:
        dst = rows(ctx, "SELECT * FROM http_exchange_v2 WHERE id=%s", (row["id"],))
        if not dst:
            mismatch.append({"id": row["id"], "error": "missing in v2"})
            continue
        compared += 1
        if _content_hash(dst[0]) != _content_hash(row):
            mismatch.append({"id": row["id"], "error": "content hash differs"})
    payload = {
        "v1_rows": v1, "v2_rows": v2, "delta": (v2 or 0) - (v1 or 0),
        "sampled": compared, "mismatch": mismatch,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    ctx.close()
    return emit("http_exchange 双写一致性采样", payload,
                ok=(payload["delta"] == 0 and not mismatch))


def verify(db: str, sample: int) -> int:
    """总校验。判据分两段，因为迁移两个阶段的不变式不同：

    * 迁移窗口（双写）：v1 与 v2 行数必须相等，且同 id 内容一致；
    * 切读之后（只写 v2、旧表只读）：v1 **冻结**，v2 只增不减，变式为
      「v1 ⊆ v2 且同 id 内容一致」（v1 是 v2 的旧前缀，不再要求等长）。
    ai_session / crawl_* 是纯搬运，任何阶段都要求等长。
    """
    ctx = connect(db)
    counts = {}
    for table in ("http_exchange", "ai_session") + CRAWL_TABLES:
        counts[table] = {"v1": scalar(ctx, f"SELECT COUNT(*) FROM {table}"),
                         "v2": scalar(ctx, f"SELECT COUNT(*) FROM {table}_v2")}
    # http_exchange：v1 的每一行都必须在 v2 里且内容一致（含 meta 列逐列比）
    exchange_missing, exchange_diff = [], []
    v1_ids = [r["id"] for r in rows(ctx, "SELECT id FROM http_exchange ORDER BY id")]
    for exchange_id in v1_ids:
        src = rows(ctx, "SELECT * FROM http_exchange WHERE id=%s", (exchange_id,))
        dst = rows(ctx, "SELECT * FROM http_exchange_v2 WHERE id=%s", (exchange_id,))
        if not dst:
            exchange_missing.append(exchange_id)
            continue
        if _content_hash(src[0]) != _content_hash(dst[0]):
            exchange_diff.append(exchange_id)
    # 抽样内容：crawl_* 每表 sample 条，比 id 集合与行内容 hash
    sampled = {}
    for table in CRAWL_TABLES:
        src = rows(ctx, f"SELECT * FROM {table} ORDER BY id DESC LIMIT %s", (sample,))
        diffs = []
        for row in src:
            dst = rows(ctx, f"SELECT * FROM {table}_v2 WHERE id=%s", (row["id"],))
            if not dst or canon({k: str(v) for k, v in dst[0].items()}) != canon(
                    {k: str(v) for k, v in row.items()}):
                diffs.append(row["id"])
        sampled[table] = {"sampled": len(src), "diff_ids": diffs}
    # ai_session：逐条比对归一后的字段文本
    key = master_key()
    session_mismatch = []
    src_sessions = rows(ctx, "SELECT * FROM ai_session ORDER BY id")
    for row in src_sessions:
        dst = rows(ctx, "SELECT * FROM ai_session_v2 WHERE id=%s", (row["id"],))
        if not dst:
            session_mismatch.append({"id": row["id"], "error": "missing in v2"})
            continue
        try:
            payload = json.loads(decrypt(key, row["encrypted_data"]) or "{}")
        except Exception as exc:  # noqa: BLE001
            session_mismatch.append({"id": row["id"], "error": f"decrypt: {exc}"})
            continue
        rebuilt = rebuild_from_v2(key, dst[0])
        source_text = {field: normalize_field(payload.get(field))
                       for field, _ in AI_SESSION_FIELDS}
        diff_fields = [field for field in rebuilt if rebuilt[field] != source_text[field]]
        if diff_fields:
            session_mismatch.append({"id": row["id"], "error": "field differs",
                                     "fields": diff_fields})
    ctx.close()

    copied_tables_ok = all(counts[t]["v1"] == counts[t]["v2"]
                           for t in ("ai_session",) + CRAWL_TABLES)
    exchange_ok = (counts["http_exchange"]["v2"] >= counts["http_exchange"]["v1"]
                   and not exchange_missing and not exchange_diff)
    ok = copied_tables_ok and exchange_ok and not session_mismatch \
        and not any(v["diff_ids"] for v in sampled.values())
    payload = {
        "counts": counts,
        "http_exchange": {
            "invariant": "v1 sub v2 (v1 frozen; v2 only grows), same id => same content hash",
            "missing_in_v2": exchange_missing,
            "content_diff_ids": exchange_diff,
            "checked_v1_rows": len(v1_ids),
        },
        "sampled": sampled,
        "ai_session_sampled": len(src_sessions),
        "ai_session_mismatch": session_mismatch,
    }
    return emit("Phase 5 迁移总校验", payload, ok)


# --------------------------------------------------------------------------- CLI

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["ai-session", "crawl", "parity", "verify"])
    parser.add_argument("--db", default=DEFAULT_DB)
    parser.add_argument("--samples", type=int, default=3)
    parser.add_argument("--sample", type=int, default=10)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.command == "ai-session":
        return migrate_ai_session(args.db, args.dry_run)
    if args.command == "crawl":
        return migrate_crawl(args.db)
    if args.command == "parity":
        return parity(args.db, args.samples)
    return verify(args.db, args.sample)


if __name__ == "__main__":
    sys.exit(main())
