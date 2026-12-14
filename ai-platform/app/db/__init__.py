"""B1 持久层：company / auth_session / 扫描结果九张表的唯一 sqlite 入口。

三个子块的 store 都从 ``app.db`` 拿连接与事务，不各自 ``sqlite3.connect``。
DDL 只有一份：``app/db/schema_b1.sql``。
"""

from app.db.conn import (  # noqa: F401
    SCHEMA_VERSION,
    connect,
    ensure_schema,
    open_db,
    schema_of,
    schema_path,
    transaction,
)

__all__ = [
    "SCHEMA_VERSION",
    "connect",
    "ensure_schema",
    "open_db",
    "schema_of",
    "schema_path",
    "transaction",
]
