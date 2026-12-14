"""auth_session 保险箱测试（``app/auth/session_vault.py``）。

盯的是四类**可验证的承诺**，不测实现细节：

1. **密文格式**：``base64(iv12 || ct || tag16)``，与 backend ``ApiKeyEncryptor``
   逐字节同布局（GCM 的 ``doFinal`` = ``ct||tag``）；
2. **明文不落库**：既检查 INSERT 列集合里没有 ``cookies``/``headers``，也真的
   去 grep sqlite 文件（含 ``-wal``，写完先 checkpoint）字节确认标记串不在里面；
3. **唯一键与生命周期**：``uk_auth_session_task_label`` 冲突时退化成覆盖，过期/
   撤销/越权一律取不到，``purge_expired`` 只删过宽限期的；
4. **密钥 fail-closed**：缺 key / 长度不对直接抛，绝不降级成明文。

主键派生与 executor 对齐这条，直接读 ``app/agent/executor.py`` 源码做字符串断言
——它是协议的一部分，靠注释对齐不够硬。
"""

from __future__ import annotations

import base64
import json
import sqlite3
import time
import uuid
from pathlib import Path

import pytest

from app import db
from app.auth import session_vault as vault_mod
from app.auth.session_vault import (
    DEFAULT_TTL_SECONDS,
    ENV_KEY,
    INSERT_COLUMNS,
    MAX_TTL_SECONDS,
    MIN_TTL_SECONDS,
    AuthSessionVault,
    SessionCipherError,
    SessionConflict,
    SessionInvalid,
    SessionKeyError,
    SessionUnauthorized,
    decrypt_json,
    encrypt_json,
    is_usable,
    load_key,
    session_id_for,
    ttl_seconds,
)
from app.auth.sessions import SessionNotFound

#: 固定假密钥（32 字节）。测试不读真实环境变量，也不把密钥写进任何断言输出。
KEY = bytes(range(32))
TASK = "task-vault-1"
OTHER_TASK = "task-vault-2"
USER = 7
OTHER_USER = 8

#: 刻意好 grep 的明文标记：只要它们出现在库文件字节里，就是"明文落库"。
COOKIE_VALUE = "SESSION_PLAINTEXT_COOKIE_VALUE_9f13"
HEADER_VALUE = "SESSION_PLAINTEXT_HEADER_VALUE_4a77"


# --------------------------------------------------------------------- 夹具


@pytest.fixture()
def db_file(tmp_path: Path) -> Path:
    """真实文件库（不是 ``:memory:``）：只有这样才能 grep 落盘字节。"""
    return tmp_path / "vault.db"


@pytest.fixture()
def conn(db_file: Path) -> sqlite3.Connection:
    connection = db.connect(str(db_file))
    db.ensure_schema(connection)
    yield connection
    connection.close()


@pytest.fixture()
def vault(conn: sqlite3.Connection) -> AuthSessionVault:
    return AuthSessionVault(conn, key=KEY)


def body(**overrides) -> dict:
    """一份标准写入入参（camelCase，与 executor 的线上格式一致）。"""
    payload: dict = {
        "label": "alice",
        "roleTag": "user",
        "cookies": {"sid": COOKIE_VALUE, "csrf": "csrf-1"},
        "headers": {"X-Lab-Role": HEADER_VALUE},
        "ttlSeconds": 3600,
    }
    payload.update(overrides)
    return payload


# --------------------------------------------------------------------- 加解密


def test_encrypt_json_layout_matches_backend_java() -> None:
    """``base64(iv[12] || ct || tag[16])``：Java ``ApiKeyEncryptor`` 同布局。"""
    plain_value = {"a": 1, "b": "中文"}
    cipher = encrypt_json(plain_value, key=KEY)
    blob = base64.b64decode(cipher)
    plain = json.dumps(
        plain_value, ensure_ascii=False, separators=(",", ":"), sort_keys=False
    ).encode("utf-8")

    # 前 12 字节是 IV，接下来是"密文 + 16 字节 tag"，最后 16 字节是 tag。
    assert len(blob) == vault_mod.IV_LEN + len(plain) + vault_mod.TAG_LEN
    assert len(blob) - vault_mod.IV_LEN - vault_mod.TAG_LEN == len(plain)
    assert blob[vault_mod.IV_LEN:] != plain  # 真的加密了，不是"base64 一下"
    assert decrypt_json(cipher, key=KEY) == plain_value


