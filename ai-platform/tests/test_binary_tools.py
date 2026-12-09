"""P5 二进制域包：文件类型/哈希/strings/ELF/PE。"""
from __future__ import annotations

import struct
from pathlib import Path

import pytest

from app.agent.binary_tools import (
    detect_type,
    elf_info,
    hash_file,
    pe_info,
    strings_extract,
    file_type,
)
from app.agent.executor import TOOL_NAMES


def test_detect_type_signatures():
    assert detect_type(b"\x7fELF" + b"\0" * 10) == "elf"
    assert detect_type(b"MZ" + b"\0" * 10) == "pe"
    assert detect_type(b"%PDF-1.7") == "pdf"
    assert detect_type(b"PK\x03\x04") == "zip"
    assert detect_type(b"hello") == "unknown"


def test_elf_and_pe_headers():
    elf = bytearray(64)
    elf[:4] = b"\x7fELF"
    elf[4] = 2
    elf[5] = 1
    struct.pack_into("<HHIQ", elf, 16, 3, 62, 1, 0x401000)
    info = elf_info(bytes(elf))
    assert info["class"] == "64" and info["machine"] == "x86_64"
    assert info["entry"] == "0x401000"

    pe = bytearray(0x80)
    pe[:2] = b"MZ"
    struct.pack_into("<I", pe, 0x3C, 0x40)
    pe[0x40:0x44] = b"PE\0\0"
    struct.pack_into("<HHIIIHH", pe, 0x44, 0x8664, 2, 0, 0, 0, 0xF0, 0x0022)
    peinfo = pe_info(bytes(pe))
    assert peinfo["machine"] == "0x8664"
    assert peinfo["sections"] == 2


@pytest.mark.asyncio
async def test_file_tools_on_tmp(tmp_path):
    sample = tmp_path / "sample.bin"
    sample.write_bytes(b"hello SIG{test} world \x00\x01")
    assert (await file_type({"path": str(sample)}))["type"] == "unknown"
    assert (await hash_file({"path": str(sample)}))["hex"]
    strings = await strings_extract({"path": str(sample), "minLength": 4})
    assert "hello SIG{test} world" in strings["strings"][0]


@pytest.mark.asyncio
async def test_path_outside_roots_is_rejected():
    # 2026-12-10 审计 NEW-06：负样本原来用 /etc/passwd，但 path_roots 的
    # _BASE_ROOTS 有意包含 /etc（容器内读配置文件是产品行为），于是容器里这条
    # 必然失败。这里改用"一定不在白名单里"的仓库源码路径（宿主/容器都成立），
    # 断言本身不放宽：仍然必须被拒。
    outside = Path(__file__).resolve().parents[1] / "app" / "collector" / "spec.py"
    out = await file_type({"path": str(outside)})
    assert "error" in out


def test_path_policy_matrix():
    """1B 后按工具族收窄的白名单（逐路径，不是整目录）。

    改动前：/etc、/root、/home 整目录放行 → 读本地文件的工具能打开
            /etc/shadow、/etc/ssl/private、/root/.ssh、/home/*/.bashrc。
    改动后：只放行工作区 + 四个 LFI 标准文件，其余拒绝（见 docs 报告 §path_roots）。
    """
    from app.agent.path_roots import within_roots

    allowed = ["/app/data/sample.bin", "/tmp/probe.txt", "/var/tmp/probe.txt",
               "/etc/passwd", "/etc/hosts", "/etc/group", "/etc/os-release"]
    denied = ["/etc/shadow", "/etc/gshadow", "/etc/sudoers",
              "/etc/ssl/private/dummy.key", "/root/.ssh/id_rsa",
              "/home/appuser/.bashrc", "/app/app/main.py", "/proc/self/environ"]

    for path in allowed:
        assert within_roots(path), f"{path} 应该放行"
    for path in denied:
        assert not within_roots(path), f"{path} 应该拒绝"


def test_binary_tools_registered():
    assert {"file_type", "hash_file", "strings_extract", "elf_info", "pe_info"} <= TOOL_NAMES
