"""业务向量读写：保存 / 查询 / 删除 / 更新（upsert 语义，幂等键 point_id）。"""
from __future__ import annotations

import logging

from app.vector.collection_manager import CollectionManager
from app.vector.models import VectorPoint, VectorSearchHit
from app.vector.qdrant_client import get_qdrant_client

logger = logging.getLogger(__name__)


class BusinessVectorStore:
    """四个业务集合的统一读写入口（Qdrant 后端）。"""

    def __init__(self, client=None):
        self._client = client if client is not None else get_qdrant_client()
        self._manager = CollectionManager(self._client)

    @property
    def available(self) -> bool:
        return self._client is not None

    def manager(self) -> CollectionManager:
        return self._manager

    def save(self, point: VectorPoint) -> str:
        """写入/更新向量点（同 point_id 幂等 upsert）。"""
        self._require_available()
        from qdrant_client import models

        self._manager.ensure_all()
        self._client.upsert(
            collection_name=point.collection,
            points=[
                models.PointStruct(
                    id=point.qdrant_id(),
                    vector=point.vector,
                    payload={**point.payload, "point_id": point.point_id},
                )
            ],
            wait=True,
        )
        return point.point_id

    def update_payload(self, collection: str, point_id: str, patch: dict) -> bool:
        """部分更新载荷（setpayload，向量不变）。"""
        self._require_available()
        target = VectorPoint(collection=collection, point_id=point_id, vector=[], payload=patch)
        self._client.set_payload(
            collection_name=collection,
            payload=patch,
            points=[target.qdrant_id()],
        )
        return True

    def query(self, collection: str, vector: list[float], top_k: int = 5,
              filter_payload: dict | None = None) -> list[VectorSearchHit]:
        """按向量相似度检索（可选载荷精确过滤）。"""
        self._require_available()
        query_filter = None
        if filter_payload:
            from qdrant_client import models

            query_filter = models.Filter(must=[
                models.FieldCondition(key=key, match=models.MatchValue(value=value))
                for key, value in filter_payload.items()
            ])
        hits = self._client.search(
            collection_name=collection,
            query_vector=vector,
            limit=top_k,
            with_payload=True,
            query_filter=query_filter,
        )
        return [
            VectorSearchHit(
                collection=collection,
                point_id=(hit.payload or {}).get("point_id", str(hit.id)),
                score=float(hit.score),
                payload=hit.payload or {},
            )
            for hit in hits
        ]

    def delete(self, collection: str, point_id: str) -> bool:
        """按业务幂等键删除。"""
        self._require_available()
        from qdrant_client import models

        target = VectorPoint(collection=collection, point_id=point_id, vector=[])
        self._client.delete(
            collection_name=collection,
            points_selector=models.PointIdsList(points=[target.qdrant_id()]),
        )
        return True

    def _require_available(self) -> None:
        if self._client is None:
            raise RuntimeError("Qdrant 不可用：请检查 QDRANT_URL 配置与 qdrant 服务状态")


def get_business_vector_store() -> BusinessVectorStore:
    """进程内缓存工厂（与 kb 侧 get_vector_store 对齐）。"""
    global _cached
    if "_cached" not in globals() or _cached is None:
        _cached = BusinessVectorStore()
    return _cached


_cached: BusinessVectorStore | None = None
