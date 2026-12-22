"""One-shot: PHASE-7 §4.8 — B1 stage-level evidence for TRIVY/MCP/PIVOT (3 stages), PROTO pending."""
from __future__ import annotations

import pathlib

PHASE7 = pathlib.Path("docs/REPORT-2026-12-10-PHASE-7.md")
FINAL = pathlib.Path("docs/REPORT-2026-12-10-FINAL.md")
STATE = pathlib.Path("docs/STATE-MASTER.md")

SECTION = """### 4.8 B1 上现在有 3 个阶段真跑绿（都带"在 B1 上"的物证）

B1 之前和主栈共用 aias-net，`backend` / `redis` 这些**服务别名会同时解析到两套容器**，
容器内脚本可能随机打到主栈。这轮给 B1 建了独立网络 `aias-b1-net`（overlay 里
`networks.sentinel-net.name: aias-b1-net`），实测：

```text
docker exec aias-ai-2 python -c "socket.gethostbyname_ex('backend')"
-> ['172.26.0.8']    # 只有 B1 自己的 backend
socket.gethostbyname_ex('redis') -> ['172.26.0.2']
```

B1 上重新跑三个已被 env 化的阶段（`AIAS_AI_CONTAINER=aias-ai-2` 等）：

```text
MCP    PASS=5 FAIL=0   evidence MCP-20261210_175701.json    tail: ai container=aias-ai-2 command=python scripts/e2e/verify_mcp.py
PIVOT  PASS=4 FAIL=0   evidence PIVOT-20261210_175723.json  tail: ai container=aias-ai-2 command=python scripts/e2e/verify_pivot.py
TRIVY  PASS=4 FAIL=0   evidence TRIVY-20261210_173808.json（上一轮 + 反向验证 TRIVY-...-173929 = 0/4）
```

MCP/PIVOT 的 evidence 里直接带 `ai container=aias-ai-2`，不是靠推断。

**PROTO 还不能算**：它的 matrix command 是宿主脚本（不是 `in_ai.ps1`），脚本里 redis/engine-tools
的容器名虽然已 env 化，但这次只导出了 AI/ENGINE_TOOLS/MYSQL 三个变量，没有
`AIAS_REDIS_CONTAINER=aias-redis-2` —— 所以那次 PROTO 的 PASS **不能归到 B1**，下一轮补上再跑。

汇总：B1 侧现在有 **3 个 L5 阶段真跑过**（TRIVY/MCP/PIVOT），⑨ 仍记 FAIL（还差 B2 与 PROTO 这类尾巴）。

"""


def main() -> int:
    text = PHASE7.read_text(encoding="utf-8")
    anchor = "## 5. 下一步"
    if anchor not in text:
        print("anchor missing")
        return 1
    if "### 4.8" in text:
        print("already present")
        return 0
    text = text.replace(anchor, SECTION + anchor, 1)
    PHASE7.write_text(text, encoding="utf-8")

    final = FINAL.read_text(encoding="utf-8")
    old = ("⑨ **B1 过 GLOBAL 9/9** + **TRIVY 阶段在 B1 上 4/4**（容器名 codemod 26 文件 79 处，")
    new = ("⑨ **B1 过 GLOBAL 9/9** + **B1 上有 3 个 L5 阶段真跑绿**（TRIVY/MCP/PIVOT；容器名 codemod 26 文件 79 处 + "
           "matrix 48 条改走 in_ai.ps1，")
    if old in final:
        final = final.replace(old, new, 1)
        FINAL.write_text(final, encoding="utf-8")

    state = STATE.read_text(encoding="utf-8")
    if "TRIVY 阶段 4/4" in state:
        state = state.replace(
            "**B1 过 GLOBAL 9/9 + TRIVY 阶段 4/4**",
            "**B1 过 GLOBAL 9/9 + 3 个 L5 阶段在 B1 上跑绿（TRIVY/MCP/PIVOT，evidence 带 ai container=aias-ai-2）**",
            1,
        )
        STATE.write_text(state, encoding="utf-8")
    print("phase7 4.8 added; final+state synced")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
