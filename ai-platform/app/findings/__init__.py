"""B1「扫描结果」子块：findings 持久化 + 复测 + 证据快照绑定 + 资产树 + HTTP 面。

模块分工（一层一件事，import 方向只有一条：``models`` ← 各 store ← ``service``）：

``models``
    dataclass 形状，列名逐字对 ``app/db/schema_b1.sql``。
``store``
    ``findings`` 表读写：分页/过滤/分组/统计/状态白名单/幂等 upsert。
``retest_store``
    ``finding_retests`` 表读写：活跃唯一、状态机闸门（复用
    ``app/retest/retest_service.assert_transition``）、重启恢复。
``evidence``
    ``traffic_evidence_snapshots`` + ``finding_traffic_bindings``：内容去重、
    有序绑定、孤儿快照回收。
``asset_tree``
    从 ``findings.asset_ids`` 反查 ``assets``，组 ``asset -> findings[]`` 两级树。
``service``
    判据复用层：证据 → finding（走 ``finding_rules``）、深化、复测写回
    （走 ``retest_service.write_back``），外加 :class:`FindingsService` 门面。
``app.routers.findings_api``
    ``/api/v1/exploration/findings`` 的 16 条路由。

本包**不**改 ``app/db/*``、``app/main.py``：DDL、连接、事务都从 ``app.db`` 拿，
路由由 ``main.py`` 的持有者统一 include（见交付说明里的「需要接线的地方」）。
"""

from __future__ import annotations

from app.findings.models import (
    ActiveRetest,
    DBFinding,
    FindingAssetNode,
    FindingAssetTree,
    FindingFilter,
    FindingGroup,
    FindingMeta,
    FindingStats,
    Retest,
)
from app.findings.service import FindingsService, open_service

__all__ = [
    "ActiveRetest",
    "DBFinding",
    "FindingAssetNode",
    "FindingAssetTree",
    "FindingFilter",
    "FindingGroup",
    "FindingMeta",
    "FindingStats",
    "FindingsService",
    "Retest",
    "open_service",
]
