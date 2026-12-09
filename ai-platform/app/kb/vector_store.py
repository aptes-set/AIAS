"""向量存储抽象：Qdrant 后端 + 进程内降级后端。

QDRANT_URL 配置且服务可用时使用 Qdrant（Cosine 相似度），
否则自动降级为进程内暴力检索（小规模知识库足够，且便于离线测试）。
"""
from __future__ import annotations

import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

from app.config import settings
from app.kb.governance import GOVERNANCE_KEYS, migrate_payload
from app.kb.loader import Chunk

# Qdrant 点 ID 必须是 UUID 或无符号整数，用固定命名空间从 chunk id 派生
_QDRANT_NS = uuid.UUID("39c6bcd2-6f1e-5c1a-9d1e-9a2f0c7b5d01")

# 进程内已解析的向量库实例缓存（get_vector_store）：key 为集合名，主集合与
# dev_mindset/psychology/contributions 等知识子域集合各自独立缓存
_resolved: "dict[str, VectorStore]" = {}


@dataclass
class VectorHit:
    chunk_id: str
    score: float
    payload: dict


class VectorStore(ABC):
    @abstractmethod
    def upsert(self, chunks: list[Chunk], vectors: list[list[float]], signature: str) -> int:
        """写入/更新向量点，返回写入数量。"""

    @abstractmethod
    def search(self, vector: list[float], top_k: int, signature: str) -> list[VectorHit]:
        """按向量相似度检索 top_k 条。"""

    @abstractmethod
    def count(self) -> int:
        ...

    @abstractmethod
    def migrate_payloads(self) -> dict:
        """P8：把治理字段默认值回填到存量点（幂等），返回统计。"""


class QdrantStore(VectorStore):
    """Qdrant 后端：集合不存在时自动创建（Cosine 距离）。

    collection 为空时使用主集合（QDRANT_COLLECTION）；知识子域
    （如 dev_mindset / psychology / contributions）通过独立集合隔离存储。
    """

    def __init__(self, collection: str | None = None) -> None:
        from qdrant_client import QdrantClient

        self._client = QdrantClient(
            url=settings.qdrant_url,
            api_key=settings.qdrant_api_key or None,
            timeout=10,
        )
        self._collection = collection or settings.qdrant_collection

    def _ensure_collection(self, dim: int) -> None:
        from qdrant_client import models

        if not self._client.collection_exists(self._collection):
            self._client.create_collection(
                collection_name=self._collection,
                vectors_config=models.VectorParams(size=dim, distance=models.Distance.COSINE),
            )

    def upsert(self, chunks: list[Chunk], vectors: list[list[float]], signature: str) -> int:
        from qdrant_client import models

        if not chunks:
            return 0
        self._ensure_collection(len(vectors[0]))
        points = [
            models.PointStruct(
                id=str(uuid.uuid5(_QDRANT_NS, chunk.id)),
                vector=vector,
                payload={**chunk.metadata(), "text": chunk.text, "chunk_id": chunk.id, "embedding_sig": signature},
            )
            for chunk, vector in zip(chunks, vectors)
        ]
        self._client.upsert(collection_name=self._collection, points=points, wait=True)
        return len(points)

    def search(self, vector: list[float], top_k: int, signature: str) -> list[VectorHit]:
        hits = self._client.search(
            collection_name=self._collection,
            query_vector=vector,
            limit=top_k,
            with_payload=True,
        )
        results: list[VectorHit] = []
        for hit in hits:
            payload = hit.payload or {}
            # 嵌入签名不一致说明向量空间不可比，丢弃该结果（retriever 会回退 BM25）
            if payload.get("embedding_sig") != signature:
                continue
            results.append(VectorHit(chunk_id=payload.get("chunk_id", ""), score=float(hit.score), payload=payload))
        return results

    def count(self) -> int:
        try:
            info = self._client.get_collection(self._collection)
            return int(info.points_count or 0)
        except Exception:
            return 0

    def raw_payloads(self, limit: int = 4096) -> dict[str, dict]:
        """原始 payload 读取（治理验收要证明"写进去的字段确实在点里"，不能被默认值掩盖）。"""
        out: dict[str, dict] = {}
        points, _ = self._client.scroll(
            collection_name=self._collection, limit=limit, with_payload=True, with_vectors=False
        )
        for point in points:
            out[str(point.id)] = dict(point.payload or {})
        return out

    def scroll_all(self, limit: int = 4096) -> list[tuple[Chunk, str]]:
        """从 Qdrant 拉取全量点（API 进程冷启动重建 BM25 语料用）。"""
        points, _ = self._client.scroll(collection_name=self._collection, limit=limit, with_payload=True)
        chunks: list[tuple[Chunk, str]] = []
        for p in points:
            payload = p.payload or {}
            chunk = Chunk(
                id=payload.get("chunk_id", str(p.id)),
                text=payload.get("text", ""),
                source=payload.get("source", ""),
                title=payload.get("title", ""),
                category=payload.get("category", ""),
                tags=list(payload.get("tags") or []),
                cve_id=payload.get("cve_id", ""),
                chunk_index=int(payload.get("chunk_index") or 0),
                cwe_refs=list(payload.get("cwe_refs") or []),
                severity=payload.get("severity", ""),
            )
            chunks.append((chunk, payload.get("embedding_sig", "")))
        return chunks

    def migrate_payloads(self, page: int = 256) -> dict:
        """P8 迁移：把治理字段默认值 set_payload 回填到存量点（幂等）。

        只写 GOVERNANCE_KEYS，不动正文/embedding 签名，避免把已导入语料改坏。
        """
        stats = {"collection": self._collection, "scanned": 0, "migrated": 0, "unchanged": 0}
        try:
            if not self._client.collection_exists(self._collection):
                return stats
            offset = None
            while True:
                points, offset = self._client.scroll(
                    collection_name=self._collection,
                    limit=page,
                    offset=offset,
                    with_payload=True,
                    with_vectors=False,
                )
                if not points:
                    break
                for point in points:
                    stats["scanned"] += 1
                    patched, changed = migrate_payload(point.payload or {})
                    if not changed:
                        stats["unchanged"] += 1
                        continue
                    self._client.set_payload(
                        collection_name=self._collection,
                        payload={k: v for k, v in patched.items() if k in GOVERNANCE_KEYS},
                        points=[point.id],
                    )
                    stats["migrated"] += 1
                if offset is None:
                    break
        except Exception as exc:  # noqa: BLE001 迁移失败不能把服务打死，调用方看 stats
            stats["error"] = f"{type(exc).__name__}: {exc}"
        return stats


