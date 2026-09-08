"""
Sentinel-X AI Platform V4

Evidence Layer Tests

覆盖:

1. SecurityEvidence模型
2. V3 evidence兼容
3. Engine Adapter
4. 批量转换
5. 异常输入
"""


import pytest


from app.services.evidence_schema import (
    SecurityEvidence,
    normalize_evidence,
)


from app.services.evidence_adapter import (
    evidence_adapter,
)



def test_security_evidence_create():
    """
    测试V4统一证据模型
    """


    evidence = SecurityEvidence(

        source={

            "name":
                "sql_injection",

            "version":
                "4.0"

        },

        evidence_type=
            "payload_response",

        vuln_type=
            "sql_injection",

        confidence=
            0.95

    )


    assert evidence.evidence_type == \
        "payload_response"


    assert evidence.confidence == \
        0.95



def test_v3_dict_compatibility():
    """
    测试V3旧格式兼容
    """


    old_data = {

        "type":
            "js_analysis",

        "data":
            "token leak",

        "confidence":
            0.8

    }


    result = normalize_evidence(
        old_data
    )


    assert isinstance(
        result,
        SecurityEvidence
    )


    assert result.evidence_type == \
        "js_analysis"



def test_engine_adapter_ssrf():

    """
    测试Engine V4 SSRF结果转换
    """


    engine_result = {

        "plugin":
            "ssrf",

        "plugin_version":
            "4.0",

        "host":
            "127.0.0.1",

        "url":
            "/proxy",

        "confidence":
            0.92,

        "response":{

            "status":
                200,

            "body":
                "metadata"

        }

    }


    evidence = evidence_adapter.adapt(
        engine_result
    )


    assert evidence.source.name == \
        "ssrf"


    assert evidence.asset.host == \
        "127.0.0.1"


    assert evidence.response.status_code == \
        200



def test_engine_adapter_batch():

    data = [

        {

            "plugin":
                "sql_injection",

            "confidence":
                0.9

        },

        {

            "plugin":
                "xss",

            "confidence":
                0.8

        }

    ]


    result = evidence_adapter.adapt_batch(
        data
    )


    assert len(result) == 2


    assert result[0].source.name == \
        "sql_injection"



def test_unknown_plugin():

    data = {

        "plugin":
            "unknown_test",

        "confidence":
            0.5

    }


    result = evidence_adapter.adapt(
        data
    )


    assert result.source.name == \
        "unknown_test"



def test_invalid_normalize():

    with pytest.raises(
        TypeError
    ):

        normalize_evidence(
            12345
        )