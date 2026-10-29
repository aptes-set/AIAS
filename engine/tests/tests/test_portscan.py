"""CP-3.1 端口/服务识别（nmap_lite）测试。"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import pytest

from core.protocols import dispatcher, portscan


@pytest.mark.asyncio
async def test_portscan_finds_open_port():
    async def handler(reader, writer):
        writer.write(b"SSH-2.0-OpenSSH_8.9\r\n")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    closed = port + 1 if port < 65000 else port - 1
    try:
        res = await portscan.probe("127.0.0.1", [port, closed], timeout=0.5)
    finally:
        server.close()
    assert res.reachable
    ports = [row["port"] for row in res.evidence["open_ports"]]
    assert port in ports
    assert closed not in ports
    assert res.evidence["count"] == len(res.evidence["open_ports"])


@pytest.mark.asyncio
async def test_portscan_empty_ports():
    res = await portscan.probe("127.0.0.1", [], timeout=0.3)
    assert res.error == "empty port list"


@pytest.mark.asyncio
async def test_dispatcher_routes_portscan_list(monkeypatch):
    async def fake(host, ports=None, timeout=1.5, max_concurrency=100):
        from core.protocols.base import ProbeResult
        return ProbeResult(protocol="portscan", host=host, port=0,
                           reachable=True, evidence={"open_ports": [80]})

    monkeypatch.setitem(dispatcher._PROBES, "portscan", fake)
    out = await dispatcher.probe_all("127.0.0.1", ["portscan"],
                                     port_overrides={"portscan": [80, 443]}, timeout=1)
    assert out[0]["reachable"] is True


def test_parse_nmap_grepable():
    text = (
        "Host: 10.0.0.5 (x)\tStatus: Up\n"
        "Host: 10.0.0.5 (x)\tPorts: 80/open/tcp//http//nginx/, 443/open/tcp//https//nginx/, "
        "22/closed/tcp//ssh///\tIgnored State: closed (997)\n"
    )
    rows = portscan.parse_nmap_grepable(text)
    assert [r["port"] for r in rows] == [80, 443]
    assert rows[0]["service"] == "http"


@pytest.mark.asyncio
async def test_portscan_prefers_nmap(monkeypatch):
    monkeypatch.setattr(portscan.shutil, "which", lambda name: "/usr/bin/nmap")

    async def fake_nmap(host, ports, timeout):
        return [{"port": 8000, "service": "http", "version": None, "banner": ""}]

    monkeypatch.setattr(portscan, "_nmap_scan", fake_nmap)
    res = await portscan.probe("127.0.0.1", [8000])
    assert res.evidence["engine"] == "nmap"
    assert res.evidence["open_ports"][0]["port"] == 8000