def test_encrypt_json_uses_fresh_iv_every_time() -> None:
    """同一明文两次加密必须不同（GCM 复用 nonce 会直接泄漏明文）。"""
    first = encrypt_json({"x": 1}, key=KEY)
    second = encrypt_json({"x": 1}, key=KEY)
    assert first != second
    assert base64.b64decode(first)[:12] != base64.b64decode(second)[:12]
    assert decrypt_json(first, key=KEY) == decrypt_json(second, key=KEY) == {"x": 1}


def test_decrypt_json_rejects_wrong_key_and_broken_cipher() -> None:
    cipher = encrypt_json({"x": 1}, key=KEY)
    with pytest.raises(SessionCipherError):
        decrypt_json(cipher, key=bytes(range(1, 33)))
    with pytest.raises(SessionCipherError):
        decrypt_json("not-base64!!", key=KEY)
    with pytest.raises(SessionCipherError):
        decrypt_json(base64.b64encode(b"short").decode(), key=KEY)
    with pytest.raises(SessionCipherError):
        decrypt_json("@@@@", key=KEY)
    # 空串是"这一列本来就没内容"（Java 侧同义），不是错误
    assert decrypt_json("", key=KEY) is None


# --------------------------------------------------------------------- 密钥


def test_load_key_accepts_hex_and_base64(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_KEY, KEY.hex())
    assert load_key() == KEY
    monkeypatch.setenv(ENV_KEY, base64.b64encode(KEY).decode())
    assert load_key() == KEY
    # 首尾空白/换行不该破坏解析（.env 里很常见）
    monkeypatch.setenv(ENV_KEY, "  " + base64.b64encode(KEY).decode() + "\n")
    assert load_key() == KEY


def test_load_key_fails_closed_without_plaintext_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """缺 key / 长度不对 / 不是合法编码 → 一律 SessionKeyError。"""
    monkeypatch.delenv(ENV_KEY, raising=False)
    with pytest.raises(SessionKeyError):
        load_key()

    monkeypatch.setenv(ENV_KEY, base64.b64encode(b"short-key").decode())
    with pytest.raises(SessionKeyError) as short:
        load_key()
    assert "32 字节" in str(short.value)

    monkeypatch.setenv(ENV_KEY, "这不是base64")
    with pytest.raises(SessionKeyError):
        load_key()

    monkeypatch.setenv(ENV_KEY, "")
    with pytest.raises(SessionKeyError):
        load_key()


def test_vault_constructor_requires_key(monkeypatch: pytest.MonkeyPatch,
                                        conn: sqlite3.Connection) -> None:
    monkeypatch.delenv(ENV_KEY, raising=False)
    with pytest.raises(SessionKeyError):
        AuthSessionVault(conn)
    with pytest.raises(SessionKeyError):
        AuthSessionVault(conn, key=b"too-short")
    assert conn.execute("SELECT COUNT(*) FROM auth_session").fetchone()[0] == 0


# --------------------------------------------------------------------- TTL


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, DEFAULT_TTL_SECONDS),
        (3600, 3600),
        (1800, 1800),
        ("1800", 1800),
        ("90s", 90),
        ("30m", 1800),
        ("6h", 21600),
        ("7d", 7 * 86400),
        ("2W", 2 * 7 * 86400),
        ("12 h", 43200),
        ("abc", DEFAULT_TTL_SECONDS),
        ("", DEFAULT_TTL_SECONDS),
        (-5, DEFAULT_TTL_SECONDS),
        (0, DEFAULT_TTL_SECONDS),
        (True, DEFAULT_TTL_SECONDS),
        ("1s", MIN_TTL_SECONDS),          # 最短 30 秒
        ("365d", MAX_TTL_SECONDS),        # 最长 30 天
    ],
)
def test_ttl_seconds_parsing(raw: object, expected: int) -> None:
    assert ttl_seconds(raw) == expected


