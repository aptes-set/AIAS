"""One-shot: sync FINAL + STATE-MASTER with L6 dims ⑤⑥⑦⑧ done (⑨ pending)."""
from __future__ import annotations

import pathlib

FINAL = pathlib.Path("docs/REPORT-2026-12-10-FINAL.md")
STATE = pathlib.Path("docs/STATE-MASTER.md")

FINAL_REPLACEMENTS = [
    (
        "| 16 | L5/L6 | **PARTIAL**（L5 达标 / L6 未达） | **13 个阶段 L5**（要求 ≥10）；L6 维度 ⑤✅ ⑥✅ ⑦⑧⑨ 未过 | 见 §四 |",
        "| 16 | L5/L6 | **PARTIAL**（L5 达标 / L6 差 ⑨） | **13 个阶段 L5**（要求 ≥10）；L6 维度 ⑤✅⑥✅⑦✅⑧✅，⑨ 未做 | 见 §四 |",
    ),
    (
        "**L5 合计 13/15（≥10 达标）**；L6 五维：⑤盲测 **PASS 3/3**；⑥破坏性 **PASS 3/3**"
        "（kill 后仍能继续 / 断网 30s 后继续 / 整栈 restart 后继续，全程无重复证据）；"
        "⑦稳定性 BLOCKED；⑧成本 BLOCKED；⑨B1/B2 文件就绪未执行。"
        "（L6 阶段数仍是 0：五维必须全过，⑦⑧⑨ 未做。）",
        "**L5 合计 13/15（≥10 达标）**；L6 五维：⑤盲测 **PASS 3/3**；⑥破坏性 **PASS 3/3**"
        "（kill / 断网 30s / 整栈 restart 后都能继续，无重复证据）；"
        "⑦稳定性 **PASS**（3×10 步，有效步占比 0.9667 ≥ 0.90）；"
        "⑧成本 **PASS**（3118.3 tokens/step ≤ 基线 3070×1.2=3684）；"
        "⑨B1/B2 **未执行**（compose 文件已提交、config 通过）。"
        "（L6 阶段数仍是 0：五维必须全过，⑨ 未做。另注：⑦⑧ 六次合起来有效步占比恰好 0.9000，属阈值边缘，见 PHASE-7 §3.3。）",
    ),
    (
        """3. **L6 ⑦⑧⑨**：⑦⑧ 需真模型预算跑 3×10 步；⑨ B1/B2 需重建整栈（B2 还要 3.12 镜像）。文件与命令已就绪。""",
        """3. **L6 ⑨ 跨环境**：B1/B2 compose 已提交、`config --quiet` 通过，但未起第二套栈；
   B2 还要重建 Python 3.12 镜像。这是 L6 最后一个维度。""",
    ),
]

STATE_PHASE7 = """## Phase 7（L6）— 4/5 维度通过

- ⑤ 盲测 **PASS 3/3**（`docs/evidence/blind/`，含 `/health` 负向对照）。
- ⑥ 破坏性 **PASS 3/3**（`l6_gate.py --dim destructive`）：kill 容器 / 断网 30s / 整栈 restart
  之后任务都能继续（steps 不回退、证据不丢、无重复 fingerprint）；另记一条环境事实：
  这台 docker daemon 上 `restart: unless-stopped` 不会把被 kill 的容器自动拉起
  （aias-redis 复测同样），容器由编排层拉起后 30s 内恢复。
- ⑦ 稳定性 **PASS**：3×10 步，有效步占比 1.0 / 0.9 / 1.0，平均 0.9667 ≥ 0.90
  （`l6_dims.py --dim stability`，signoff `L6-stability-20261210_160921.json`）。
- ⑧ 成本 **PASS**：基线 3070 tokens/step（3 次中位数），候选 3118.3 ≤ 3684
  （`L6-cost-20261210_161644.json`）。**口径**：⑦⑧ 六次合起来有效步占比正好 0.9000，属阈值边缘。
- ⑨ 跨环境：**未执行**（B1/B2 compose 已提交、`config --quiet` exit 0）。
- L6 阶段数仍是 **0**：五维必须全过，⑨ 未做。
"""


def main() -> int:
    text = FINAL.read_text(encoding="utf-8")
    applied, missing = 0, []
    for old, new in FINAL_REPLACEMENTS:
        if old in text:
            text = text.replace(old, new, 1)
            applied += 1
        else:
            missing.append(old[:50])
    FINAL.write_text(text, encoding="utf-8")

    state = STATE.read_text(encoding="utf-8")
    s7 = state.find("## Phase 7（L6）")
    s8 = state.find("## Phase 8")
    if s7 > 0 and s8 > s7:
        state = state[:s7] + STATE_PHASE7 + "\n" + state[s8:]
        STATE.write_text(state, encoding="utf-8")
    print(f"final applied={applied} missing={missing}")
    return 0 if not missing else 1


if __name__ == "__main__":
    raise SystemExit(main())
