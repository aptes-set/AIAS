"""Qdrant 客户端工厂（业务向量库专用）。

与 kb/vector_store.py 的探活降级策略一致：QDRANT_URL 未配置或服务不可达时
get_qdrant_client 返回 None（调用方决定降级行为），避免请求期才失败。
"""
from __future__ import annotations

from functools import lru_cache

from app.config import settings


@lru_cache(maxsize=1)
def get_qdrant_client():
    """返回共享 QdrantClient 实例；Qdrant 不可用返回 None。"""
    if not settings.qdrant_url:
        return None
    try:
        from qdrant_client import QdrantClient

        from app.vector.qdrant_compat import check_compatible

        check_compatible()
        client = QdrantClient(
            url=settings.qdrant_url,
            api_key=settings.qdrant_api_key or None,
            timeout=10,
        )
        client.get_collections()  # 探活
        return client
    except Exception:
        return None
