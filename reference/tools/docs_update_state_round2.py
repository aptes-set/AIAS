"""One-shot: refresh STATE-MASTER Phase 6/7 blocks after round 2 (13 L5 / 6=1/3)."""
from __future__ import annotations

import pathlib

PHASE6 = """## Phase 6（L5）— 达标（13/15）

**13 个阶段到 L5**：AUTHZ / LAB-IDOR / LAB-PH / LAB-RL / PH / EXP / TREE / P3B / MCP / PIVOT / PROTO / BYOK / ROE
（signoff：`docs/evidence/signoff/*-l5-*.json`；clean_env 全部是 `down -v`，四关布尔逐条可复核）。

- 空栈根因 1：新卷管理员 `must_change_password=1` → 所有写接口 403 `40301`。
  修法：`scripts/e2e/_lab_auth.py` 共享 bootstrap（按 `data.mustChangePassword` 判断、密码三候选、
  容器内直连 redis / 宿主走 docker exec）。
- 空栈根因 2（BYOK）：脚本要 `docker` 操作 AI 容器 → 必须在宿主跑，`BACKEND_BASE` 用 `127.0.0.1:18082`。
- 被推翻的修法：把 `PLANNING → WAITING_USER` 加进状态机会让
  `TaskRuntimeP2ContractIntegrationTest` 变红（既有契约）。已回滚，改由 worker 先 `planning→running`。
- 未跑：TRIVY（单轮 ≈ 20 分钟）；其余 17 个历史阶段未逐个 down -v。
"""

PHASE7 = """## Phase 7（L6）— 部分

- ⑤ 盲测 **PASS 3/3**（`docs/evidence/blind/`，含 `/health` 负向对照）。
- ⑥ 破坏性 **1/3**：整栈 `docker restart` 能恢复（steps 1→4、证据 1→4、无重复 fingerprint）；
  `docker kill` 与 `docker network disconnect 30s` 之后 worker 报
  `runtime worker list running failed: All connection attempts failed`（HTTP 客户端/解析没重建），
  且 kill 后容器一度 `Exited (137)` 停留 6 分钟未被自动拉起 —— 两条真缺陷，脚本在
  `scripts/e2e/l6_gate.py --dim destructive`。
- ⑦ 稳定性 / ⑧ 成本：BLOCKED（需真模型预算窗口 3×10 步；本轮实测"6 个 running 任务时新任务 180s 只走 1 步"）。
- ⑨ B1/B2：`docker-compose.env-b1.yml` / `env-b2.yml` 已提交、`config --quiet` exit 0、未起栈。
"""


def main() -> int:
    path = pathlib.Path("docs/STATE-MASTER.md")
    text = path.read_text(encoding="utf-8")
    s6 = text.find("## Phase 6（L5）")
    s7 = text.find("## Phase 7（L6）")
    s8 = text.find("## Phase 8")
    if min(s6, s7, s8) < 0:
        print("anchors not found")
        return 1
    text = text[:s6] + PHASE6 + "\n" + PHASE7 + "\n" + text[s8:]
    path.write_text(text, encoding="utf-8")
    print("state-master phase6/7 refreshed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
