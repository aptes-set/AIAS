"""
Sentinel-X AI Platform

Evidence Adapter V4

职责:

Scanner Engine Result
        |
        ↓
EvidenceAdapter
        |
        ↓
SecurityEvidence (evidence_schema 唯一基准)

负责将:
    V3 dict
    V4 plugin result

统一转换为 AI 可理解的证据模型。


V4 新增:

- plugin version
- payload evidence
- request/response trace
- verification result
- attack chain metadata

"""

from __future__ import annotations


import hashlib
import json

from typing import Any


# 统一证据模型：evidence_schema 是唯一基准，本模块 re-export 保持旧 import 路径可用
from app.services.evidence_schema import (  # noqa: F401
    SecurityEvidence,
    PluginContext,
    AssetContext,
    RequestContext,
    ResponseContext,
    EvidenceMetadata,
)



# ============================================================
# Utility
# ============================================================


def _hash_evidence(data: Any) -> str:
    """
    生成稳定证据ID

    避免重复扫描产生大量重复Evidence。
    """

    try:

        raw = json.dumps(
            data,
            sort_keys=True,
            ensure_ascii=False,
            default=str
        )

    except Exception:

        raw = str(data)



    return hashlib.sha256(
        raw.encode(
            "utf-8"
        )
    ).hexdigest()



# adapt() 消耗掉的顶层键；其余进入 raw_data
_CONSUMED_KEYS = frozenset({
    "plugin",
    "source",
    "plugin_version",
    "version",
    "category",
    "evidence_type",
    "type",
    "vuln_type",
    "name",
    "title",
    "description",
    "message",
    "confidence",
    "host",
    "ip",
    "url",
    "port",
    "service",
    "request",
    "response",
})


def _json_safe(value: Any) -> dict:
    """确保 raw_data JSON 可序列化（不可序列化对象降级为 str）。"""

    if not isinstance(value, dict):
        return {}

    try:

        return json.loads(
            json.dumps(
                value,
                ensure_ascii=False,
                default=str
            )
        )

    except Exception:

        return {key: str(item) for key, item in value.items()}


def _request_context(value: Any) -> RequestContext | None:
    """
    引擎请求 trace → RequestContext
    """

    if not isinstance(value, dict):

        return None


    payload = value.get("payload")

    if payload is not None and not isinstance(payload, str):
        payload = json.dumps(
            payload,
            ensure_ascii=False,
            default=str
        )


    try:

        return RequestContext(
            method=value.get("method"),
            path=value.get("path") or value.get("url"),
            headers=value.get("headers") or {},
            params=value.get("params") or {},
            payload=payload,
        )

    except Exception:

        return None



def _response_context(value: Any) -> ResponseContext | None:
    """
    引擎响应 trace → ResponseContext

    兼容 {"status": 200} 与 {"status_code": 200} 两种键名。
    """

    if not isinstance(value, dict):

        return None

    data = dict(value)

    if "status_code" not in data and "status" in data:

        data["status_code"] = data.pop("status")

    try:

        return ResponseContext(**data)

    except Exception:

        return ResponseContext(body=str(value))



def _confidence(value: Any) -> float:
    """
    统一confidence格式
    """

    try:

        value=float(value)

    except Exception:

        return 0.0


    return max(
        min(
            value,
            1.0
        ),
        0.0
    )



# ============================================================
# Adapter
# ============================================================


class EvidenceAdapter:
    """
    Scanner Engine -> AI Evidence Adapter

    支持:

    V3:

    {
        "type":"js_analysis",
        "confidence":0.8
    }


    V4:

    {
        "plugin":"ssrf",
        "version":"4.0",
        "payload":{},
        "response":{}
    }

    """


    def adapt(
        self,
        result: dict[str, Any]
    ) -> SecurityEvidence:


        plugin_name = (

            result.get(
                "plugin"
            )

            or

            result.get(
                "source"
            )

            or

            result.get(
                "type"
            )

            or

            "unknown"

        )



        plugin_version = (

            result.get(
                "plugin_version"
            )

            or

            result.get(
                "version"
            )

            or

            "unknown"

        )



        plugin = PluginContext(

            name=str(
                plugin_name
            ),

            version=str(
                plugin_version
            ),

            category=result.get(
                "category"
            )

        )



        asset = self._build_asset(
            result
        )



        evidence_type = (

            result.get(
                "evidence_type"
            )

            or

            result.get(
                "type"
            )

            or

            plugin_name

            or

            "security_signal"

        )



        vuln_type = (

            result.get(
                "vuln_type"
            )

            or

            result.get(
                "name"
            )

        )



        title = (

            result.get(
                "title"
            )

            or

            result.get(
                "description"
            )

        )



        raw_data = _json_safe(
            {
                key: value
                for key, value in result.items()
                if key not in _CONSUMED_KEYS
            }
        )



        evidence_id = (

            "ev_"

            +

            _hash_evidence(
                result
            )[:32]

        )



        return SecurityEvidence(


            evidence_id=evidence_id,


            source=plugin,


            evidence_type=str(evidence_type),


            vuln_type=vuln_type,


            title=title,


            asset=asset,


            request=_request_context(
                result.get(
                    "request"
                )
            ),


            response=_response_context(
                result.get(
                    "response"
                )
            ),


            raw_data=raw_data,


            confidence=_confidence(
                result.get(
                    "confidence",
                    0
                )
            ),


            metadata=EvidenceMetadata(

                extra={
                    "adapter":
                        "EvidenceAdapter",

                    "engine_version":
                        str(plugin_version),

                    "raw_keys":
                        list(
                            result.keys()
                        )
                }

            )

        )



    # ========================================================
    # Asset
    # ========================================================


    def _build_asset(
        self,
        result: dict
    ) -> AssetContext | None:


        if not any(
            key in result
            for key in
            (
                "host",
                "ip",
                "url",
                "port"
            )
        ):

            return None



        try:

            return AssetContext(

                host=(

                    result.get(
                        "host"
                    )

                    or

                    result.get(
                        "ip"
                    )

                ),


                port=result.get(
                    "port"
                ),


                service=result.get(
                    "service"
                ),


                url=result.get(
                    "url"
                )

            )

        except Exception:

            return None



    # ========================================================
    # Batch
    # ========================================================


    def adapt_batch(
        self,
        results: list[dict]
    ) -> list[SecurityEvidence]:


        evidences=[]


        for item in results:

            try:

                evidences.append(

                    self.adapt(
                        item
                    )

                )

            except Exception:

                continue



        return evidences



# ============================================================
# Global Instance
# ============================================================


evidence_adapter = EvidenceAdapter()

# ============================================================
# Compatibility Layer
# V3 API compatibility
# ============================================================


def adapt_batch(
        results: list[dict]
) -> list[SecurityEvidence]:
    """
    兼容旧版本:

    from app.services.evidence_adapter import adapt_batch

    V4:
        evidence_adapter.adapt_batch()
    """

    return evidence_adapter.adapt_batch(
        results
    )
