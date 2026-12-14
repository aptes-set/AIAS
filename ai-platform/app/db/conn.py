"""B1 三张业务（company / auth_session / 扫描结果）的 sqlite 访问层。

**为什么单开一层**：这九张表的读写分散在四个包（``app.company`` / ``app.findings``
/ ``app.auth`` / ``app.routers``），如果各写各的 ``sqlite3.connect``，会出现三套
PRAGMA、三种事务语义、以及「谁负责建表」没有答案。这里把三件事收口：

1. ``connect()``：一个连接 = 一套 PRAGMA（WAL / 外键 / busy_timeout）；
2. ``transaction()``：``BEGIN IMMEDIATE``——本仓写路径都是「先读后写」，
   DEFERRED 会在两次写之间被别的写者插进来，IMMEDIATE 一开始就拿写锁；
3. ``ensure_schema()``：``schema_b1.sql`` 是唯一 DDL 来源，``IF NOT EXISTS``
   可重放，版本写进 ``schema_meta``。

口径对齐 ``app/archive/archive_store.py``（同样的 ``_tx`` 写法）与
``app/cve/store.py``（同样的 ``:memory:`` 支持），不引入 ORM：全仓没有 ORM，
加一个只会多一层要维护的抽象。
"""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

logger = logging.getLogger(__name__)

__all__ = [
    "SCHEMA_VERSION",
    "connect",
    "ensure_schema",
    "open_db",
    "schema_path",
    "transaction",
]

#: DDL 版本。改 ``schema_b1.sql`` 就把它 +1，``ensure_schema`` 会把新版本写进
#: ``schema_meta``，升级检查靠它判断「这个库是老库」。
#: v2（2026-12-14）：B1 状态机三表（task_state / task_transition / finding_status_history）
#: + 两个 append-only 触发器。全 `IF NOT EXISTS`，老库重放即升到 v2。
SCHEMA_VERSION = 2

#: 默认库路径（相对 ai-platform 根）。测试与单进程用 ``:memory:`` 即可。
DEFAULT_DB_ENV = "AIAS_DB_PATH"
DEFAULT_DB_NAME = "data/aias.db"

_SCHEMA_FILE = Path(__file__).with_name("schema_b1.sql")

#: 每个连接建好就设的 PRAGMA。``foreign_keys=ON`` 必须显式开：
#: sqlite 默认**不**执行外键约束，而 B1 的级联删除全指望它。
_PRAGMAS = (
    "PRAGMA journal_mode=WAL",
    "PRAGMA synchronous=NORMAL",
    "PRAGMA busy_timeout=5000",
    "PRAGMA foreign_keys=ON",
)

#: 进程内一把写锁。sqlite 的多写者靠 OS 锁 + busy_timeout；同进程内用 RLock
#: 更省事，也避免「同一连接被两个线程同时 BEGIN」直接抛 ``cannot start a
#: transaction within a transaction``。
_WRITE_LOCK = threading.RLock()


def schema_path() -> Path:
    """DDL 文件路径（测试要断言它存在/被读到时用）。"""
    return _SCHEMA_FILE


def connect(path: str | os.PathLike[str] | None = None, *,
            timeout: float = 30.0) -> sqlite3.Connection:
    """打开一个 B1 连接（不建表，建表用 ``ensure_schema``）。

    ``path`` 为 ``None``/``":memory:"`` 时给内存库；其余情况自动建父目录。
    """
    target = _resolve_path(path)
    if target != ":memory:":
        parent = os.path.dirname(os.path.abspath(target))
        if parent:
            os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(target, timeout=timeout, check_same_thread=False,
                           isolation_level=None)
    conn.row_factory = sqlite3.Row
    for pragma in _PRAGMAS:
        try:
            conn.execute(pragma)
        except sqlite3.Error:  # pragma: no cover - :memory: 下的 WAL 会退化
            logger.debug("pragma not applied: %s", pragma)
    return conn


def _resolve_path(path: str | os.PathLike[str] | None) -> str:
    if path is None:
        raw = os.environ.get(DEFAULT_DB_ENV, "").strip()
        if not raw:
            return ":memory:"
        path = raw
    text = str(path)
    if text in (":memory:", ""):
        return ":memory:"
    return text


@contextmanager
def transaction(conn: sqlite3.Connection, *,
                immediate: bool = True) -> Iterator[sqlite3.Cursor]:
    """一次事务。``immediate=True``（默认）拿写锁，见模块头注释。"""
    with _WRITE_LOCK:
        cur = conn.cursor()
        try:
            cur.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
            yield cur
            cur.execute("COMMIT")
        except BaseException:
            try:
                cur.execute("ROLLBACK")
            except sqlite3.Error:  # pragma: no cover - 已经回滚
                pass
            raise
        finally:
            cur.close()


def ensure_schema(conn: sqlite3.Connection, *, path: Path | None = None) -> int:
    """``CREATE TABLE IF NOT EXISTS`` 全量重放，返回写入的 schema 版本。"""
    ddl = (path or _SCHEMA_FILE).read_text(encoding="utf-8")
    with _WRITE_LOCK:
        conn.executescript(ddl)
        conn.execute(
            "INSERT INTO schema_meta(key, value) VALUES ('version', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (str(SCHEMA_VERSION),),
        )
    return SCHEMA_VERSION


def schema_of(conn: sqlite3.Connection) -> int:
    """读出库里的 schema 版本；没有记录返回 0。"""
    try:
        row = conn.execute("SELECT value FROM schema_meta WHERE key = 'version'").fetchone()
    except sqlite3.Error:
        return 0
    if row is None:
        return 0
    try:
        return int(row["value"] if isinstance(row, sqlite3.Row) else row[0])
    except (TypeError, ValueError):  # pragma: no cover - 手改坏了
        return 0


def open_db(path: str | os.PathLike[str] | None = None, *,
            timeout: float = 30.0) -> sqlite3.Connection:
    """``connect`` + ``ensure_schema`` 的便捷组合（生产入口用这个）。"""
    conn = connect(path, timeout=timeout)
    ensure_schema(conn)
    return conn
