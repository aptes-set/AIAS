"""One-shot: PHASE-7 §4.9 — PROTO on B1 (4 stages) + B2 blocked with concrete evidence."""
from __future__ import annotations

import pathlib

PHASE7 = pathlib.Path("docs/REPORT-2026-12-10-PHASE-7.md")
FINAL = pathlib.Path("docs/REPORT-2026-12-10-FINAL.md")
STATE = pathlib.Path("docs/STATE-MASTER.md")

SECTION = """### 4.9 B1 第 4 个阶段（PROTO）+ B2 的环境阻塞（带原始报错）

**PROTO 补上了。** 上一轮它没算，是因为没导出 `AIAS_REDIS_CONTAINER`；这轮补齐后：

```text
AIAS_AI_CONTAINER=aias-ai-2  AIAS_ENGINE_TOOLS_CONTAINER=aias-engine-tools-2
AIAS_REDIS_CONTAINER=aias-redis-2  AIAS_MYSQL_CONTAINER=aias-db-2
powershell -File scripts\\acceptance.ps1 -Stage PROTO
结果: PASS=4 FAIL=0 -> docs/evidence/acceptance/PROTO-20261210_180713.json
[redis] {"started": true, "container": "proto-redis", "port": 18207}   # 自建的一次性 redis，不占 B1 的
```

B1 侧汇总：**TRIVY / MCP / PIVOT / PROTO 四个 L5 阶段真跑过**（MCP、PIVOT 的 evidence 尾部
直接带 `ai container=aias-ai-2`；TRIVY 有反向验证；PROTO 的 inner 阶段靠 env 指到 aias-ai-2）。

**B2 这轮做不了，原因是环境不是代码**（两条原始报错都留档）：

```text
① 拉不到 3.12 基础镜像（registry 不可达）
   docker pull python:3.12-slim
   -> failed to resolve reference "docker.io/library/python:3.12-slim": ... dialing
      registry-1.docker.io:443 ... Docker Desktop has no HTTPS proxy ... i/o timeout

② 改用本地已有的 python:3.13-slim 构建，25 分钟没有任何新层产出
   docker build -t aias/ai-platform:3.13-b2 --build-arg PYTHON_VERSION=3.13 ai-platform
   -> 25 分钟后 docker images 里仍没有 3.13-b2（pip 在 build 里连不上索引；
      注意：**容器内** pip 是通的，`docker run python:3.13-slim pip download fastapi` 成功，
      差别在 build 阶段没有同样的代理）
```

代码侧已经准备好：`ai-platform/Dockerfile` 现在是

```dockerfile
ARG PYTHON_VERSION=3.11
FROM python:${PYTHON_VERSION}-slim
```

即只差"能拉到镜像 / 能给 build 配代理"这一步。判定：**B2 = BLOCKED（环境）**，
⑨ 整体仍记 FAIL（任务书口径要求 B1+B2 两套都过 L5 四关）。

"""


def main() -> int:
    text = PHASE7.read_text(encoding="utf-8")
    if "### 4.9" in text:
        print("already present")
        return 0
    anchor = "## 5. 下一步"
    text = text.replace(anchor, SECTION + anchor, 1)
    PHASE7.write_text(text, encoding="utf-8")

    final = FINAL.read_text(encoding="utf-8")
    old = "**B1 上有 3 个 L5 阶段真跑绿**（TRIVY/MCP/PIVOT；"
    new = "**B1 上有 4 个 L5 阶段真跑绿**（TRIVY/MCP/PIVOT/PROTO；"
    if old in final:
        final = final.replace(old, new, 1)
        final = final.replace(
            "、B2（Dockerfile 无 PYTHON_VERSION ARG 且无 3.12 镜像）→ ⑨ 记 FAIL。",
            "、B2 = BLOCKED（registry 不可达 + build 阶段无代理；Dockerfile 已参数化）→ ⑨ 记 FAIL。",
            1,
        )
        FINAL.write_text(final, encoding="utf-8")

    state = STATE.read_text(encoding="utf-8")
    if "3 个 L5 阶段在 B1 上跑绿" in state:
        state = state.replace(
            "3 个 L5 阶段在 B1 上跑绿（TRIVY/MCP/PIVOT，evidence 带 ai container=aias-ai-2）",
            "4 个 L5 阶段在 B1 上跑绿（TRIVY/MCP/PIVOT/PROTO；evidence 带 ai container=aias-ai-2）",
            1,
        )
        state = state.replace(
            "B2（Dockerfile 无\n  PYTHON_VERSION ARG + 无 3.12 镜像）→ ⑨ 记 FAIL。",
            "B2 = BLOCKED（registry 不可达 +\n  build 阶段无代理；Dockerfile 已参数化）→ ⑨ 记 FAIL。",
            1,
        )
        STATE.write_text(state, encoding="utf-8")
    print("phase7 4.9 added; final+state synced")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
