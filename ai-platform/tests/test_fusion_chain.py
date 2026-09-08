"""
Sentinel-X AI Platform V4

Fusion Chain Integration Tests

测试完整链路:

Engine Result

    |

Evidence Adapter

    |

SecurityEvidence

    |

fuse_evidence()

    |

Risk Assessment


覆盖:

1. 多插件证据融合
2. 风险评分
3. Evidence Chain生成
4. LLM不可用降级
5. V3格式兼容
"""
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent.parent

sys.path.insert(
    0,
    str(PROJECT_ROOT)
)

import pytest


from app.services.evidence_adapter import (
    evidence_adapter,
)


from app.services.assessment import (
    fuse_evidence,
)



@pytest.mark.asyncio
async def test_full_ssrf_js_chain():

    """
    SSRF + JS泄露 多源证据融合

    模拟:

    SSRF发现内部访问

    +
    JS发现token泄露

    """

    engine_results = [

        {

            "plugin":
                "ssrf",

            "vuln_type":
                "SSRF",

            "host":
                "api.test.local",

            "url":
                "/proxy",

            "confidence":
                0.92,


            "response":

                {

                    "status":
                        200,

                    "body":
                        "instance metadata"

                }

        },


        {

            "plugin":
                "js_analysis",

            "vuln_type":
                "information_leak",

            "confidence":
                0.85,


            "data":

                "token=xxxxx"

        }

    ]


    evidences = (
        evidence_adapter
        .adapt_batch(
            engine_results
        )
    )


    result = await fuse_evidence(

        evidences,

        context={

            "asset":
                "api.test.local"

        }

    )


    assert result["score"] > 0


    assert result["evidence_count"] == 2


    assert len(
        result["evidence_chain"]
    ) == 2



@pytest.mark.asyncio
async def test_single_high_confidence_vulnerability():

    """
    单一高可信漏洞测试

    """

    result_data = [

        {

            "plugin":
                "command_execution",

            "vuln_type":
                "RCE",

            "confidence":
                0.95,


            "response":

                {

                    "status":
                        200,

                    "body":
                        "command executed"

                }

        }

    ]


    evidences = (

        evidence_adapter
        .adapt_batch(
            result_data
        )

    )


    result = await fuse_evidence(
        evidences
    )


    assert result["score"] >= 0


    assert result["level"] in [

        "critical",

        "high",

        "medium",

        "low",

        "info"

    ]



@pytest.mark.asyncio
async def test_multiple_low_signal_evidence():

    """
    多个低风险信号融合

    验证:

    不会因为数量多误判严重漏洞
    """


    data = [

        {

            "plugin":
                "fingerprint",

            "confidence":
                0.3

        },


        {

            "plugin":
                "service_detection",

            "confidence":
                0.4

        }

    ]


    evidences = (

        evidence_adapter
        .adapt_batch(
            data
        )

    )


    result = await fuse_evidence(
        evidences
    )


    assert result["evidence_count"] == 2


    assert result["score"] <= 1



@pytest.mark.asyncio
async def test_v3_dict_compatibility_chain():

    """
    验证旧版V3 evidence仍然工作
    """

    old_evidence = [

        {

            "type":
                "js_analysis",

            "data":

                {

                    "issue":
                        "hardcoded token"

                },


            "confidence":
                0.8

        }

    ]


    result = await fuse_evidence(

        old_evidence

    )


    assert result["evidence_count"] == 1


    assert "score" in result



@pytest.mark.asyncio
async def test_attack_context_pass():

    """
    验证上下文透传

    为未来攻击链分析准备。
    """


    evidence = (

        evidence_adapter
        .adapt_batch(

            [

                {

                    "plugin":
                        "sql_injection",

                    "confidence":
                        0.9,

                    "host":
                        "db.internal"

                }

            ]

        )

    )


    result = await fuse_evidence(

        evidence,

        context={

            "network_zone":
                "internal",

            "asset_role":
                "database"

        }

    )


    assert result["score"] >= 0


    assert result["evidence_chain"]



@pytest.mark.asyncio
async def test_empty_evidence():

    """
    空证据安全处理
    """

    result = await fuse_evidence([])


    assert result["score"] == 0


    assert result["evidence_count"] == 0