def test_is_usable_ttl_and_revocation() -> None:
    now = time.time()
    assert is_usable({"expires_at": now + 60, "revoked_at": None}, now) is True
    assert is_usable({"expires_at": now - 1, "revoked_at": None}, now) is False
    assert is_usable({"expires_at": None, "revoked_at": None}, now) is True
    assert is_usable({"expires_at": now + 60, "revoked_at": now}, now) is False
    assert is_usable(None, now) is False


# ------------------------------------------------------------ 主键派生对齐


def test_session_id_for_matches_executor_rule() -> None:
    """主键派生必须与 ``app/agent/executor.py`` 逐字一致（协议，不是实现细节）。"""
    expected = str(uuid.uuid5(uuid.NAMESPACE_URL, f"aias://task/{TASK}/session/alice"))
    assert session_id_for(TASK, "alice") == expected
    assert session_id_for(f" {TASK} ", " alice ") == expected  # 两侧都 strip
    assert session_id_for(TASK, "alice") != session_id_for(OTHER_TASK, "alice")

    executor = Path(__file__).resolve().parents[1] / "app" / "agent" / "executor.py"
    source = executor.read_text(encoding="utf-8")
    assert "aias://task/{tid}/session/{session_key}" in source, (
        "executor 的派生模板变了：session_id_for 必须一起改"
    )
    assert "uuid.uuid5(uuid.NAMESPACE_URL" in source
    assert "session_key = spec.session_id or spec.label" in source, (
        "executor 的 session key 取值规则变了：session_id_for 的第二个参数语义要跟着改"
    )


# --------------------------------------------------------------------- 写入


def test_create_then_get_decrypted_roundtrip(vault: AuthSessionVault) -> None:
    view = vault.create(TASK, USER, body())

    assert view["id"] == session_id_for(TASK, "alice")
    assert view["replaced"] is False
    assert view["task_id"] == TASK
    assert view["user_id"] == USER
    assert view["role_tag"] == "user"
    assert view["cookies_count"] == 2
    assert view["headers_count"] == 1
    assert view["cookie_names"] == ["sid", "csrf"]
    assert view["usable"] is True
    # 元信息视图不回显任何明文
    assert "cookies" not in view and "headers" not in view

    plain = vault.get_decrypted(TASK, view["id"])
    assert plain["cookies"] == {"sid": COOKIE_VALUE, "csrf": "csrf-1"}
    assert plain["headers"] == {"X-Lab-Role": HEADER_VALUE}
    assert plain["label"] == "alice"


def test_create_honours_session_id_derivation(vault: AuthSessionVault) -> None:
    """给了 ``sessionId`` 就按它派生（executor 传的是 sessionId，不是 label）。"""
    view = vault.create(TASK, USER, body(label="worker-1", sessionId="sess-abc"))
    assert view["id"] == session_id_for(TASK, "sess-abc")
    assert vault.session_id_for(TASK, "sess-abc") == view["id"]
    assert vault.get_decrypted(TASK, view["id"])["label"] == "worker-1"


def test_create_accepts_snake_case_payload(vault: AuthSessionVault) -> None:
    view = vault.create(TASK, USER, {
        "label": "snake",
        "role_tag": "admin",
        "cookies": {"sid": COOKIE_VALUE},
        "headers": {"X-A": HEADER_VALUE},
        "ttl_seconds": "30m",
        "source_evidence_id": "ev-1",
    })
    assert view["role_tag"] == "admin"
    assert view["source_evidence_id"] == "ev-1"
    assert view["expires_at"] - view["created_at"] == pytest.approx(1800, abs=2)


def test_create_rejects_anonymous_and_missing_label(vault: AuthSessionVault) -> None:
    with pytest.raises(SessionUnauthorized):
        vault.create(TASK, 0, body())
    with pytest.raises(SessionInvalid):
        vault.create(TASK, USER, body(label="   "))
    with pytest.raises(SessionInvalid):
        vault.create("", USER, body())


