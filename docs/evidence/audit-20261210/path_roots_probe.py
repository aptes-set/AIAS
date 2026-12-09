"""path_roots 改动前后的实际读取测试（不是只改配置）。

对同一批路径分别跑：
  ① old：改动前的白名单（从 git HEAD 导出的副本，按文件加载）
  ② new：当前白名单
  ③ real：真的调用产品工具 file_type()，看它是否放行 / 读到什么

用法（容器内）：
    docker cp docs/evidence/audit-20261210/path_roots_probe.py aias-ai:/tmp/pr.py
    docker cp /tmp/old_path_roots.py aias-ai:/tmp/old_path_roots.py
    docker exec -w /app -e PYTHONPATH=/app aias-ai python /tmp/pr.py /tmp/old_path_roots.py
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
from pathlib import Path

from app.agent.path_roots import within_roots as new_check
from app.agent.binary_tools import file_type

# 覆盖：工作区 / LFI 标准目标 / 凭据面 / 源码 / 越界
MATRIX = [
    "/app/data/sample.bin",
    "/tmp/probe.txt",
    "/var/tmp/probe.txt",
    "/etc/passwd",
    "/etc/hosts",
    "/etc/os-release",
    "/etc/group",
    "/etc/shadow",
    "/etc/gshadow",
    "/etc/sudoers",
    "/etc/ssl/private/dummy.key",
    "/root/.ssh/id_rsa",
    "/home/appuser/.bashrc",
    "/app/app/main.py",
    "/proc/self/environ",
]


def load_old(path: str):
    spec = importlib.util.spec_from_file_location("old_path_roots", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["old_path_roots"] = module
    spec.loader.exec_module(module)
    return module.within_roots


async def main() -> int:
    old_check = load_old(sys.argv[1]) if len(sys.argv) > 1 else None
    old_real = len(sys.argv) > 2 and sys.argv[2] == "--old-real"
    if old_real:
        # ? binary_tools ???????"???"??????????????????
        import app.agent.binary_tools as bt
        import sys as _sys
        old_module = _sys.modules["old_path_roots"]
        bt._ALLOWED_ROOTS = [Path(p) for p in
                             old_module.allowed_roots(extra=("/app/data/ctf_attachments",))]
        # ?? roots ????? within_roots ????????????????????
        # ?????"???? + ? roots"?????
        bt.within_roots = old_module.within_roots
        print("# mode: old-real?binary_tools ??????????? roots?")
    rows = []
    for raw in MATRIX:
        path = Path(raw)
        try:
            exists = path.exists()
        except OSError:      # /etc/ssl/private 这类目录 appuser 连 stat 都不被允许
            exists = False
        row = {"path": raw, "exists": exists}
        if old_check is not None:
            row["old"] = bool(old_check(raw))
        row["new"] = bool(new_check(raw))
        # 真实工具调用（不存在也照样能验证"被拒/不存在"的差异）
        try:
            out = await file_type({"path": raw})
        except Exception as exc:  # noqa: BLE001
            out = {"error": f"{type(exc).__name__}: {exc}"}
        row["tool_error"] = out.get("error")
        row["tool_ok"] = "type" in out
        row["tool_type"] = out.get("type")
        row["tool_size"] = out.get("size")
        rows.append(row)

    print(json.dumps(rows, ensure_ascii=False, indent=2))
    print("\n== 汇总（old → new，real=tool 是否读到文件）==")
    for row in rows:
        print(f"  {row['path']:32s} old={str(row.get('old')):5s} new={str(row['new']):5s} "
              f"real={row['tool_type'] or row['tool_error']}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
