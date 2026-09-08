"""业务向量库（Qdrant 正式集成的业务侧入口）。

四个业务集合（与 kb/ 知识库集合相互独立）：
- sentinel_vulnerability   漏洞知识向量（名称/描述/证据 → 相似漏洞检索）
- sentinel_cve             CVE 情报向量
- sentinel_scan_history    扫描历史结果向量（历史相似任务对比）
- sentinel_code_pattern    代码模式向量（JS/后端代码片段模式库）

统一能力：保存 / 查询 / 删除 / 更新（upsert 语义），集合由
collection_manager 统一创建，向量维度经 VECTOR_DIM 配置（默认 384，
与 kb 本地 hash embedding 维度一致）。
"""
from app.vector.collection_manager import CollectionManager, COLLECTIONS
from app.vector.models import (
    VectorPoint,
    VectorSearchHit,
)
from app.vector.qdrant_client import get_qdrant_client
from app.vector.vector_store import BusinessVectorStore, get_business_vector_store

__all__ = [
    "COLLECTIONS",
    "BusinessVectorStore",
    "CollectionManager",
    "VectorPoint",
    "VectorSearchHit",
    "get_business_vector_store",
    "get_qdrant_client",
]
