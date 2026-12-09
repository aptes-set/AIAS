#!/usr/bin/env python
"""给 httpx 客户端统一加 trust_env=False（代理劫持修复）。

为什么（2026-12-09 复审实测）：
  宿主 Windows 上配置了系统代理（Clash 127.0.0.1:7897）。`httpx` 默认
  `trust_env=True`，而它在 POSIX 读环境变量、在 **Windows 还会读注册表里的
  WinINET 代理**（urllib.request.getproxies）。于是：

      httpx.post("http://127.0.0.1:<local_server>")  ->  status=502, body=""

  也就是说：**本地靶场、内网目标、AI→backend 内部调用都可能被系统代理接管**。
  - 验收层面：G-04 在宿主跑，13 条依赖本地 lab 的用例集体假失败
    （test_bench_p6 / test_ctf_api / test_authz_tools / test_web3_ics_tools）。
  - 安全层面：工具流量（含证据抓取）会经过代理，等于把可篡改点插在证据链上。

本脚本只做一件事：把 `httpx.Client(...)` / `httpx.AsyncClient(...)` 里缺的
`trust_env=False` 补上（已有则不动）。默认跳过 app/agents（P10 正在删）。

用法：
  python scripts/fix-httpx-trust-env.py --check     # 只报告
  python scripts/fix-httpx-trust-env.py             # 就地修
"""
from __future__ import annotations

import argparse
import pathlib
import re
import sys

CALL = re.compile(r"httpx\.(?:Async)?Client\(")
DEFAULT_SKIP = ("app/agents",)


def iter_files(root: pathlib.Path, skip: tuple[str, ...]):
    for path in root.rglob("*.py"):
        rel = path.relative_to(root).as_posix()
        if any(rel == s or rel.startswith(s + "/") for s in skip):
            continue
        yield path, rel


def find_calls(text: str):
    """返回 [(start, end, call_text)]，end 指向闭合括号之后。"""
    out = []
    for match in CALL.finditer(text):
        depth = 0
        index = match.end() - 1  # 指向 '('
        while index < len(text):
            char = text[index]
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0:
                    out.append((match.start(), index + 1, text[match.start():index + 1]))
                    break
            index += 1
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="ai-platform/app")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--skip", action="append", default=list(DEFAULT_SKIP))
    args = ap.parse_args(argv)

    root = pathlib.Path(args.root)
    if not root.is_dir():
        print(f"[FAIL] root not found: {root}")
        return 1

    patched: list[str] = []
    missing: list[str] = []
    for path, rel in iter_files(root, tuple(args.skip)):
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        calls = find_calls(text)
        if not calls:
            continue
        needs = [c for c in calls if "trust_env" not in c[2]]
        if not needs:
            continue
        missing.append(f"{rel} ({len(needs)}/{len(calls)})")
        if args.check:
            continue
        # 从后往前替换，避免偏移错位
        for start, end, call in sorted(needs, key=lambda x: x[0], reverse=True):
            inner = call[len(call) - len(call.lstrip()):]
            head_end = call.index("(") + 1
            new_call = call[:head_end] + "trust_env=False, " + call[head_end:]
            text = text[:start] + new_call + text[end:]
        path.write_text(text, encoding="utf-8")
        patched.append(rel)

    for name in patched:
        print(f"[ ok ] patched: {name}")
    if args.check:
        for name in missing:
            print(f"[FAIL] httpx client without trust_env: {name}")
    print(f"files_missing={len(missing)} files_patched={len(patched)}")
    if args.check and missing:
        print(f"FAIL={len(missing)}")
        return 1
    print("FAIL=0")
    return 0


if __name__ == "__main__":
    sys.exit(main())
