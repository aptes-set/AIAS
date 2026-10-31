"""P5 取证域：PCAP/IOC/ZIP/日志时间线。"""
from __future__ import annotations

import struct
import zipfile

import pytest

from app.agent.executor import TOOL_NAMES
from app.agent.forensics_tools import ioc_extract, log_timeline, pcap_summary, zip_list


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


def test_pcap_summary_and_protocols():
    out = pcap_summary(_pcap())
    assert out["packets"] == 1
    assert out["protocols"] == {"http": 1}
    assert out["duration_s"] == 0
    assert pcap_summary(b"not a pcap")["error"]


def test_ioc_extract():
    text = ("C2 45.77.1.2 https://evil.test/a?x=1 admin@corp.test "
            "d41d8cd98f00b204e9800998ecf8427e")
    out = ioc_extract(text)
    assert "45.77.1.2" in out["ips"]
    assert "https://evil.test/a?x=1" in out["urls"]
    assert "d41d8cd98f00b204e9800998ecf8427e" in out["hashes"]
    assert "corp.test" in out["domains"]


def test_zip_list_flags_traversal(tmp_path):
    path = tmp_path / "x.zip"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("ok.txt", "a")
        zf.writestr("../evil.sh", "b")
    out = zip_list(path)
    assert out["count"] == 2
    assert out["suspicious"] == ["../evil.sh"]


def test_log_timeline_buckets():
    text = "2026-10-31 10:00:00 a\n2026-10-31 10:30:00 b\n2026-10-31 11:00:00 c\nno ts"
    out = log_timeline(text)
    assert out["timestamps"] == 3
    assert out["per_hour"] == {"2026-10-31 10": 2, "2026-10-31 11": 1}
    assert out["span_s"] == 3600.0


def test_forensics_tools_registered():
    assert {"pcap_summary", "ioc_extract", "zip_list", "log_timeline"} <= TOOL_NAMES
