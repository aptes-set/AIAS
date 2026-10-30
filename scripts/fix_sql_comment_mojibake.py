#!/usr/bin/env python3
"""修复 SQL 注释的"双重编码"乱码（A1-7）。

背景：这些 COMMENT 的原始字节是 UTF-8 中文，但曾被当作 Windows-1252 解码后再以 UTF-8 存盘，
于是 `关联` 变成 `å…³è”`。修复是**可逆的**：把乱码文本按 cp1252 编回字节，再按 UTF-8 解码。

只改 `COMMENT '...'` / `COMMENT='...'` 里的字符串；其余字节不动。
用法::

    python scripts/fix_sql_comment_mojibake.py migration/V8__attack_engine.sql --write
    python scripts/fix_sql_comment_mojibake.py migration/*.sql           # dry-run
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

# 只处理这两种写法（列注释 / 表注释）
COMMENT_RE = re.compile(r"(COMMENT\s*(?:=\s*)?)'((?:[^'\\]|\\.)*)'", re.IGNORECASE)
MOJIBAKE_HINT = re.compile(r"[åæçèéîïðñòóôõöøùúûüýþÿ]")


def mojibake_to_utf8(text: str) -> str | None:
    """把 cp1252 乱码还原成 UTF-8 文本；不像乱码/还原失败返回 None。"""
    if not MOJIBAKE_HINT.search(text):
        return None
    raw = bytearray()
    for ch in text:
        try:
            raw.extend(ch.encode("cp1252"))
        except UnicodeEncodeError:
            try:
                raw.extend(ch.encode("latin-1"))
            except UnicodeEncodeError:
                return None
    try:
        restored = bytes(raw).decode("utf-8")
    except UnicodeDecodeError:
        return None
    if restored == text or not any("\u4e00" <= ch <= "\u9fff" for ch in restored):
        return None
    return restored


def fix_text(text: str) -> tuple[str, int]:
    changed = 0

    def repl(match: re.Match) -> str:
        nonlocal changed
        prefix, body = match.group(1), match.group(2)
        restored = mojibake_to_utf8(body)
        if restored is None:
            return match.group(0)
        changed += 1
        return f"{prefix}'{restored}'"

    return COMMENT_RE.sub(repl, text), changed


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("files", nargs="+")
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()

    exit_code = 0
    for raw_path in args.files:
        path = Path(raw_path)
        if not path.is_file():
            print(f"skip (not a file): {path}")
            continue
        try:
            original = path.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            print(f"skip (not utf-8): {path}: {exc}")
            exit_code = 1
            continue
        fixed, count = fix_text(original)
        print(f"{path}: comments_fixed={count}")
        if count and args.write:
            path.write_text(fixed, encoding="utf-8")
            print(f"  written: {path}")
        elif count:
            # dry-run 展示前 3 处
            before = COMMENT_RE.findall(original)[:3]
            after = COMMENT_RE.findall(fixed)[:3]
            for b, a in zip(before, after):
                if b != a:
                    # Windows 控制台是 GBK，乱码字符直接 print 会 UnicodeEncodeError
                    old = b[1][:60].encode("ascii", "backslashreplace").decode()
                    new = a[1][:60].encode("ascii", "backslashreplace").decode()
                    print(f"  - {old}")
                    print(f"  + {new}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
