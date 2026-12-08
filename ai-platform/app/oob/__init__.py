"""P6 OOB（out-of-band）回连服务。

模块划分：
- ``store``     ：token / callback 存储（Redis 优先，进程内降级）
- ``dns_server``：最小 DNS 监听（UDP，默认 5353）
- ``routers``   ：公开 HTTP 回调入口 + 内部查询/分配 API
- ``templates`` ：payload 模板（http/dns/log4j/…）
"""
from __future__ import annotations

from app.oob.store import OobStore, get_store, set_store  # noqa: F401
from app.oob.templates import templates  # noqa: F401

__all__ = ["OobStore", "get_store", "set_store", "templates"]
