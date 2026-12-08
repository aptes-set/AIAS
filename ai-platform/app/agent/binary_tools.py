"""P5 二进制/取证域包工具：文件类型、哈希、strings、ELF/PE 头。

只读本地文件；路径限制在允许目录（附件/临时/数据），避免把工具变成任意文件读取。
"""
from __future__ import annotations

import hashlib
import os
import re
import struct
from pathlib import Path

from app.agent.path_roots import allowed_roots, within_roots

MAX_BYTES = 32 * 1024 * 1024
# P1-9：白名单改用跨平台版本（Windows 的 temp / 用户目录也要能读，否则本地靶场全挂）
_ALLOWED_ROOTS = [Path(p) for p in allowed_roots(
    extra=(os.getenv("CTF_ATTACHMENT_DIR", "/app/data/ctf_attachments"),))]
_STRINGS = re.compile(rb"[\x20-\x7e]{4,}")


def _safe_path(raw: str) -> Path:
    path = Path(str(raw or "")).expanduser().resolve()
    if not within_roots(path, tuple(str(root) for root in _ALLOWED_ROOTS)):
        raise PermissionError("path outside allowed roots")
    if not path.is_file():
        raise FileNotFoundError(str(path))
    if path.stat().st_size > MAX_BYTES:
        raise ValueError(f"file too large (>{MAX_BYTES})")
    return path


def detect_type(data: bytes) -> str:
    if data.startswith(b"\x7fELF"):
        return "elf"
    if data.startswith(b"MZ"):
        return "pe"
    if data.startswith(b"%PDF"):
        return "pdf"
    if data.startswith(b"PK\x03\x04"):
        return "zip"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data.startswith(b"\x1f\x8b"):
        return "gzip"
    if data.startswith(b"SQLite format 3"):
        return "sqlite"
    if data[:4] in (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe"):
        return "macho"
    return "unknown"


_ELF_MACHINES = {3: "x86", 62: "x86_64", 40: "arm", 183: "aarch64", 8: "mips"}
_ELF_TYPES = {1: "rel", 2: "exec", 3: "dyn", 4: "core"}


def elf_info(data: bytes) -> dict:
    if len(data) < 52 or not data.startswith(b"\x7fELF"):
        return {"error": "not an ELF file"}
    ei_class = data[4]
    ei_data = data[5]
    endian = "<" if ei_data == 1 else ">"
    if ei_class == 2 and len(data) >= 64:
        e_type, e_machine, _ver, e_entry = struct.unpack_from(endian + "HHIQ", data, 16)
    else:
        e_type, e_machine, _ver, e_entry = struct.unpack_from(endian + "HHII", data, 16)
    return {"class": "64" if ei_class == 2 else "32",
            "endian": "little" if ei_data == 1 else "big",
            "type": _ELF_TYPES.get(e_type, str(e_type)),
            "machine": _ELF_MACHINES.get(e_machine, str(e_machine)),
            "entry": hex(e_entry)}


def pe_info(data: bytes) -> dict:
    if len(data) < 0x40 or not data.startswith(b"MZ"):
        return {"error": "not a PE file"}
    e_lfanew = struct.unpack_from("<I", data, 0x3C)[0]
    if e_lfanew + 24 > len(data) or data[e_lfanew:e_lfanew + 4] != b"PE\0\0":
        return {"error": "PE signature missing"}
    machine, sections, _ts, _sym, _nsym, opt_size, chars = struct.unpack_from(
        "<HHIIIHH", data, e_lfanew + 4)
    return {"machine": hex(machine), "sections": sections,
            "optional_header_size": opt_size, "characteristics": hex(chars),
            "is_dll": bool(chars & 0x2000), "is_exe": bool(chars & 0x0002)}


async def file_type(args: dict) -> dict:
    try:
        path = _safe_path(args.get("path"))
        data = path.read_bytes()[:4096]
    except (PermissionError, FileNotFoundError, ValueError) as exc:
        return {"error": str(exc)}
    out = {"path": str(path), "type": detect_type(data), "size": path.stat().st_size}
    if out["type"] == "elf":
        out.update(elf_info(path.read_bytes()))
    elif out["type"] == "pe":
        out.update(pe_info(path.read_bytes()))
    return out


async def hash_file(args: dict) -> dict:
    algorithm = str(args.get("algorithm") or "sha256").lower()
    if algorithm not in ("md5", "sha1", "sha256", "sha512"):
        return {"error": "unsupported algorithm"}
    try:
        path = _safe_path(args.get("path"))
    except (PermissionError, FileNotFoundError, ValueError) as exc:
        return {"error": str(exc)}
    digest = hashlib.new(algorithm)
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return {"path": str(path), "algorithm": algorithm, "hex": digest.hexdigest()}


async def strings_extract(args: dict) -> dict:
    try:
        path = _safe_path(args.get("path"))
        min_len = max(4, min(int(args.get("minLength") or 4), 64))
        limit = max(1, min(int(args.get("limit") or 200), 2000))
    except (PermissionError, FileNotFoundError, ValueError, TypeError) as exc:
        return {"error": str(exc)}
    out = []
    with open(path, "rb") as fh:
        for match in _STRINGS.finditer(fh.read()):
            text = match.group(0).decode("ascii", "ignore")
            if len(text) >= min_len:
                out.append(text)
                if len(out) >= limit:
                    break
    return {"path": str(path), "strings": out, "count": len(out)}


async def elf_info_tool(args: dict) -> dict:
    try:
        path = _safe_path(args.get("path"))
    except (PermissionError, FileNotFoundError, ValueError) as exc:
        return {"error": str(exc)}
    out = elf_info(path.read_bytes())
    out["path"] = str(path)
    return out


async def pe_info_tool(args: dict) -> dict:
    try:
        path = _safe_path(args.get("path"))
    except (PermissionError, FileNotFoundError, ValueError) as exc:
        return {"error": str(exc)}
    out = pe_info(path.read_bytes())
    out["path"] = str(path)
    return out


BINARY_TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "file_type", "description": "Detect file type and basic ELF/PE header fields.",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}},
                       "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "hash_file", "description": "Hash a local file (md5/sha1/sha256/sha512).",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}, "algorithm": {"type": "string"}},
            "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "strings_extract", "description": "Extract printable ASCII strings from a local file.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}, "minLength": {"type": "integer"},
            "limit": {"type": "integer"}}, "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "elf_info", "description": "Parse ELF header (class/endian/type/machine/entry).",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}},
                       "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "pe_info", "description": "Parse PE header (machine/sections/characteristics).",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}},
                       "required": ["path"]}}},
]

BINARY_HANDLERS = {
    "file_type": file_type,
    "hash_file": hash_file,
    "strings_extract": strings_extract,
    "elf_info": elf_info_tool,
    "pe_info": pe_info_tool,
}
