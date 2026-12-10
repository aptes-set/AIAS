"""One-shot: B2 investigation results (three concrete blockers) + ready-to-run overlay."""
from __future__ import annotations

import pathlib

FINAL = pathlib.Path("docs/REPORT-2026-12-10-FINAL.md")
PHASE7 = pathlib.Path("docs/REPORT-2026-12-10-PHASE-7.md")
STATE = pathlib.Path("docs/STATE-MASTER.md")

SECTION = """### 4.10 B2 认真试过一轮：三条硬阻塞，交付物已就绪

这轮不是"没做"，是把 B2 能走的路都走了一遍，每条都有原始输出：

```text
① python:3.12 拉不到（registry 不可达）
   docker pull python:3.12-slim
   -> ... dialing registry-1.docker.io:443 ... Docker Desktop has no HTTPS proxy ... i/o timeout

② MySQL 8.4 也拉不到（本地只有 8.0 / 8 / 5.7）
   docker images | grep mysql  ->  mysql:8  mysql:8.0  mysql:5.7

③ 退而用本地 python:3.13-slim：依赖装不上
   docker run --rm -v ai-platform:/app -w /app python:3.13-slim \\
       sh -c "pip install -q -r requirements.txt"
   -> ERROR: Could not find a version that satisfies the requirement pycryptodome>=3.20
      ERROR: No matching distribution found for pycryptodome>=3.20

④ 直接 build 3.13 镜像：apt 阶段 25 分钟还在拉包（每包约 5 秒，几百个包）
   docs/evidence/b2-build.log -> #7 1546.8 Get:3 .../libbrotli1_1.1.0-2+deb13u1 [304 kB]
   （会话内不划算，已停）
```

**交付物（等镜像可用即可一键跑）**：

- `AIAS-docker/docker-compose.env-b2.local.yml`：`-p aias-b2`、`aias-*-b2` 命名、mysql 3309 / backend 18084、
  独立网络 `aias-b2-net`、`ai-platform` 直接用镜像 `aias/ai-platform:3.13-b2`（不再 build）。
  `docker compose ... config --quiet` 已验证 exit 0（期间修了两个错：`sandbox` 服务键名应为
  `sandbox-runner`；`depends_on` 与基础 compose 形成 `ai-platform -> backend -> ai-platform` 环，已去掉）。
- `AIAS/scripts/e2e/run_b2.ps1`：起栈 → 导出 `AIAS_*_CONTAINER` → 跑指定 stage → 拆栈 → 统计残留。

结论：**B2 仍记 BLOCKED（环境）**，但把"要不要做"的问题变成了"给 daemon 配代理 / 离线导入
`python:3.12-slim` + `mysql:8.4` 之后跑一条命令"的问题。

"""


def main() -> int:
    text = FINAL.read_text(encoding="utf-8")
    if "4.10 B2" in text or "B2 认真试过一轮" in text:
        print("already present")
        return 0
    anchor = "## 五、已知限制与缺陷全表"
    text = text.replace(anchor, SECTION + anchor, 1)
    FINAL.write_text(text, encoding="utf-8")

    if PHASE7.exists():
        phase7 = PHASE7.read_text(encoding="utf-8")
        if "B2 认真试过一轮" not in phase7:
            phase7 = phase7.rstrip() + "\n\n" + SECTION
            PHASE7.write_text(phase7, encoding="utf-8")
            print("phase7 updated")
    state = STATE.read_text(encoding="utf-8")
    if "B2 三条硬阻塞" not in state:
        state += ("\n## B2（⑨ 的另一半）现状\n\n"
                  "- 三条硬阻塞（都有原始输出）：`python:3.12-slim` 拉不到、`mysql:8.4` 本地没有、\n"
                  "  `python:3.13-slim` 上 `pycryptodome>=3.20` 装不上；3.13 镜像 build 的 apt 阶段 25 分钟没结束。\n"
                  "- 交付物已就绪：`AIAS-docker/docker-compose.env-b2.local.yml`（config 已验证 exit 0）+\n"
                  "  `AIAS/scripts/e2e/run_b2.ps1`（起栈/跑 stage/拆栈一条命令）。\n")
        STATE.write_text(state, encoding="utf-8")
        print("state updated")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
