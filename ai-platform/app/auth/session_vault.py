"""auth_session 保险箱（B1）：AES-256-GCM 密文 + TTL + 撤销 + 过期清理。

**为什么要有这一层**：登录态（cookies / headers）是「能直接冒充用户」的凭据，
一旦以明文进库，任何能读 sqlite 文件的人（备份、`/data` 挂载、误提交的
`data/aias.db`）就拿到了全部会话。所以：

* 落库的**只有密文**——``cookies_enc`` / ``headers_enc`` 两列存
  ``base64(iv[12] || ciphertext || tag[16])``，与 backend
  ``util/ApiKeyEncryptor.java`` **逐字节同格式**（GCM 的 ``doFinal`` 输出即
  ``ct||tag``，Java 侧只是把 iv 拼在前面再 base64），于是两边可互换解密；
* 明文只出现在进程内存里（``create`` 入参 / ``get_decrypted`` 返回值），
  日志里不打印 cookies/headers；
* **密钥缺失一律 fail-closed**：``load_key()`` 抛 :class:`SessionKeyError`，
  调用方拿到 503，而不是"没配置就存明文"。

**会话归属与生命周期**：``(task_id, label)`` 唯一（``uk_auth_session_task_label``），
``expires_at`` 到期即不可用（``is_usable`` 当场判，不依赖清理任务），
``revoked_at`` 非空即失效，``purge_expired`` 只在宽限期后做物理删除。

**主键派生规则（硬约束）**：``session_id_for(task_id, session_key)`` 必须与
``app/agent/executor.py`` 的 ``_dispatch_session_create`` /
``_dispatch_session_switch`` 完全一致——
``uuid5(NAMESPACE_URL, f"aias://task/{task_id}/session/{session_key}")``，
其中 ``session_key = sessionId or label``。理由：跨进程/重启都要能**复算**同一个
主键，``session_switch`` 才能只凭 ``sessionId`` 回来验归属，模型也不用记两个 id。
本文件 ``tests/test_auth_session_vault.py::test_session_id_for_matches_executor_rule``
直接读 ``executor.py`` 源码对齐这条规则。

**与 Java 侧的两处有记录的差异**（不是遗漏）：

1. TTL 解析多支持带单位写法（``"6h"`` / ``"30m"`` / ``"7d"``），且上限放到
   ``MAX_TTL_SECONDS``（30 天）；Java ``AuthSessionService`` 的
   ``MAX_TTL_SECONDS`` 是 86400（24h），带单位的字符串在那边会被当成非法值
   回落成默认 3600。前端/AI 想表达"7 天"时，sqlite 侧按意图存，Java 侧截断。
2. ``create`` 在调用方没给合法 ``id`` 时，用 ``session_id_for(task, label)``
   **派生**而不是随机 uuid4（Java 是随机）。派生让"同一 label 重建"天然幂等，
   与 executor 的复算口径一致。
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import os
import re
import sqlite3
import time
import uuid
from typing import Any, Callable, Mapping

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.auth.sessions import SessionError, SessionNotFound
from app.db import transaction

logger = logging.getLogger(__name__)

__all__ = [
    "DEFAULT_GRACE_HOURS",
    "DEFAULT_TTL_SECONDS",
    "ENV_KEY",
    "INSERT_COLUMNS",
    "MAX_TTL_SECONDS",
    "MIN_TTL_SECONDS",
    "AuthSessionVault",
    "SessionCipherError",
    "SessionConflict",
    "SessionInvalid",
    "SessionKeyError",
    "SessionUnauthorized",
    "SessionVaultError",
    "decrypt_json",
    "encrypt_json",
    "is_usable",
    "load_key",
    "session_id_for",
    "ttl_seconds",
]

# --------------------------------------------------------------------- 常量

#: 主密钥环境变量。backend 侧叫 ``AI_CONFIG_ENCRYPT_KEY``（不带 AIAS_ 前缀，
#: 因为它读的是 Spring 的 ``ai.config.encrypt-key``）；ai-platform 独立进程，
#: 用自己的名字，避免与 backend 的 .env 变量串味。
ENV_KEY = "AIAS_CONFIG_ENCRYPT_KEY"

#: AES-256 主密钥长度（字节）。
KEY_LEN = 32
#: GCM nonce 长度：12 字节（RFC 5116 推荐值，Java 侧 ``IV_LEN`` 同值）。
IV_LEN = 12
#: GCM tag 长度：16 字节（Java 侧 ``TAG_BITS = 128``）。
TAG_LEN = 16

#: 默认 TTL：1 小时，与 Java ``AuthSessionService.DEFAULT_TTL_SECONDS`` 对齐。
DEFAULT_TTL_SECONDS = 3600
#: 最短 TTL：30 秒（挡掉 ``ttlSeconds=0`` 这种"建完立刻过期"的写入）。
MIN_TTL_SECONDS = 30
#: 最长 TTL：30 天。见模块头注释第 1 条差异。
MAX_TTL_SECONDS = 30 * 24 * 3600

#: 清理宽限期：过期/已吊销的记录先留 6 小时，便于排障与审计后再物理删除。
DEFAULT_GRACE_HOURS = 6

TABLE = "auth_session"

#: INSERT 的列清单。**这是"明文不落库"的机器可检查点**：只有 ``*_enc`` 列，
#: 没有 ``cookies`` / ``headers``。测试直接断言本常量里不含这两个名字，
#: 再去 grep 数据库文件字节确认明文确实没进去。
INSERT_COLUMNS: tuple[str, ...] = (
    "id",
    "task_id",
    "user_id",
    "label",
    "role_tag",
    "cookies_enc",
    "headers_enc",
    "created_at",
    "expires_at",
    "revoked_at",
    "source_evidence_id",
)

_INSERT_SQL = (
    f"INSERT INTO {TABLE} ({', '.join(INSERT_COLUMNS)}) "
    f"VALUES ({', '.join('?' for _ in INSERT_COLUMNS)})"
)
_SELECT_SQL = (
    f"SELECT {', '.join(INSERT_COLUMNS)} FROM {TABLE}"
)

#: 主键必须是 UUID 形状（列声明成 CHAR(36)，与 Java 的 ``UUID_PATTERN`` 同义）。
_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

#: 带单位 TTL 的写法：``90`` / ``90s`` / ``6h`` / ``30m`` / ``7d`` / ``2w``。
_TTL_RE = re.compile(r"^(?P<num>[0-9]+(?:\.[0-9]+)?)\s*(?P<unit>[smhdw]?)$")
_TTL_UNITS: dict[str, int] = {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}

#: 主键派生模板与命名空间。**改这里等于改协议**：executor 侧是硬编码同一条
#: f-string，两边必须一起改（测试会对源码做字符串断言）。
SESSION_ID_NAMESPACE = uuid.NAMESPACE_URL
SESSION_ID_TEMPLATE = "aias://task/{task_id}/session/{session_key}"


# --------------------------------------------------------------------- 异常


class SessionKeyError(RuntimeError):
    """主密钥不可用（未配置 / 不是 32 字节）。

    单独继承 ``RuntimeError`` 而不是 ``SessionError``：它不是"某个会话的问题"，
    而是**整个保险箱拒绝工作**的信号，调用方应回 503 而不是 404/400。
    """


class SessionVaultError(SessionError):
    """保险箱错误基类：带 HTTP 状态码，router 直接映射成响应。"""

    status_code = 500


class SessionUnauthorized(SessionVaultError):
    """没有可信身份（``user_id`` 缺失）：与 Java ``create`` 的 401 同义。"""

    status_code = 401


class SessionInvalid(SessionVaultError):
    """入参不合法（缺 task_id / label，TTL 无法解析等）。"""

    status_code = 400


class SessionConflict(SessionVaultError):
    """唯一键冲突且无法按覆盖语义收敛（例如 id 被另一 label 占用）。"""

    status_code = 409


class SessionCipherError(SessionVaultError):
    """密文损坏 / 密钥不匹配：解不开就是解不开，绝不返回空 dict 冒充成功。"""

    status_code = 500


# --------------------------------------------------------------------- 工具


def _text(value: Any) -> str:
    """转字符串并去首尾空白（``None`` → ``""``）。"""
    if value is None:
        return ""
    return str(value).strip()


def _epoch(value: Any) -> float | None:
    """把 sqlite 里的时间列转成秒级浮点（``None`` 原样返回）。"""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value))
    except (TypeError, ValueError):
        return None


def _row_get(row: Any, key: str) -> Any:
    """统一从 ``sqlite3.Row`` / ``Mapping`` / 对象上取一个字段。"""
    if isinstance(row, sqlite3.Row):
        return row[key] if key in row.keys() else None
    if isinstance(row, Mapping):
        return row.get(key)
    return getattr(row, key, None)


def _string_map(value: Any) -> dict[str, str]:
    """cookies/headers 统一成 ``{str: str}``。

    HTTP 语义里 cookie 值与 header 值本来就是文本；这里显式转字符串，避免
    json 反序列化回 ``1`` / ``true`` 后又被当成别的类型写回请求。
    """
    if not isinstance(value, Mapping):
        return {}
    return {str(key): "" if item is None else str(item) for key, item in value.items()}


# --------------------------------------------------------------------- 密钥


def load_key(env: Mapping[str, str] | None = None) -> bytes:
    """读 ``AIAS_CONFIG_ENCRYPT_KEY`` 并解成 32 字节原始密钥。

    支持两种编码（都要 32 字节原始长度）：

    * **hex**：64 个十六进制字符（``openssl rand -hex 32``）；
    * **base64**：44 个字符的标准 base64（``openssl rand -base64 32``，
      与 Java ``ApiKeyEncryptor`` 认的格式一致）。

    缺失 / 编码不合法 / 解出来不是 32 字节 → :class:`SessionKeyError`。
    **没有明文降级分支**：调用方拿不到 key 就必须停下来，不能"那就先存明文吧"。
    """
    source = os.environ if env is None else env
    raw = _text(source.get(ENV_KEY)).replace("\n", "").replace("\r", "")
    if not raw:
        raise SessionKeyError(
            f"{ENV_KEY} 未配置：会话必须加密落库，缺失密钥时拒绝工作"
            "（生成方式：openssl rand -base64 32）"
        )

    # 先认 hex：64 字符且全是十六进制。64 位 base64 不可能编码出 32 字节
    # （32 字节 → 44 字符），所以这个顺序不会误判合法 base64。
    if len(raw) == KEY_LEN * 2 and all(ch in "0123456789abcdefABCDEF" for ch in raw):
        data = bytes.fromhex(raw)
    else:
        try:
            data = base64.b64decode(raw, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise SessionKeyError(
                f"{ENV_KEY} 既不是 64 位 hex 也不是合法 base64"
            ) from exc

    if len(data) != KEY_LEN:
        raise SessionKeyError(
            f"{ENV_KEY} 解码后必须是 {KEY_LEN} 字节，当前 {len(data)} 字节"
        )
    return data


# --------------------------------------------------------------------- 加解密


def _aesgcm(key: bytes) -> AESGCM:
    if len(key) != KEY_LEN:
        raise SessionKeyError(f"密钥必须是 {KEY_LEN} 字节，当前 {len(key)} 字节")
    return AESGCM(key)


def encrypt_json(value: Any, *, key: bytes) -> str:
    """把任意 JSON 可序列化值加密成 ``base64(iv || ct || tag)``。

    IV 每次随机（12 字节），因此同一份明文两次加密结果不同——这是 GCM 的
    硬要求（nonce 复用会直接泄漏明文并破坏认证性），测试里用"两次密文不等"
    盯住这一点。

    输出格式与 backend ``ApiKeyEncryptor.encrypt`` **逐字节兼容**：
    那边 ``Cipher.doFinal`` 返回的 ``ct`` 已经包含 16 字节 tag，拼上 iv 再
    base64，正是这里的布局。
    """
    gcm = _aesgcm(key)
    plain = json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=False)
    iv = os.urandom(IV_LEN)
    sealed = gcm.encrypt(iv, plain.encode("utf-8"), None)  # ct || tag
    return base64.b64encode(iv + sealed).decode("ascii")


def decrypt_json(cipher: str, *, key: bytes) -> Any:
    """解密 :func:`encrypt_json` 的输出；任何不一致都抛 :class:`SessionCipherError`。"""
    if not cipher:
        return None
    try:
        blob = base64.b64decode(cipher, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise SessionCipherError("密文不是合法 base64（会话记录损坏）") from exc
    if len(blob) < IV_LEN + TAG_LEN:
        raise SessionCipherError(
            f"密文过短（{len(blob)} 字节，至少需要 {IV_LEN + TAG_LEN}）"
        )
    iv, sealed = blob[:IV_LEN], blob[IV_LEN:]
    try:
        plain = _aesgcm(key).decrypt(iv, sealed, None)
    except InvalidTag as exc:
        raise SessionCipherError("会话解密失败（密文损坏或密钥不匹配）") from exc
    try:
        return json.loads(plain.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SessionCipherError("解密后的内容不是合法 JSON") from exc


# --------------------------------------------------------------------- 时间


def is_usable(session: Any, now: float | None = None) -> bool:
    """会话当前是否可用：未撤销且未过期。

    ``expires_at`` 为 ``None`` 视为不过期（与 Java ``isUsable`` 一致：
    ``expiresAt == null`` 时只受 ``revoked_at`` 约束）。
    """
    if session is None:
        return False
    if _epoch(_row_get(session, "revoked_at")) is not None:
        return False
    expires_at = _epoch(_row_get(session, "expires_at"))
    if expires_at is None:
        return True
    return expires_at > (time.time() if now is None else float(now))


def ttl_seconds(raw: Any = None) -> int:
    """把 TTL 入参归一成秒数。

    支持：

    * 数字 / 数字字符串：``3600``、``"1800"``；
    * 带单位：``"90s"``、``"30m"``、``"6h"``、``"7d"``、``"2w"``（大小写不敏感）。

    解析不出来 → 回落 :data:`DEFAULT_TTL_SECONDS`（与 Java 的宽容语义一致：
    TTL 写错不该导致建会话失败）；非正数同样回落。结果夹在
    ``[MIN_TTL_SECONDS, MAX_TTL_SECONDS]`` 之间——见模块头注释第 1 条差异。
    """
    if raw is None or isinstance(raw, bool):
        return DEFAULT_TTL_SECONDS
    if isinstance(raw, (int, float)):
        value = float(raw)
    else:
        match = _TTL_RE.match(_text(raw).lower())
        if match is None:
            return DEFAULT_TTL_SECONDS
        value = float(match.group("num")) * _TTL_UNITS[match.group("unit")]
    seconds = int(value)
    if seconds <= 0:
        return DEFAULT_TTL_SECONDS
    return max(MIN_TTL_SECONDS, min(MAX_TTL_SECONDS, seconds))


def session_id_for(task_id: str, label: str) -> str:
    """按 executor 的规则派生 auth_session 主键（见模块头注释）。

    ``label`` 这个位置放的是 **session key**：executor 里
    ``session_key = spec.session_id or spec.label``，所以有 ``sessionId`` 时
    传 ``sessionId``，没有时才传 label。
    """
    return str(uuid.uuid5(
        SESSION_ID_NAMESPACE,
        SESSION_ID_TEMPLATE.format(task_id=_text(task_id), session_key=_text(label)),
    ))


# --------------------------------------------------------------------- 保险箱


class AuthSessionVault:
    """``auth_session`` 表上的加密读写。

    ``key`` 不传就走 :func:`load_key`（构造即失败，避免"先建起来，写的时候才
    发现没密钥"）；``clock`` 只给测试用，注入固定时间可以不做 sleep 就测过期。
    """

    def __init__(
        self,
        conn: sqlite3.Connection,
        key: bytes | None = None,
        *,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._conn = conn
        self._key = key if key is not None else load_key()
        if len(self._key) != KEY_LEN:
            raise SessionKeyError(f"密钥必须是 {KEY_LEN} 字节，当前 {len(self._key)} 字节")
        self._clock = clock or time.time

    # -- 只读属性 -------------------------------------------------------- #
    @property
    def key(self) -> bytes:
        """当前密钥（只读；调用方不该把它写进日志/响应）。"""
        return self._key

    def now(self) -> float:
        return float(self._clock())

    # -- 写 -------------------------------------------------------------- #
    def create(self, task_id: str, user_id: int, body: Mapping[str, Any]) -> dict[str, Any]:
        """建/换一个会话，返回元信息视图（**不含明文**）与 ``replaced`` 标记。

        语义与 Java ``AuthSessionService.create`` 一致：

        * 同一 ``(task_id, label)`` 已存在 → **覆盖**（AI 重登复用同一 label
          是常态，回 409 只会逼模型改名，会话越堆越多），主键保持不变；
        * 覆盖时 ``revoked_at`` 被清空、``expires_at`` 重算，``created_at``
          保留第一次写入的时间（审计要看"这条会话什么时候第一次建立"）。

        入参 ``body`` 支持 camelCase（executor/backend 的线上格式）与
        snake_case 两种写法：``label`` / ``roleTag|role_tag`` / ``cookies`` /
        ``headers`` / ``ttlSeconds|ttl_seconds`` / ``sourceEvidenceId|
        source_evidence_id`` / ``id`` / ``sessionId|session_id``。
        """
        tid = _text(task_id)
        if not tid:
            raise SessionInvalid("task_id 必填")
        uid = int(user_id or 0)
        if uid <= 0:
            # 身份由服务端决定：没有可信 user_id 就拒绝写入，不能靠请求体自证。
            raise SessionUnauthorized(
                "未登录或身份缺失，拒绝写入 auth_session"
            )

        payload: Mapping[str, Any] = body or {}
        label = _text(payload.get("label"))
        if not label:
            raise SessionInvalid("label 必填")
        role_tag = _text(payload.get("roleTag") or payload.get("role_tag")) or "anonymous"
        cookies = _string_map(payload.get("cookies"))
        headers = _string_map(payload.get("headers"))
        ttl = ttl_seconds(payload.get("ttlSeconds", payload.get("ttl_seconds")))
        source = _text(
            payload.get("sourceEvidenceId") or payload.get("source_evidence_id")
        )
        session_key = _text(payload.get("sessionId") or payload.get("session_id")) or label

        created = self.now()
        expires = created + ttl
        # 先加密再落库：密钥不可用时这里就抛，库里一行都不会多。
        cookies_enc = encrypt_json(cookies, key=self._key)
        headers_enc = encrypt_json(headers, key=self._key)

        existing = self._find_by_label(tid, uid, label)
        replaced = existing is not None
        if existing is not None:
            sid = _text(_row_get(existing, "id"))
            self._update_row(
                sid, tid, role_tag, cookies_enc, headers_enc, expires, source
            )
        else:
            requested = self._requested_id(payload, tid, session_key)
            sid, raced = self._insert_row(
                requested, tid, uid, label, role_tag, cookies_enc, headers_enc,
                created, expires, source,
            )
            if raced:
                # 并发同名插入：退化成覆盖，保证 (task,label) 唯一且调用方拿到可用会话。
                replaced = True
                self._update_row(
                    sid, tid, role_tag, cookies_enc, headers_enc, expires, source
                )

        row = self._find_row_by_id(sid)
        view = self._view(row) if row is not None else {}
        view["replaced"] = replaced
        logger.info(
            "auth_session 写入 task=%s user=%s label=%s role=%s ttl=%ss replaced=%s",
            tid, uid, label, role_tag, ttl, replaced,
        )
        return view

    def revoke(self, task_id: str, user_id: int, session_id: str) -> dict[str, Any]:
        """吊销一条会话（幂等：已吊销的不改 ``revoked_at``，保留第一次时间）。"""
        tid = _text(task_id)
        uid = int(user_id or 0)
        sid = _text(session_id)
        row = self._find_row_by_id(sid)
        if row is None or _text(_row_get(row, "task_id")) != tid or \
                int(_row_get(row, "user_id") or 0) != uid:
            raise SessionNotFound("会话不存在、不属于该任务或该用户")
        if _row_get(row, "revoked_at") is None:
            with transaction(self._conn) as cur:
                cur.execute(
                    f"UPDATE {TABLE} SET revoked_at = ? WHERE id = ? AND task_id = ?",
                    (self.now(), sid, tid),
                )
            row = self._find_row_by_id(sid)
        view = self._view(row) if row is not None else {}
        view["revoked"] = True
        return view

    def revoke_by_label(
        self, task_id: str, user_id: int, label: str
    ) -> list[dict[str, Any]]:
        """按 label 批量吊销（同一 (task,user,label) 理论上只有一行，历史数据可能多行）。"""
        tid = _text(task_id)
        uid = int(user_id or 0)
        target = _text(label)
        if not target:
            raise SessionInvalid("label 必填")
        rows = self._rows(
            f"{_SELECT_SQL} WHERE task_id = ? AND user_id = ? AND label = ?",
            (tid, uid, target),
        )
        now = self.now()
        revoked: list[dict[str, Any]] = []
        with transaction(self._conn) as cur:
            for row in rows:
                if _row_get(row, "revoked_at") is None:
                    cur.execute(
                        f"UPDATE {TABLE} SET revoked_at = ? WHERE id = ?",
                        (now, _text(_row_get(row, "id"))),
                    )
        for row in rows:
            refreshed = self._find_row_by_id(_text(_row_get(row, "id")))
            view = self._view(refreshed) if refreshed is not None else {}
            view["revoked"] = True
            revoked.append(view)
        return revoked

    def purge_expired(self, grace_hours: float = DEFAULT_GRACE_HOURS) -> int:
        """物理删除"过期/吊销时间早于宽限期"的行，返回删除行数。

        过期本身**不依赖**这里（``is_usable`` 当场判）；这个方法只负责别让表
        无限长。宽限期的意义：刚过期的会话还要能在排障时看到原记录。
        """
        grace = float(grace_hours if grace_hours is not None else DEFAULT_GRACE_HOURS)
        cutoff = self.now() - max(grace, 0.0) * 3600.0
        with transaction(self._conn) as cur:
            cur.execute(
                f"DELETE FROM {TABLE} WHERE "
                "(expires_at IS NOT NULL AND expires_at < ?) OR "
                "(revoked_at IS NOT NULL AND revoked_at < ?)",
                (cutoff, cutoff),
            )
            removed = int(cur.rowcount or 0)
        if removed:
            logger.info("auth_session 清理 %s 条（过期/吊销超过 %s 小时）", removed, grace)
        return removed

    # -- 读 -------------------------------------------------------------- #
    def get_decrypted(self, task_id: str, session_id: str) -> dict[str, Any]:
        """取一条可用会话并**解密** cookies/headers。

        不存在 / 属于别的 task / 已吊销 / 已过期 → :class:`SessionNotFound`
        （与 ``app/auth/sessions.py`` 的 ``SessionNotFound`` 同源，router 直接
        映射 404）。四类原因共用一个异常：不把"存在但过期"泄漏给越权调用方。
        """
        tid = _text(task_id)
        sid = _text(session_id)
        row = self._find_row_by_id(sid) if sid else None
        if row is None or _text(_row_get(row, "task_id")) != tid:
            raise SessionNotFound("会话不存在、不属于该任务或已过期")
        if not is_usable(row, self.now()):
            raise SessionNotFound("会话不存在、不属于该任务或已过期")
        view = self._view(row)
        view["cookies"] = self._decrypt_map(_row_get(row, "cookies_enc"))
        view["headers"] = self._decrypt_map(_row_get(row, "headers_enc"))
        return view

    def list(self, task_id: str, user_id: int) -> list[dict[str, Any]]:
        """列本任务本用户的会话**元信息**（无明文）。

        只给 ``cookies_count`` / ``headers_count`` / ``cookie_names``：
        名字够用（模型据此判断"有没有 sid"），值一律不出库外。
        """
        tid = _text(task_id)
        uid = int(user_id or 0)
        rows = self._rows(
            f"{_SELECT_SQL} WHERE task_id = ? AND user_id = ? ORDER BY created_at DESC",
            (tid, uid),
        )
        return [self._view(row) for row in rows]

    def session_id_for(self, task_id: str, label: str) -> str:
        """实例方法版 :func:`session_id_for`（便于调用方只依赖 vault 对象）。"""
        return session_id_for(task_id, label)

    # -- 内部 ------------------------------------------------------------ #
    def _rows(self, sql: str, params: tuple[Any, ...]) -> list[sqlite3.Row]:
        cur = self._conn.execute(sql, params)
        return list(cur.fetchall())

    def _find_row_by_id(self, session_id: str) -> sqlite3.Row | None:
        if not session_id:
            return None
        rows = self._rows(f"{_SELECT_SQL} WHERE id = ?", (session_id,))
        return rows[0] if rows else None

    def _find_by_label(self, task_id: str, user_id: int, label: str) -> sqlite3.Row | None:
        rows = self._rows(
            f"{_SELECT_SQL} WHERE task_id = ? AND user_id = ? AND label = ? LIMIT 1",
            (task_id, user_id, label),
        )
        return rows[0] if rows else None

    @staticmethod
    def _requested_id(payload: Mapping[str, Any], task_id: str, session_key: str) -> str:
        """主键：调用方给了合法 UUID 就用它，否则按 executor 规则派生（幂等）。"""
        requested = _text(payload.get("id")).lower()
        if _UUID_RE.match(requested):
            return requested
        return session_id_for(task_id, session_key)

    def _insert_row(
        self, sid: str, task_id: str, user_id: int, label: str, role_tag: str,
        cookies_enc: str, headers_enc: str, created_at: float, expires_at: float,
        source: str,
    ) -> tuple[str, bool]:
        """插一行，返回 ``(实际使用的 id, 是否撞上了同名行)``。

        撞 ``uk_auth_session_task_label`` 时**不报错**：返回已存在那行的 id 并
        置 ``True``，让调用方退化成覆盖（Java 侧 ``DuplicateKeyException`` 的
        同款处理）。撞的是主键（id 被另一 label 占用）则无解，抛
        :class:`SessionConflict`。
        """
        params = (
            sid, task_id, user_id, label, role_tag, cookies_enc, headers_enc,
            created_at, expires_at, None, source,
        )
        try:
            with transaction(self._conn) as cur:
                cur.execute(_INSERT_SQL, params)
        except sqlite3.IntegrityError as exc:
            raced = self._find_by_label(task_id, user_id, label)
            if raced is None:
                raise SessionConflict(
                    f"会话写入冲突（id={sid} 已被占用），请用新的 sessionId 重试"
                ) from exc
            return _text(_row_get(raced, "id")), True
        return sid, False

    def _update_row(
        self, sid: str, task_id: str, role_tag: str, cookies_enc: str,
        headers_enc: str, expires_at: float, source: str,
    ) -> None:
        with transaction(self._conn) as cur:
            cur.execute(
                f"UPDATE {TABLE} SET role_tag = ?, cookies_enc = ?, headers_enc = ?, "
                "expires_at = ?, revoked_at = NULL, source_evidence_id = ? "
                "WHERE id = ? AND task_id = ?",
                (role_tag, cookies_enc, headers_enc, expires_at, source, sid, task_id),
            )

    def _decrypt_map(self, cipher: str | None) -> dict[str, str]:
        if not cipher:
            return {}
        value = decrypt_json(str(cipher), key=self._key)
        return _string_map(value)

    def _view(self, row: Any) -> dict[str, Any]:
        """元信息视图（与 backend ``AuthSessionService.view(..., false)`` 同形）。"""
        view: dict[str, Any] = {
            "id": _text(_row_get(row, "id")),
            "task_id": _text(_row_get(row, "task_id")),
            "user_id": int(_row_get(row, "user_id") or 0),
            "label": _text(_row_get(row, "label")),
            "role_tag": _text(_row_get(row, "role_tag")),
            "created_at": _epoch(_row_get(row, "created_at")),
            "expires_at": _epoch(_row_get(row, "expires_at")),
            "revoked_at": _epoch(_row_get(row, "revoked_at")),
            "source_evidence_id": _text(_row_get(row, "source_evidence_id")),
        }
        active = is_usable(row, self.now())
        view["active"] = active
        view["usable"] = active
        try:
            cookies = self._decrypt_map(_row_get(row, "cookies_enc"))
            headers = self._decrypt_map(_row_get(row, "headers_enc"))
        except SessionCipherError:
            # 列表是"元信息视图"：一行坏密文不该让整个列表 500（排障时正需要
            # 看到别的会话）。坏得连计数都给不出，就用 -1 + 明确标记。
            view["cookies_count"] = -1
            view["headers_count"] = -1
            view["cookie_names"] = []
            view["cipher_error"] = True
            return view
        view["cookies_count"] = len(cookies)
        view["headers_count"] = len(headers)
        view["cookie_names"] = list(cookies.keys())
        return view
