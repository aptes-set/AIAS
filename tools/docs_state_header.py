"""One-shot: 把 STATE-MASTER 顶部"当前"块更新成实测数字（原来还停在 12-10 04:30）。"""
from __future__ import annotations

import pathlib

PATH = pathlib.Path("docs/STATE-MASTER.md")

NEW_HEAD = """# 状态主线 · P 系列收口

> 每个 Phase 结束更新。写**实测数字**，不写"已完成"。
> 压缩后恢复顺序：本文件 → `docs/DECISIONS.md` → `docs/RUNBOOK.md`。

## 当前（2026-12-11 00:39 收口快照）

- Phase：**1–8 全部完成交付**（Phase 5 的三项 24h 观察仍是 BLOCKED-BY-TIME，见下）
- **L5：产品阶段 14/14**（P4.5/P5/P6/P7/P8/P9/P10/P11/P12A/P12B/P12C/P12D/P13/TENANT）
  - 不是"分轮攒的"：2026-12-10 22:52 一次 `down -v` + 一条命令连跑 14 个阶段，
    `multi summary: L5=14/14`（`docs/evidence/l5-all-stages-20261210.log`）
  - 第 15 个 GLOBAL 是闸门本身：9/9
  - 新增能力 stage 同样 14/14（AUTHZ/LAB-*/PH/EXP/TREE/P3B/MCP/PIVOT/PROTO/BYOK/ROE/TRIVY）
- **L6：⑤ PASS / ⑥ PASS / ⑦ FAIL / ⑧ PASS / ⑨ FAIL → 阶段数 0**（五维必须全过）
  - ⑦ 四组对照（同机同晚）：0.6667/0.8333 → **0.80**（回落换真路径，最好）→ 0.5909（temperature=0）
    → 0.6333（anti-repeat）。三个旋钮都不是解法，差距在长程规划（产品级投入）
  - ⑨ B1：GLOBAL 9/9 + TRIVY/MCP/PIVOT/PROTO 四阶段在 B1 上跑绿；B2：BLOCKED（镜像/代理）
- 最近一次 GLOBAL：2026-12-11 00:39 / **9/9 PASS** / `GLOBAL-20261211_003923.json`
- G-04：passed=**1762**、skipped=36、failed=0
- 主库：task=0、scan_task=1（清理走 `db-safe-delete` 三步法）
- matrix：31 个 stage / 171 条 item；红线 5 文件 `git diff` 为空
- 25 项判定：PASS 20 / PARTIAL 3 / BLOCKED-BY-TIME 2 / FAIL 0

## 基线

```text
AIAS          branch v8-clean  4c453cb -> 0337a16（本轮）
AIAS-docker   branch main      c837d1a -> c64bfb4（本轮）
容器           9 个主业容器 healthy/Up（aias-ai / backend / frontend / engine / engine-tools /
              sandbox / redis / rabbitmq / qdrant）+ 4 个靶场容器 + browser-handoff
网络           aias-net（Phase 5.1 改名；sentinel-net 留空网络作兼容别名）
镜像           aias/ai-platform:7.0 已按本轮代码重建
```
"""


def main() -> int:
    text = PATH.read_text(encoding="utf-8")
    marker = "## Phase 1（越权闭环）"
    idx = text.find(marker)
    if idx < 0:
        print("anchor missing")
        return 1
    text = NEW_HEAD + "\n" + text[idx:]
    PATH.write_text(text, encoding="utf-8")
    print("state header rewritten")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
