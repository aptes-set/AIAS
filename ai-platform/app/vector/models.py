"""业务向量点数据模型（集合无关的通用载荷协议）。"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

# Qdrant 点 ID 必须为 UUID 或无符号整数：业务 ID（如漏洞主键）经固定命名空间派生
BUSINESS_NS = uuid.UUID("7b9d3f60-2a0e-5f4e-9f30-1c6a5d8e2b11")


@dataclass
class VectorPoint:
    """写入/更新向量点的统一载体。

    point_id 为业务幂等键（如 "vuln:123"），同键重复写入即更新。
    """

    collection: str
    point_id: str
    vector: list[float]
    payload: dict[str, Any] = field(default_factory=dict)

    def qdrant_id(self) -> str:
        return str(uuid.uuid5(BUSINESS_NS, f"{self.collection}:{self.point_id}"))


@dataclass
class VectorSearchHit:
    collection: str
    point_id: str
    score: float
    payload: dict[str, Any]

    def as_dict(self) -> dict:
        return {
            "collection": self.collection,
            "point_id": self.point_id,
            "score": round(self.score, 6),
            "payload": self.payload,
        }
