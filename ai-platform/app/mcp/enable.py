"""MCP 清单/启用 CLI（N-21）：``python -m app.mcp.enable <name>``。

用法：

```
python -m app.mcp.enable --list                # 清单 + 启用状态 + state 路径
python -m app.mcp.enable filesystem            # 启用（写用户级 state）
python -m app.mcp.enable --disable filesystem  # 关掉
python -m app.mcp.enable --status filesystem   # 只看一个
python -m app.mcp.enable --dump-config         # 打印可直接当 MCP_CONFIG 的 JSON
```

只写用户级 state（``~/.aias/mcp_state.json``，``MCP_USER_STATE`` 可改），
**不动仓库文件、不改镜像**：`git status` 永远是干净的。
"""
from __future__ import annotations

import argparse
import json
import sys

from . import catalog as catalog_mod
from . import preflight as preflight_mod
from . import state as state_mod


def _status_rows() -> list[dict]:
    enabled = set(state_mod.enabled_names())
    rows = []
    for row in catalog_mod.entries():
        rows.append({
            "name": row["name"],
            "enabled": row["name"] in enabled,
            "read_only": row["read_only"],
            "target": row["target"],
            "tools": len(row["allow"]),
            "command": " ".join(row["command"]),
        })
    return rows


def _print_rows(rows: list[dict]) -> None:
    if not rows:
        print("（清单为空：config/mcp_builtin.json 不存在或没有有效条目）")
        return
    width = max(len(row["name"]) for row in rows)
    for row in rows:
        flag = "ON " if row["enabled"] else "off"
        ro = "ro " if row["read_only"] else "rw "
        print(f"[{flag}] {row['name']:<{width}}  {ro} target={row['target'] or '-'} "
              f"tools={row['tools']}")
        print(f"         {row['command']}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m app.mcp.enable",
        description="启用/停用内置 MCP server（写用户级 state，不动仓库）")
    ap.add_argument("name", nargs="?", default="", help="清单里的 server 名")
    ap.add_argument("--disable", action="store_true", help="停用而不是启用")
    ap.add_argument("--list", action="store_true", help="列出清单 + 启用状态")
    ap.add_argument("--status", action="store_true", help="只看目标 server 的状态")
    ap.add_argument("--dump-config", action="store_true",
                    help="把清单按 MCP_CONFIG 形状打印出来（含 enabled 标记）")
    args = ap.parse_args(argv)

    if args.list:
        print(f"catalog: {catalog_mod.catalog_path()}")
        print(f"state  : {state_mod.state_path()}")
        _print_rows(_status_rows())
        return 0

    if args.dump_config:
        print(json.dumps({"servers": catalog_mod.as_servers()},
                         ensure_ascii=False, indent=2))
        return 0

    name = str(args.name or "").strip()
    if not name:
        ap.print_help()
        return 2

    row = catalog_mod.entry(name)
    if row is None:
        print(f"拒绝：`{name}` 不在内置清单 {catalog_mod.catalog_path()}", file=sys.stderr)
        print(f"清单里的 server：{catalog_mod.names()}", file=sys.stderr)
        return 1

    if args.status:
        enabled = state_mod.is_enabled(name)
        print(json.dumps({"name": name, "enabled": enabled,
                          "read_only": row["read_only"], "target": row["target"],
                          "allow": row["allow"], "state": str(state_mod.state_path())},
                         ensure_ascii=False, indent=2))
        return 0 if enabled else 1

    if args.disable:
        state_mod.disable(name)
        print(f"已停用 {name}（state: {state_mod.state_path()}）")
        return 0

    checked = preflight_mod.preflight_entry(row)
    if not checked["ok"]:
        print(f"启用失败（preflight）：{checked['error']}: {checked['reason']}", file=sys.stderr)
        return 1
    state_mod.enable(name, note="cli")
    print(f"已启用 {name}（state: {state_mod.state_path()}）")
    if not row["read_only"]:
        print(f"注意：{name} 含写类工具，运行期仍要求绑定 engagement 且目标在 scope 内")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
