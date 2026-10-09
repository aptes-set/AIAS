from core.vuln_engine.ssrf_engine import SSRFEngine
from unittest.mock import AsyncMock, patch
import asyncio

def test_ssrf_protocol_file():
    assert SSRFEngine._detect_protocol_from_payload("file:///etc/passwd") == "file"

def test_ssrf_protocol_gopher():
    assert SSRFEngine._detect_protocol_from_payload("gopher://127.0.0.1:6379/_PING") == "gopher"

def test_ssrf_protocol_http_not_special():
    assert SSRFEngine._detect_protocol_from_payload("http://example.com") is None

def test_ssrf_match_any_positive():
    assert SSRFEngine._match_any("Internal Server Error", ["server error", "timeout"]) is True

def test_ssrf_match_any_negative():
    assert SSRFEngine._match_any("normal response", ["metadata", "localhost"]) is False

def test_ssrf_metadata_fields():
    e = SSRFEngine()
    result = e._extract_metadata_fields(
        "instance-id: i-123 ami-id: ami-456 accessKeyId: AKIA token: abc privateIpAddress: 10.0.0.1",
        "aws",
    )
    assert result["instance-id"] == "i-123"
    assert result["ami-id"] == "ami-456"
    assert result["access-key-id"] == "AKIA"
