"""Memcached 未授权探测（CP-3.4，纯 socket）。

判定：连上后发 `stats`，若返回 `STAT version ...` 且无需认证 → 未授权访问。
不做任何写操作（不 set/delete/flush_all）。
"""
from __future__ import annotations

import asyncio

from .base import ProbeResult, make_result


async def _read_until(reader: asyncio.StreamReader, marker: bytes, limit: int = 65536) -> bytes:
    buf = b""
    while marker not in buf and len(buf) < limit:
        chunk = await reader.read(4096)
        if not chunk:
            break
        buf += chunk
    return buf


async def probe(host: str, port: int = 11211, timeout: float = 3.0) -> ProbeResult:
    res = make_result("memcached", host, port)
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port), timeout=timeout
        )
    except Exception as e:  # noqa: BLE001
        res.error = f"connect: {type(e).__name__}: {e}"
        return res

    res.reachable = True
    try:
        writer.write(b"stats\r\n")
        await writer.drain()
        data = await asyncio.wait_for(_read_until(reader, b"END\r\n"), timeout=timeout)
        text = data.decode("utf-8", errors="replace")
        stats = {}
        for line in text.splitlines():
            if line.startswith("STAT "):
                parts = line.split(" ", 2)
                if len(parts) == 3:
                    stats[parts[1]] = parts[2]
        if stats.get("version") or "STAT version" in text:
            res.vulnerable = True
            res.capability = "detect"
            res.evidence = {
                "request": "stats",
                "version": stats.get("version"),
                "uptime": stats.get("uptime"),
                "curr_connections": stats.get("curr_connections"),
                "sample": text[:300],
            }
        else:
            res.evidence = {"request": "stats", "sample": text[:200]}
    except Exception as e:  # noqa: BLE001
        res.error = f"probe: {type(e).__name__}: {e}"
    finally:
        try:
            writer.close()
        except Exception:  # noqa: BLE001
            pass
    return res
