"""
Sentinel-X AI Platform V4

Evidence Schema Layer

作用:
统一 Engine -> AI Platform 的安全证据格式。

设计目标:
1. 兼容 V3 原始 evidence dict
2. 支持 V4 插件化扫描结果
3. 为 Evidence Fusion / Attack Graph 提供基础模型
4. 不绑定具体漏洞类型
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Optional
from uuid import uuid4

from pydantic import BaseModel, Field


class AssetContext(BaseModel):
    """
    资产上下文

    保存目标资产信息。
    """

    host: Optional[str] = None

    port: Optional[int] = None

    protocol: Optional[str] = None

    service: Optional[str] = None

    url: Optional[str] = None

    fingerprint: Optional[Dict[str, Any]] = None

    extra: Dict[str, Any] = Field(
        default_factory=dict
    )


class RequestContext(BaseModel):
    """
    请求证据上下文
    """

    method: Optional[str] = None

    path: Optional[str] = None

    headers: Dict[str, Any] = Field(
        default_factory=dict
    )

    params: Dict[str, Any] = Field(
        default_factory=dict
    )

    payload: Optional[str] = None


class ResponseContext(BaseModel):
    """
    响应证据上下文
    """

    status_code: Optional[int] = None

    headers: Dict[str, Any] = Field(
        default_factory=dict
    )

    body: Optional[str] = None

    body_hash: Optional[str] = None

    response_time_ms: Optional[float] = None


class PluginContext(BaseModel):
    """
    产生证据的插件信息

    对应 V4 Engine:
    plugin name/version/category
    """

    name: str = "unknown"

    version: str = "unknown"

    category: Optional[str] = None


class EvidenceMetadata(BaseModel):
    """
    扩展元数据

    用于未来:
    - Evidence Graph
    - Attack Chain
    - Trace ID
    """

    scan_id: Optional[str] = None

    task_id: Optional[str] = None

    request_id: Optional[str] = None

    extra: Dict[str, Any] = Field(
        default_factory=dict
    )


class SecurityEvidence(BaseModel):
    """
    Sentinel-X V4 统一安全证据模型


    Engine Result

        |

        v

    SecurityEvidence

        |

        v

    AI Reasoning
    """

    evidence_id: str = Field(
        default_factory=lambda:
        f"ev_{uuid4().hex}"
    )


    source: PluginContext


    # 证据类型

    # 示例:
    #
    # sql_injection
    # payload_response
    # fingerprint
    # js_analysis
    # crypto_audit
    # authz_compare

    evidence_type: str


    # 漏洞类型

    vuln_type: Optional[str] = None


    # 风险名称

    title: Optional[str] = None


    # 资产

    asset: Optional[AssetContext] = None


    # 请求

    request: Optional[RequestContext] = None


    # 响应

    response: Optional[ResponseContext] = None


    # 原始插件输出

    raw_data: Dict[str, Any] = Field(
        default_factory=dict
    )


    # 插件自身置信度

    confidence: float = 0.0


    # AI计算后的可信度

    fusion_score: Optional[float] = None


    metadata: EvidenceMetadata = Field(
        default_factory=EvidenceMetadata
    )


    created_at: datetime = Field(
        default_factory=datetime.utcnow
    )



def normalize_legacy_evidence(
        evidence: Dict[str, Any]
) -> SecurityEvidence:
    """
    V3 evidence 兼容转换。


    V3:

    {
        "type": "js_analysis",
        "data": "...",
        "confidence": 0.8
    }


    V4:

    SecurityEvidence
    """

    return SecurityEvidence(

        source=PluginContext(
            name=evidence.get(
                "plugin",
                "legacy"
            ),

            version=evidence.get(
                "plugin_version",
                "v3"
            )
        ),


        evidence_type=evidence.get(
            "type",
            "unknown"
        ),


        vuln_type=evidence.get(
            "vuln_type"
        ),


        title=evidence.get(
            "title"
        ),


        raw_data={
            "legacy_data":
                evidence.get(
                    "data"
                )
        },


        confidence=float(
            evidence.get(
                "confidence",
                0
            )
        )
    )



def normalize_evidence(
        evidence: Any
) -> SecurityEvidence:
    """
    统一入口。

    支持:

    1. SecurityEvidence对象

    2. V3 dict

    3. 普通dict
    """

    if isinstance(
        evidence,
        SecurityEvidence
    ):
        return evidence


    if isinstance(
        evidence,
        dict
    ):
        return normalize_legacy_evidence(
            evidence
        )


    raise TypeError(
        "Unsupported evidence type"
    )