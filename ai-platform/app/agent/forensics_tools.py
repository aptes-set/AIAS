"""P5 取证域包工具：PCAP 摘要、IOC 提取、ZIP 清单、日志时间线。

全部只读、离线、确定性；不解析恶意载荷内容，只做结构化摘要。
"""
from __future__ import annotations

import re
import struct
import zipfile
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

from app.agent.binary_tools import _safe_path

MAX_ENTRIES = 5000
_PCAP_MAGICS = {
    b"\xd4\xc3\xb2\xa1": "<", b"\xa1\xb2\xc3\xd4": ">",
    b"\x4d\x3c\xb2\xa1": "<", b"\xa1\xb2\x3c\x4d": ">",
}
_IPV4 = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")
_DOMAIN = re.compile(r"\b(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,24}\b")
_URL = re.compile(r"https?://[^\s\"'<>]+")
_HASH = re.compile(r"\b(?:[A-Fa-f0-9]{64}|[A-Fa-f0-9]{40}|[A-Fa-f0-9]{32})\b")
_TS = re.compile(r"\b(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?)")


def pcap_summary(data: bytes) -> dict:
    if len(data) < 24:
        return {"error": "pcap too short"}
    magic = data[:4]
    endian = _PCAP_MAGICS.get(magic)
    if endian is None:
        return {"error": "unsupported capture format (pcapng?)"}
    major, minor, _tz, _sig, snaplen, linktype = struct.unpack_from(endian + "HHiIII", data, 4)
    offset = 24
    packets = total_bytes = 0
    first_ts = last_ts = None
    protocols: Counter = Counter()
    while offset + 16 <= len(data):
        ts_sec, ts_usec, incl, _orig = struct.unpack_from(endian + "IIII", data, offset)
        if incl > len(data) - offset - 16:
            break
        frame = data[offset + 16: offset + 16 + incl]
        packets += 1
        total_bytes += incl
        first_ts = ts_sec if first_ts is None else min(first_ts, ts_sec)
        last_ts = ts_sec if last_ts is None else max(last_ts, ts_sec)
        protocols[_proto(frame)] += 1
        offset += 16 + incl
    return {"packets": packets, "captured_bytes": total_bytes,
            "first_ts": first_ts, "last_ts": last_ts,
            "duration_s": (last_ts - first_ts) if first_ts and last_ts else 0,
            "protocols": dict(protocols), "linktype": linktype,
            "pcap_version": f"{major}.{minor}", "snaplen": snaplen}


def _proto(frame: bytes) -> str:
    if len(frame) < 14:
        return "short"
    ethertype = struct.unpack_from(">H", frame, 12)[0]
    if ethertype == 0x0806:
        return "arp"
    if ethertype != 0x0800 or len(frame) < 34:
        return "other"
    proto = frame[23]
    if proto == 6:
        if len(frame) >= 54:
            sport, dport = struct.unpack_from(">HH", frame, 34)
            if 80 in (sport, dport) or 8080 in (sport, dport):
                return "http"
        return "tcp"
    if proto == 17:
        return "udp"
    if proto == 1:
        return "icmp"
    return f"ip-{proto}"


def ioc_extract(text: str) -> dict:
    text = (text or "")[:500_000]
    ips = sorted(set(_IPV4.findall(text)))
    urls = sorted(set(_URL.findall(text)))
    hashes = sorted({h.lower() for h in _HASH.findall(text)})
    domains = sorted({d.lower() for d in _DOMAIN.findall(text)}
                     - {u.split("//")[-1].split("/")[0] for u in urls})
    return {"ips": ips[:500], "domains": domains[:500],
            "urls": urls[:500], "hashes": hashes[:500]}


def zip_list(path: Path) -> dict:
    if not zipfile.is_zipfile(path):
        return {"error": "not a zip file"}
    with zipfile.ZipFile(path) as zf:
        infos = zf.infolist()[:MAX_ENTRIES]
        entries = [{"name": i.filename, "size": i.file_size, "compressed": i.compress_size,
                    "suspicious": bool(i.filename.startswith(("/", ".."))
                                       or ".." in i.filename.split("/"))}
                   for i in infos]
    return {"count": len(entries), "entries": entries,
            "suspicious": [e["name"] for e in entries if e["suspicious"]]}


def log_timeline(text: str, *, max_lines: int = 200_000) -> dict:
    lines = (text or "").splitlines()
    stamps = _TS.findall("\n".join(lines[:max_lines]))
    parsed = []
    for value in stamps:
        try:
            parsed.append(datetime.fromisoformat(value.replace(" ", "T")))
        except ValueError:
            continue
    if not parsed:
        return {"lines": len(lines), "timestamps": 0}
    parsed.sort()
    buckets = Counter(ts.strftime("%Y-%m-%d %H") for ts in parsed)
    return {"lines": len(lines), "timestamps": len(parsed),
            "first": parsed[0].isoformat(sep=" "), "last": parsed[-1].isoformat(sep=" "),
            "span_s": (parsed[-1] - parsed[0]).total_seconds(),
            "per_hour": dict(sorted(buckets.items()))}


async def pcap_summary_tool(args: dict) -> dict:
    try:
        path = _safe_path(args.get("path"))
        data = path.read_bytes()
    except (PermissionError, FileNotFoundError, ValueError) as exc:
        return {"error": str(exc)}
    out = pcap_summary(data)
    out["path"] = str(path)
    return out


async def ioc_extract_tool(args: dict) -> dict:
    return ioc_extract(str(args.get("text") or ""))


async def zip_list_tool(args: dict) -> dict:
    try:
        path = _safe_path(args.get("path"))
    except (PermissionError, FileNotFoundError, ValueError) as exc:
        return {"error": str(exc)}
    out = zip_list(path)
    out["path"] = str(path)
    return out


async def log_timeline_tool(args: dict) -> dict:
    return log_timeline(str(args.get("text") or ""))


FORENSICS_TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "pcap_summary", "description": "Summarize classic PCAP: packets, bytes, duration, protocols.",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}},
                       "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "ioc_extract", "description": "Extract IPs, domains, URLs, MD5/SHA1/SHA256 from text.",
        "parameters": {"type": "object", "properties": {"text": {"type": "string"}},
                       "required": ["text"]}}},
    {"type": "function", "function": {
        "name": "zip_list", "description": "List ZIP entries (size/compressed) and flag path traversal.",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}},
                       "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "log_timeline", "description": "Parse ISO timestamps from logs and bucket by hour.",
        "parameters": {"type": "object", "properties": {"text": {"type": "string"}},
                       "required": ["text"]}}},
]

FORENSICS_HANDLERS = {
    "pcap_summary": pcap_summary_tool,
    "ioc_extract": ioc_extract_tool,
    "zip_list": zip_list_tool,
    "log_timeline": log_timeline_tool,
}
