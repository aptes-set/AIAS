"""Rewrite FINAL §六/§七 with the measured state (after L5 14/14 + L6 ⑤⑥⑦⑧)."""
from __future__ import annotations

import pathlib

FINAL = pathlib.Path("docs/REPORT-2026-12-10-FINAL.md")

NEW = """## 六、未做的事与原因

1. **L5：产品阶段 14/14 全部到 L5**（GLOBAL 是闸门，9/9）。不是"没做"，是已经做完；
   每个阶段都有 `docs/evidence/signoff/<STAGE>-l5-*.json`（干净环境 + 两连跑 + 负向 + failed=0）。
2. **L6 ⑨ 跨环境只剩 B2**：B1 已过 GLOBAL 9/9，且有 TRIVY / MCP / PIVOT / PROTO 四个阶段在 B1 上跑绿
   （MCP/PIVOT 的 evidence 里直接带 `ai container=aias-ai-2`；TRIVY 另用"指向不存在容器必须失败"反向验证）。
   B2 = **BLOCKED（环境）**：`docker pull python:3.12-slim` 连不上 registry（`Docker Desktop has no
   HTTPS proxy`），改用本地 `python:3.13-slim` 构建又 25 分钟无新层产出（build 阶段没有容器内那套代理）。
   代码侧已就绪：`ai-platform/Dockerfile` 已是 `ARG PYTHON_VERSION` + `FROM python:${PYTHON_VERSION}-slim`。
3. **Phase 5 三项 24h 观察**（5.2 删旧用户、5.4 http_exchange 双写、5.5 迁移读切）：单会话内不可能完成，
   登记 **BLOCKED-BY-TIME**；判据与回滚写在 `docs/RUNBOOK.md`。
4. **5.2 应用切连接串未做**：切了必须重跑 GLOBAL 才能判定，收口窗口内不冒险（命令与回滚已给）。
5. **N-36 剩余一半**：前端会话列表未做"跨任务枚举上次的 label"（需后端 `GET /login-handoff/screens`）。
6. **DEF-01（BYOK 错 key 仍 `running`）仍是 DEGRADED**：worker 侧兜底 + 12 条单测已在，
   真正的修复点在 provider/runner 边界，本轮没动。

## 七、给用户的下一步建议

1. **B2**：给 Docker daemon 配 HTTPS 代理（或离线 `docker save/load` 一个 `python:3.12-slim`），
   然后 `docker compose -f docker-compose.yml -f docker-compose.env-b2.yml build ai-platform`
   → 跑 GLOBAL + 4 个容器类阶段 → L6 ⑨ 就齐了，L6 阶段数可从 0 变正。
2. **DEF-01**：在 provider/runner 边界加"鉴权失败即交还用户"，把 DEGRADED 消掉。
3. **Phase 5 的 24h 三项**：挂一个定时任务窗口，用 `docs/RUNBOOK.md` 的判据自动验收。
4. **N-36 后半**：后端补 `GET /login-handoff/screens`，前端会话列表就能跨任务枚举。
5. 日常回归只需要 `scripts/acceptance.ps1 -Stage GLOBAL`（9/9）+ 抽查 `l5_gate.py --stages <阶段>`。
"""


def main() -> int:
    text = FINAL.read_text(encoding="utf-8")
    start = text.find("## 六、未做的事与原因")
    if start < 0:
        print("anchor missing")
        return 1
    text = text[:start] + NEW
    FINAL.write_text(text, encoding="utf-8")
    print("final §六/§七 rewritten")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