def test_plaintext_never_reaches_the_database(
    vault: AuthSessionVault, conn: sqlite3.Connection, db_file: Path
) -> None:
    """明文只在内存里：INSERT 列集合没有 cookies/headers，库文件字节里也没有标记串。"""
    view = vault.create(TASK, USER, body())

    # ① 列集合契约
    assert "cookies" not in INSERT_COLUMNS
    assert "headers" not in INSERT_COLUMNS
    assert "cookies_enc" in INSERT_COLUMNS
    assert "headers_enc" in INSERT_COLUMNS

    # ② 落库的确实是密文，且能用密钥解回来
    row = conn.execute(
        "SELECT cookies_enc, headers_enc FROM auth_session WHERE id = ?", (view["id"],)
    ).fetchone()
    assert row["cookies_enc"] and row["cookies_enc"] != json.dumps(
        {"sid": COOKIE_VALUE, "csrf": "csrf-1"}
    )
    assert decrypt_json(row["cookies_enc"], key=KEY) == {
        "sid": COOKIE_VALUE, "csrf": "csrf-1"
    }

    # ③ 真去读文件字节（WAL 也要看：写完不 checkpoint 时数据还在 -wal 里）
    conn.execute("PRAGMA wal_checkpoint(FULL)")
    raw = b"".join(
        Path(str(db_file) + suffix).read_bytes()
        for suffix in ("", "-wal", "-shm")
        if Path(str(db_file) + suffix).exists()
    )
    assert COOKIE_VALUE.encode() not in raw, "cookie 明文落进了库文件"
    assert HEADER_VALUE.encode() not in raw, "header 明文落进了库文件"
    assert b"auth_session" in raw  # 反向确认：确实读到了这张表的页


# --------------------------------------------------------------------- 唯一键


def test_unique_task_label_index_is_enforced(
    vault: AuthSessionVault, conn: sqlite3.Connection
) -> None:
    """裸 SQL 撞 ``uk_auth_session_task_label`` 必须报错（证明约束真的在）。"""
    vault.create(TASK, USER, body())
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            f"INSERT INTO auth_session ({', '.join(INSERT_COLUMNS)}) "
            f"VALUES ({', '.join('?' for _ in INSERT_COLUMNS)})",
            (
                str(uuid.uuid4()), TASK, USER, "alice", "user", "x", "y",
                time.time(), time.time() + 60, None, "",
            ),
        )


def test_same_label_is_replaced_not_duplicated(
    vault: AuthSessionVault, conn: sqlite3.Connection
) -> None:
    """同 label 重建 = 覆盖（与 Java ``create`` 同语义），主键与 created_at 保持。"""
    first = vault.create(TASK, USER, body())
    second = vault.create(TASK, USER, body(cookies={"sid": "rotated"}))

    assert second["replaced"] is True
    assert second["id"] == first["id"]
    assert second["created_at"] == first["created_at"]
    rows = conn.execute(
        "SELECT id FROM auth_session WHERE task_id = ? AND label = 'alice'", (TASK,)
    ).fetchall()
    assert len(rows) == 1
    assert vault.get_decrypted(TASK, first["id"])["cookies"] == {"sid": "rotated"}


def test_id_occupied_by_another_label_is_a_conflict(vault: AuthSessionVault) -> None:
    """id 已被别的 label 占用 → 409（无法覆盖，必须让调用方换 sessionId）。"""
    first = vault.create(TASK, USER, body())
    with pytest.raises(SessionConflict) as conflict:
        vault.create(TASK, USER, body(label="bob", id=first["id"]))
    assert "已被占用" in str(conflict.value)


# --------------------------------------------------------------------- 读/生命周期


def test_expired_session_is_not_readable(vault: AuthSessionVault,
                                        conn: sqlite3.Connection) -> None:
    view = vault.create(TASK, USER, body())
    conn.execute(
        "UPDATE auth_session SET expires_at = ? WHERE id = ?",
        (time.time() - 1, view["id"]),
    )
    with pytest.raises(SessionNotFound):
        vault.get_decrypted(TASK, view["id"])
    listed = vault.list(TASK, USER)
    assert listed[0]["usable"] is False
    assert listed[0]["active"] is False


def test_get_decrypted_enforces_task_scope(vault: AuthSessionVault) -> None:
    view = vault.create(TASK, USER, body())
    with pytest.raises(SessionNotFound):
        vault.get_decrypted(OTHER_TASK, view["id"])
    with pytest.raises(SessionNotFound):
        vault.get_decrypted(TASK, "does-not-exist")
    with pytest.raises(SessionNotFound):
        vault.get_decrypted(TASK, "")