class InMemoryStore(VectorStore):
    """进程内向量存储（降级实现）：暴力余弦检索，重启后需重新导入/加载。"""

    def __init__(self) -> None:
        self._vectors: dict[str, list[float]] = {}
        self._payloads: dict[str, dict] = {}

    def upsert(self, chunks: list[Chunk], vectors: list[list[float]], signature: str) -> int:
        for chunk, vector in zip(chunks, vectors):
            self._vectors[chunk.id] = list(vector)
            self._payloads[chunk.id] = {
                **chunk.metadata(),
                "text": chunk.text,
                "chunk_id": chunk.id,
                "embedding_sig": signature,
            }
        return len(chunks)

    @staticmethod
    def _cosine(a: list[float], b: list[float]) -> float:
        dot = sum(x * y for x, y in zip(a, b))
        na = sum(x * x for x in a) ** 0.5 or 1.0
        nb = sum(y * y for y in b) ** 0.5 or 1.0
        return dot / (na * nb)

    def search(self, vector: list[float], top_k: int, signature: str) -> list[VectorHit]:
        scored = [
            VectorHit(chunk_id=cid, score=self._cosine(vector, vec), payload=payload)
            for cid, vec in self._vectors.items()
            if (payload := self._payloads.get(cid)) and payload.get("embedding_sig") == signature
        ]
        scored.sort(key=lambda h: h.score, reverse=True)
        return scored[:top_k]

    def count(self) -> int:
        return len(self._vectors)

    def raw_payloads(self, limit: int = 4096) -> dict[str, dict]:
        """原始 payload 读取（与 QdrantStore 协议一致）。"""
        return {cid: dict(payload) for cid, payload in list(self._payloads.items())[:limit]}

    def scroll_all(self, limit: int = 4096) -> list[tuple[Chunk, str]]:
        """进程内存储的全量导出（与 QdrantStore 协议一致，统计场景使用）。"""
        out: list[tuple[Chunk, str]] = []
        for cid, payload in self._payloads.items():
            chunk = Chunk(
                id=payload.get("chunk_id", cid),
                text=payload.get("text", ""),
                source=payload.get("source", ""),
                title=payload.get("title", ""),
                category=payload.get("category", ""),
                tags=list(payload.get("tags") or []),
                cve_id=payload.get("cve_id", ""),
                chunk_index=int(payload.get("chunk_index") or 0),
                cwe_refs=list(payload.get("cwe_refs") or []),
                severity=payload.get("severity", ""),
            )
            out.append((chunk, payload.get("embedding_sig", "")))
            if len(out) >= limit:
                break
        return out

    def migrate_payloads(self) -> dict:
        """P8 迁移（进程内版）：回填治理字段默认值，幂等。"""
        stats = {"collection": "memory", "scanned": 0, "migrated": 0, "unchanged": 0}
        for cid, payload in list(self._payloads.items()):
            stats["scanned"] += 1
            patched, changed = migrate_payload(payload)
            if not changed:
                stats["unchanged"] += 1
                continue
            self._payloads[cid] = patched
            stats["migrated"] += 1
        return stats


def get_vector_store(collection: str | None = None) -> VectorStore:
    """工厂：配置了 QDRANT_URL 且连接成功用 Qdrant，否则降级进程内实现。
    结果进程内缓存（_resolved，按集合名区分），避免每次检索重复探活。

    collection 为 None 时使用主集合（QDRANT_COLLECTION）；
    指定子域集合名时返回该集合独立的存储实例。
    """
    global _resolved
    cache_key = collection or settings.qdrant_collection
    cached = _resolved.get(cache_key) if isinstance(_resolved, dict) else None
    if cached is not None:
        return cached
    store: VectorStore
    if settings.qdrant_url:
        try:
            store = QdrantStore(collection=collection)
            # 探活：不可达则立即降级，避免请求期才发现
            store._client.get_collections()
        except Exception:
            store = InMemoryStore()
    else:
        store = InMemoryStore()
    if not isinstance(_resolved, dict):
        _resolved = {}
    _resolved[cache_key] = store
    return store


def reset_vector_store_cache() -> None:
    """测试/重连场景使用：清除已解析的向量库实例缓存。"""
    global _resolved
    _resolved = {}


def ensure_data_dir() -> Path:
    """本地索引/导出目录（相对 ai-platform 根）。"""
    path = Path(__file__).resolve().parents[2] / "data"
    path.mkdir(parents=True, exist_ok=True)
    return path

