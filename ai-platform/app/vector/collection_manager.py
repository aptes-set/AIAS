"""业务集合统一管理：创建 / 探测 / 统计（幂等，可重复执行）。"""
from __future__ import annotations

import logging
from dataclasses import dataclass

from app.config import settings
from app.vector.qdrant_client import get_qdrant_client

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CollectionSpec:
    name: str
    description: str


# 四个业务集合（任务指定命名）
SENTINEL_VULNERABILITY = "sentinel_vulnerability"
SENTINEL_CVE = "sentinel_cve"
SENTINEL_SCAN_HISTORY = "sentinel_scan_history"
SENTINEL_CODE_PATTERN = "sentinel_code_pattern"

COLLECTIONS: tuple[CollectionSpec, ...] = (
    CollectionSpec(SENTINEL_VULNERABILITY, "漏洞知识向量：相似漏洞检索与复现建议"),
    CollectionSpec(SENTINEL_CVE, "CVE 情报向量：漏洞描述/CWE 关联检索"),
    CollectionSpec(SENTINEL_SCAN_HISTORY, "扫描历史向量：历史相似任务/结果对比"),
    CollectionSpec(SENTINEL_CODE_PATTERN, "代码模式向量：JS/后端代码片段模式库"),
)


def vector_dim() -> int:
    """向量维度（与 kb 本地 hash embedding 默认 384 对齐，可经 VECTOR_DIM 覆盖）。"""
    return int(getattr(settings, "vector_dim", 384))


class CollectionManager:
    """集合生命周期管理（幂等）。"""

    def __init__(self, client=None):
        self._client = client if client is not None else get_qdrant_client()

    @property
    def available(self) -> bool:
        return self._client is not None

    def ensure_all(self) -> dict[str, str]:
        """确保全部业务集合存在（不存在则创建，Cosine 距离）。

        返回 {collection: created|exists|skipped(no-qdrant)}。
        """
        if self._client is None:
            logger.warning("Qdrant 不可用，跳过业务集合初始化（AI 服务将降级进程内索引）")
            return {spec.name: "skipped(no-qdrant)" for spec in COLLECTIONS}
        from qdrant_client import models

        result: dict[str, str] = {}
        for spec in COLLECTIONS:
            if self._client.collection_exists(spec.name):
                result[spec.name] = "exists"
                continue
            self._client.create_collection(
                collection_name=spec.name,
                vectors_config=models.VectorParams(
                    size=vector_dim(),
                    distance=models.Distance.COSINE,
                ),
            )
            logger.info("业务向量集合已创建: %s (dim=%d)", spec.name, vector_dim())
            result[spec.name] = "created"
        return result

    def stats(self) -> dict[str, int | None]:
        """各集合点数统计（不可用集合为 None）。"""
        stats: dict[str, int | None] = {}
        for spec in COLLECTIONS:
            try:
                info = self._client.get_collection(spec.name)
                stats[spec.name] = int(info.points_count or 0)
            except Exception:
                stats[spec.name] = None
        return stats
