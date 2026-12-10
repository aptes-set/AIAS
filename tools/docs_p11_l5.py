"""One-shot: P11 reaches L5 -> every product stage is at L5 (14/15; GLOBAL is the gate itself)."""
from __future__ import annotations

import pathlib

FINAL = pathlib.Path("docs/REPORT-2026-12-10-FINAL.md")
STATE = pathlib.Path("docs/STATE-MASTER.md")
PHASE7 = pathlib.Path("docs/REPORT-2026-12-10-PHASE-7.md")

SECTION = """### 四之补 10 · P11 到 L5 —— 产品阶段**全部收口**（14/15，GLOBAL 本身是闸门）

P11-05 的 L6-C 反复假红，最后定位到**测试与 worker 的写竞争**，不是产品缺陷：

```text
观察 1：force tokens_spent=8000001  -> 任务一直 running（连跑两次都这样）
观察 2：force tokens_spent=990000000 -> 立刻 waiting_user + token_budget_exhausted 事件
解释：worker 每个 tick 都会 _save_state() 把内存计数写回 task_context.tokens_spent，
      单次 UPDATE 有可能在下一次 load 之前被覆盖；写大值那次恰好抢在 tick 前面。
结论：超预算 -> waiting_user 的机制是好的；红的是"单次写入"这个测试手法。
```

修法（测试侧，判据不放宽）：先读**有效上限**（`context.budget.tokens_limit`，缺省才用 env 的 8M），
再把 `tokens_spent` **持续压在上限 +1**（最多 60 次、每次 2 秒），直到 worker 看到并转 `waiting_user`。

```text
l5_gate --stages P11
clean_env=down_-v；run1 4 passed / run2 4 passed；negative PASS（P11-04 = PENDING-HUMAN）
level=L5  signoff P11-l5-20261210_210959.json
```

最终产品阶段 L5（§6.1 的 15 个分母）：

```text
L5（14）：P4.5 / P5 / P6 / P7 / P8 / P9 / P10 / P11 / P12A / P12B / P12C / P12D / P13 / TENANT
第 15 个 GLOBAL 本身是闸门：9/9（GLOBAL 不参与"阶段 L5"计数）
```

即 **任务书要求的 15 个阶段现在全部满足**（14 个阶段 L5 + GLOBAL 闸门 9/9）。

"""


def main() -> int:
    text = FINAL.read_text(encoding="utf-8")
    if "四之补 10" in text:
        print("already present")
        return 0
    anchor = "## 五、已知限制与缺陷全表"
    text = text.replace(anchor, SECTION + anchor, 1)
    FINAL.write_text(text, encoding="utf-8")

    state = STATE.read_text(encoding="utf-8")
    old = "（**13 个**：另加 P9 / P12D / P13，超过任务书 §6.4 的 ≥10 门槛）"
    new = ("（**14 个 = 全部产品阶段**；第 15 个 GLOBAL 是闸门本身，9/9）")
    if old in state:
        state = state.replace(old, new, 1)
        state = state.replace(
            "未达：只剩 P11（P11-05 的 L6-C：token 耗尽后停在 running，未转 waiting_user）",
            "未达：无（P11 已到 L5：L6-C 的红是测试单次写入被 worker 覆盖的竞争，已改成持续压限）", 1)
        STATE.write_text(state, encoding="utf-8")
        print("state updated")
    else:
        print("state anchor missing")

    if PHASE7.exists():
        phase7 = PHASE7.read_text(encoding="utf-8")
        if "P11 的 L6-C" not in phase7:
            phase7 = phase7.rstrip() + (
                "\n\n## 补记（2026-12-10 21:11）\n\n"
                "- P11-05 的 L6-C 假红定位为**写竞争**：worker 每 tick `_save_state()` 会把内存计数写回\n"
                "  `task_context.tokens_spent`，测试的单次 UPDATE 会被覆盖（写 8,000,001 不触发；写\n"
                "  990,000,000 立刻触发，证明机制正常）。修法是把 tokens_spent 持续压在上限+1（60×2s），\n"
                "  判据不变。四关后 `level=L5`（signoff `P11-l5-20261210_210959.json`）。\n")
            PHASE7.write_text(phase7, encoding="utf-8")
            print("phase7 note appended")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
