"""S5.5-02 · 资产自动补全（enrich）包 —— ARTEX ``enrich/``（292 行 Go）的 Python 落点。

资产图是燃料，补全是加油：一个新域名单靠"存在"没有攻击价值，配上"解析到哪个 IP、
开了什么端口、打出来什么标题、跑什么框架、favicon 指纹是什么"，才变成能排队打的资产。

四个子模块各管一段，``enrich_asset()`` 负责编排：

* :mod:`app.enrich.enrich_mmh3`  —— 纯 Python MMH3 x86_32（seed=0）+ favicon 指纹，零依赖
* :mod:`app.enrich.enrich_dns`   —— dnspython 解析 A/AAAA/CNAME/TXT/MX；C 段样本（默认关）
* :mod:`app.enrich.enrich_probe` —— httpx 探测状态码/标题/Content-Length/Server/TLS CN
  + ≥25 条技术栈指纹（header / cookie 名 / body，命中带证据）
* :mod:`app.enrich.enrich_asset` —— 编排与回写 ``record_value`` / ``last_seen`` /
  ``technologies`` / ``favicon_mmh3``；失败保原值并记 ``enrich_error``

零外网硬约束：``resolver`` 与 httpx ``client`` 全部可注入，测试走假 resolver +
127.0.0.1 临时端口 / ``httpx.MockTransport``。
"""
from __future__ import annotations

from app.enrich import enrich_dns, enrich_mmh3, enrich_probe
from app.enrich.enrich_asset import (
    ENRICHED_FIELDS,
    OUTCOME_FAILED,
    OUTCOME_OK,
    OUTCOME_PARTIAL,
    OUTCOME_SKIPPED,
    EnrichOutcome,
    enrich_asset,
    enrich_assets,
    enrich_graph,
)
from app.enrich.enrich_mmh3 import favicon_b64, favicon_mmh3, mmh3_hash

__all__ = [
    "enrich_dns", "enrich_mmh3", "enrich_probe",
    "EnrichOutcome", "enrich_asset", "enrich_assets", "enrich_graph",
    "ENRICHED_FIELDS", "OUTCOME_OK", "OUTCOME_PARTIAL", "OUTCOME_FAILED", "OUTCOME_SKIPPED",
    "favicon_mmh3", "favicon_b64", "mmh3_hash",
]
