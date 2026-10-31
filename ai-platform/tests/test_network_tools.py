"""P5 网络域：DNS/TLS 证书/端口探测。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.agent.executor import TOOL_NAMES
from app.agent.network_tools import analyze_cert, dns_lookup, port_scan


def test_analyze_cert_expiry_and_sans():
    future = (datetime.now(timezone.utc) + timedelta(days=90)).strftime("%b %d %H:%M:%S %Y GMT")
    out = analyze_cert({"notAfter": future, "subjectAltName": [("DNS", "a.test")]})
    assert out["days_left"] >= 88
    assert out["expired"] is False
    assert out["sans"] == ["a.test"]

    past = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%b %d %H:%M:%S %Y GMT")
    assert analyze_cert({"notAfter": past})["expired"] is True


@pytest.mark.asyncio
async def test_dns_lookup(monkeypatch):
    monkeypatch.setattr("socket.getaddrinfo", lambda host, port: [
        (2, 1, 6, "", ("192.0.2.1", 0)), (10, 1, 6, "", ("2001:db8::1", 0, 0, 0))])
    out = await dns_lookup({"host": "example.test"})
    assert out["ipv4"] == ["192.0.2.1"]
    assert out["ipv6"] == ["2001:db8::1"]


@pytest.mark.asyncio
async def test_port_scan_uses_probe(monkeypatch):
    async def fake_probe(host, port, timeout):
        return port in (80, 443)

    monkeypatch.setattr("app.agent.network_tools._probe_port", fake_probe)
    out = await port_scan({"host": "example.test", "ports": [22, 80, 443]})
    assert out["open"] == [80, 443]
    assert out["checked"] == 3


def test_network_tools_registered():
    assert {"dns_lookup", "tls_cert_info", "port_scan"} <= TOOL_NAMES
