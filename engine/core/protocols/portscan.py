"""端口/服务识别适配层（CP-3.1，nmap 的纯 Python 替代）。

复用现有 PortScanEngine（TCP connect / scapy SYN）+ ServiceIdentifier（banner 指纹），
不依赖 nmap 二进制。输出与其它协议探测一致的结构，`capability=detect`。
"""
from __future__ import annotations

import asyncio
import shutil

from .base import ProbeResult, make_result

# Top-60 常见端口（覆盖 6.0 关注的 Web/协议/数据库/中间件）
TOP_PORTS: tuple[int, ...] = (
    21, 22, 23, 25, 53, 80, 110, 111, 135, 139, 143, 161, 389, 443, 445, 465,
    512, 513, 514, 587, 636, 873, 993, 995, 1080, 1433, 1521, 1723, 2049, 2181,
    2375, 2376, 3000, 3306, 3389, 5432, 5672, 5900, 5984, 5985, 5986, 6379,
    6443, 7001, 8000, 8009, 8080, 8081, 8443, 8888, 9000, 9090, 9200, 9300,
    11211, 15672, 27017, 50000, 50070, 61616,
)


def parse_nmap_grepable(text: str) -> list[dict]:
    """解析 nmap -oG 输出里的 Ports 行。"""
    rows: list[dict] = []
    for line in (text or "").splitlines():
        if "Ports:" not in line:
            continue
        segment = line.split("Ports:", 1)[1].split("\t", 1)[0].strip()
        for item in segment.split(","):
            parts = item.strip().split("/")
            if len(parts) < 3 or parts[1] != "open":
                continue
            try:
                port = int(parts[0])
            except ValueError:
                continue
            rows.append({
                "port": port,
                "service": parts[4] if len(parts) > 4 and parts[4] else "unknown",
                "version": None,
                "banner": "",
            })
    rows.sort(key=lambda r: r["port"])
    return rows


async def _nmap_scan(host: str, ports: list[int], timeout: float) -> list[dict]:
    cmd = ["nmap", "-Pn", "-p", ",".join(str(p) for p in ports), "--open", "-oG", "-", host]
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=max(30.0, timeout * 4))
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise
    return parse_nmap_grepable(out.decode("utf-8", errors="replace"))


async def probe(
    host: str,
    ports: list[int] | tuple[int, ...] | None = None,
    timeout: float = 1.5,
    max_concurrency: int = 100,
) -> ProbeResult:
    res = make_result("portscan", host, 0, capability="detect")
    selected = list(ports) if ports is not None else list(TOP_PORTS)
    if not selected:
        res.error = "empty port list"
        return res

    engine_name = "tcp_connect"
    rows: list[dict] = []
    try:
        if shutil.which("nmap"):
            engine_name = "nmap"
            rows = await _nmap_scan(host, selected, timeout)
        else:
            from core.port_scan_engine import PortScanEngine

            engine = PortScanEngine(
                timeout=max(0.3, float(timeout)),
                max_concurrency=max(1, int(max_concurrency)),
                use_syn=False,
            )
            rows = await engine.scan_ports(host, selected, identify_services=True)
    except Exception as e:  # noqa: BLE001
        res.error = f"{type(e).__name__}: {e}"
        return res

    res.reachable = bool(rows)
    res.evidence = {
        "engine": engine_name,
        "scanned": len(selected),
        "count": len(rows),
        "open_ports": rows,
    }
    return res
