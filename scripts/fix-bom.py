#!/usr/bin/env python
"""确保仓库里“含中文的 .ps1”是 UTF-8 with BOM（Windows PowerShell 5.1 的硬要求）。

背景：PS 5.1 读无 BOM 的 .ps1 时按 ANSI/GBK 解码，含中文的脚本会变成一堆乱码，
表现为 `Unexpected token '鏈...'` 之类的语法错误——2026-12-09 两次踩到
（acceptance.ps1 / preflight.ps1 被没有 BOM 的编辑器改写后立刻炸）。

用法：
  python scripts/fix-bom.py            # 检查并修复
  python scripts/fix-bom.py --check    # 只检查，不写盘（z 用于门禁）

退出码：0 = 全部合规（或已修复）；1 = --check 模式下发现缺 BOM。
"""
from __future__ import annotations

import argparse
import pathlib
import sys

BOM = b"\xef\xbb\xbf"
SKIP_DIRS = {"node_modules", ".git", "target", "__pycache__", "dist"}


def iter_ps1(root: pathlib.Path):
    for path in root.rglob("*.ps1"):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        yield path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".")
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args(argv)

    root = pathlib.Path(args.root)
    missing: list[str] = []
    fixed: list[str] = []
    ascii_ok = 0
    for path in iter_ps1(root):
        raw = path.read_bytes()
        has_bom = raw.startswith(BOM)
        body = raw[len(BOM):] if has_bom else raw
        try:
            body.decode("ascii")
            is_ascii = True
        except UnicodeDecodeError:
            is_ascii = False
        if is_ascii:
            ascii_ok += 1
            continue
        if has_bom:
            continue
        missing.append(str(path))
        if not args.check:
            path.write_bytes(BOM + body)
            fixed.append(str(path))

    for name in fixed:
        print(f"[ ok ] added BOM: {name}")
    if args.check:
        for name in missing:
            print(f"[FAIL] missing BOM (non-ASCII .ps1): {name}")
    if args.check and missing:
        print(f"FAIL={len(missing)} ascii_only={ascii_ok} fixed={len(fixed)}")
        return 1
    print(f"[ ok ] non-ASCII .ps1 with BOM = all; ascii_only={ascii_ok} fixed={len(fixed)}")
    print("FAIL=0")
    return 0


if __name__ == "__main__":
    sys.exit(main())
