from core.vuln_engine.unauthorized_engine import UnauthorizedEngine

CHECK = {
    "name": "Mock Redis",
    "payload": "PING",
    "expect": "+PONG",
    "depth_payload": "INFO",
    "depth_expect": "redis_version",
    "verification_type": "tcp_response",
    "confidence": 0.8,
    "level": "高危",
}

def test_unauthorized_tcp_positive():
    r = UnauthorizedEngine()._verify_tcp_response(b"+PONG\r\n", CHECK)
    assert r is not None
    assert r["evidence"]["verification_type"] == "tcp_response"

def test_unauthorized_tcp_negative():
    assert UnauthorizedEngine()._verify_tcp_response(b"-ERR", CHECK) is None

def test_unauthorized_tcp_depth_positive():
    r = UnauthorizedEngine()._verify_tcp_response(b"redis_version:7.0", CHECK, depth=True)
    assert r is not None
    assert r["evidence"]["depth"] == "deep"

def test_unauthorized_banner_positive():
    r = UnauthorizedEngine()._verify_tcp_banner(b"Redis 7.0", {"name": "Redis", "expect": "Redis", "confidence": 0.7})
    assert r is not None

def test_unauthorized_banner_negative():
    assert UnauthorizedEngine()._verify_tcp_banner(b"normal", {"name": "Redis", "expect": "Redis"}) is None