def test_list_returns_metadata_only(vault: AuthSessionVault) -> None:
    vault.create(TASK, USER, body())
    vault.create(TASK, USER, body(label="bob", cookies={"sid": "bob-sid"}))
    vault.create(TASK, OTHER_USER, body(label="other-user"))

    rows = vault.list(TASK, USER)
    assert len(rows) == 2
    for row in rows:
        assert "cookies" not in row and "headers" not in row
        assert row["user_id"] == USER
        assert row["cookies_count"] >= 1


def test_revoke_makes_session_unreadable_and_is_idempotent(
    vault: AuthSessionVault, conn: sqlite3.Connection
) -> None:
    view = vault.create(TASK, USER, body())
    revoked = vault.revoke(TASK, USER, view["id"])
    assert revoked["revoked"] is True
    assert revoked["revoked_at"] is not None
    first_stamp = revoked["revoked_at"]

    with pytest.raises(SessionNotFound):
        vault.get_decrypted(TASK, view["id"])

    again = vault.revoke(TASK, USER, view["id"])
    assert again["revoked_at"] == first_stamp, "重复吊销不该覆盖第一次的时间"

    # 同 task 但别的 user 不能吊销
    with pytest.raises(SessionNotFound):
        vault.revoke(TASK, OTHER_USER, view["id"])

    # 重新 create 同一 label 会把 revoked_at 清掉（覆盖语义）
    recreated = vault.create(TASK, USER, body(cookies={"sid": "fresh"}))
    assert recreated["revoked_at"] is None
    assert vault.get_decrypted(TASK, view["id"])["cookies"] == {"sid": "fresh"}
    assert conn.execute("SELECT COUNT(*) FROM auth_session").fetchone()[0] == 1


def test_revoke_by_label_revokes_only_that_label(vault: AuthSessionVault) -> None:
    alice = vault.create(TASK, USER, body())
    bob = vault.create(TASK, USER, body(label="bob"))

    revoked = vault.revoke_by_label(TASK, USER, "alice")
    assert len(revoked) == 1
    assert revoked[0]["id"] == alice["id"]
    assert revoked[0]["revoked"] is True

    with pytest.raises(SessionNotFound):
        vault.get_decrypted(TASK, alice["id"])
    assert vault.get_decrypted(TASK, bob["id"])["label"] == "bob"

    with pytest.raises(SessionInvalid):
        vault.revoke_by_label(TASK, USER, "  ")
    assert vault.revoke_by_label(TASK, USER, "nobody") == []


def test_purge_expired_keeps_rows_within_grace(
    vault: AuthSessionVault, conn: sqlite3.Connection
) -> None:
    """宽限期内的过期/吊销行必须留着（排障要看原记录）。"""
    old_expired = vault.create(TASK, USER, body(label="old-expired"))
    fresh_expired = vault.create(TASK, USER, body(label="fresh-expired"))
    old_revoked = vault.create(TASK, USER, body(label="old-revoked"))
    alive = vault.create(TASK, USER, body(label="alive"))

    now = time.time()
    conn.execute("UPDATE auth_session SET expires_at = ? WHERE id = ?",
                 (now - 7 * 3600, old_expired["id"]))          # 过期 7h > 宽限 6h → 删
    conn.execute("UPDATE auth_session SET expires_at = ? WHERE id = ?",
                 (now - 3600, fresh_expired["id"]))            # 过期 1h → 保留
    conn.execute("UPDATE auth_session SET revoked_at = ? WHERE id = ?",
                 (now - 7 * 3600, old_revoked["id"]))          # 吊销 7h → 删

    assert vault.purge_expired() == 2

    remaining = {row["label"] for row in vault.list(TASK, USER)}
    assert remaining == {"fresh-expired", "alive"}
    assert vault.get_decrypted(TASK, alive["id"])["label"] == "alive"

    # 宽限期可调：grace_hours=0 时刚过期的那条也会被清掉
    assert vault.purge_expired(grace_hours=0) == 1
