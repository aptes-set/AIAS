"""P5 Forensics 真实本地文件 lab：实际 zip/pcap/log 文件 + 取证工具。"""
from __future__ import annotations

import os
import struct
import tempfile
import zipfile

from app.bench.runner import BenchmarkCase, run_suite


def _pcap() -> bytes:
    out = struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 1)
    eth = b"\x00" * 12 + b"\x08\x00"
    ip = bytes([0x45, 0]) + struct.pack(">H", 40) + b"\x00" * 4
    ip += bytes([64, 0x06]) + b"\x00" * 2
    ip += b"\x7f\x00\x00\x01" + b"\x7f\x00\x00\x01"
    tcp = struct.pack(">HH", 12345, 80) + b"\x00" * 16
    frame = eth + ip + tcp
    out += struct.pack("<IIII", 1700000000, 0, len(frame), len(frame)) + frame
    return out


async def run_forensics_real_lab():
    from app.agent.forensics_tools import (
        ioc_extract_tool, log_timeline_tool, pcap_summary_tool, zip_list_tool,
    )

    root = tempfile.mkdtemp(prefix="sx-forensics-lab-")
    zp = os.path.join(root, "a.zip")
    pc = os.path.join(root, "a.pcap")
    with zipfile.ZipFile(zp, "w") as zf:
        zf.writestr("readme.txt", "lab")
    with open(pc, "wb") as fh:
        fh.write(_pcap())
    log = "2026-10-31T10:00:00Z login alice\n2026-10-31T10:01:00Z GET /admin\n"

    def case(id_, desc, fn, check):
        async def _run(fn=fn):
            return {"value": await fn()}

        def _score(result, check=check):
            return 1.0 if check(result["value"]) else 0.0

        return BenchmarkCase(id_, desc, _run, _score)

    cases = [
        case("fr-01", "ZIP 列表", lambda: zip_list_tool({"path": zp}),
             lambda v: any("readme.txt" in str(e.get("name", "")) for e in (v.get("entries") or []))),
        case("fr-02", "PCAP 包数", lambda: pcap_summary_tool({"path": pc}),
             lambda v: v.get("packets") == 1),
        case("fr-03", "PCAP HTTP", lambda: pcap_summary_tool({"path": pc}),
             lambda v: v.get("protocols") == {"http": 1}),
        case("fr-04", "日志时间线", lambda: log_timeline_tool({"text": log}),
             lambda v: v.get("lines", 0) >= 2),
        case("fr-05", "IOC", lambda: ioc_extract_tool({"text": "1.2.3.4 https://x.test"}),
             lambda v: "1.2.3.4" in (v.get("ips") or [])),
    ]
    try:
        return await run_suite("P5-Forensics-Real", cases, timeout_s=15)
    finally:
        for path in (zp, pc):
            try:
                os.unlink(path)
            except OSError:
                pass
        try:
            os.rmdir(root)
        except OSError:
            pass
