"""One-shot: sync docs/REPORT-*-FINAL.md with the round-2 results (13 L5 / 6=1/3)."""
from __future__ import annotations

import pathlib

PATH = pathlib.Path("docs/REPORT-2026-12-10-FINAL.md")

REPLACEMENTS = [
    (
        "| 16 | L5/L6 | **PARTIAL**（L5 达标 / L6 未达） | **11 个阶段 L5**（要求 ≥10）；L6 0/5 | 见 §四 |",
        "| 16 | L5/L6 | **PARTIAL**（L5 达标 / L6 未达） | **13 个阶段 L5**（要求 ≥10）；L6 0/5（⑥ 1/3） | 见 §四 |",
    ),
    (
        "| BYOK | ❌ | ❌ | 干净环境后 BYOK-01 红：planning 阶段无 key 不转 waiting_user（与 DEF-01 同源） |",
        "| BYOK | ✅ | — | 本轮升级：空栈 2 轮各 1 passed（3 cases）+ 负向 PASS（BYOK-04 仍 DEGRADED，见 DEF-01） |",
    ),
    (
        "| ROE | ❌ | ❌ | 干净环境后 ROE-03 红：超范围用例依赖已存在的 engagement，需用例自建 |",
        "| ROE | ✅ | — | 本轮升级：空栈 2 轮各 4 passed + 负向 PASS |",
    ),
    (
        "**L5 合计 11/15（≥10 达标）**；L6 五维：⑤盲测 **PASS 3/3**；⑥破坏性未做；⑦稳定性 BLOCKED；⑧成本 BLOCKED；⑨B1/B2 文件就绪未执行。",
        "**L5 合计 13/15（≥10 达标）**；L6 五维：⑤盲测 **PASS 3/3**；⑥破坏性 **1/3**（整栈 restart 过，kill/断网不过，根因见 PHASE-7）；⑦稳定性 BLOCKED；⑧成本 BLOCKED；⑨B1/B2 文件就绪未执行。",
    ),
    (
        """1. **L5：11/15 达标，剩 4 个未跑或未达**：BYOK（clean 后 BYOK-01 红 —— planning 阶段无 key 不转
   waiting_user，与 DEF-01 同源）、ROE（clean 后 ROE-03 红 —— 用例依赖已存在的 engagement，需自建）、
   TRIVY（时间窗口）、其余 17 个历史阶段（未逐个 down -v）。""",
        """1. **L5：13/15 达标，剩 TRIVY + 17 个历史阶段未跑**：TRIVY 是时间窗口（单轮约 20 分钟），
   其余 17 个历史阶段未逐个 down -v。""",
    ),
    (
        """2. **L6 ⑤ 之外四维**：⑥ 破坏性需独占栈 15 分钟；⑦⑧ 需真模型预算跑 3×10 步；⑨ B1/B2 需重建整栈
   （B2 还要 3.12 镜像）。文件与命令已就绪，未执行。""",
        """2. **L6 ⑥ 破坏性 1/3**：整栈 restart 能恢复（steps 1→4、证据 1→4、无重复 fingerprint）；
   `docker kill` 与 `network disconnect 30s` 之后 worker 都报 `All connection attempts failed`
   （HTTP 客户端/解析没重建），且 kill 后容器一度 `Exited (137)` 停留 6 分钟没被自动拉起 —— 两条都是真缺陷。
3. **L6 ⑦⑧⑨**：⑦⑧ 需真模型预算跑 3×10 步；⑨ B1/B2 需重建整栈（B2 还要 3.12 镜像）。文件与命令已就绪。""",
    ),
    (
        """1. BYOK 的 planning→waiting_user 缺口（改 TaskStateMachine 或 worker 首个 tick 前先转 running）→ 12 个 L5。
2. verify_roe 的 ROE-03 用例自建 engagement → 13 个 L5；TRIVY 找个 20 分钟窗口 → 14。""",
        """1. 修 L6 ⑥ 的两条恢复缺陷（HTTP 客户端重建 + kill 后自动拉起确认）→ ⑥ 3/3，这是 L6 最便宜的一维。
2. TRIVY 找个 20 分钟窗口 → 14 个 L5；其余历史阶段按 `l5_gate.py --stages` 批量补。""",
    ),
]


def main() -> int:
    text = PATH.read_text(encoding="utf-8")
    applied, missing = 0, []
    for old, new in REPLACEMENTS:
        if old in text:
            text = text.replace(old, new, 1)
            applied += 1
        else:
            missing.append(old.splitlines()[0][:60])
    PATH.write_text(text, encoding="utf-8")
    print(f"applied={applied} missing={missing}")
    return 0 if not missing else 1


if __name__ == "__main__":
    raise SystemExit(main())
