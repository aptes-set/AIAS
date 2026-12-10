"""One-shot: P9 reaches L5 -> product-stage L5 = 13 (only P11 left)."""
from __future__ import annotations

import pathlib

FINAL = pathlib.Path("docs/REPORT-2026-12-10-FINAL.md")
STATE = pathlib.Path("docs/STATE-MASTER.md")
PHASE6 = pathlib.Path("docs/REPORT-2026-12-10-PHASE-6.md")

SECTION = """### 四之补 9 · P9 到 L5（13 个产品阶段），根因是"我给 /reports 找错了数据源"

P9-01 唯一失败的检查是 `report drawer renders paper reader`。我先后试错了两次，最后才摸对：

```text
错法 1（已回滚）：建 task + POST /api/v1/tasks/{id}/report
   -> 抽屉检查那次根本排在后面没生效，任务行还污染了 /tasks 空态断言（49->48 PASS）
错法 2（已回滚）：把 seed 收窄到抽屉窗口内（建 task + /report 再删）
   -> 空态断言干净了，但抽屉**仍然**超时：/reports 里没有行
正确：/reports 页面读的是 **scan_report**（GET /api/reports），由
   POST /api/reports/generate/{scanTaskId} 生成，与 task 表无关
   -> 用已有的 scan_task 生成一条真报告（不碰 task 表 -> G-06 的 task=0 不受影响）
```

实测（干净栈）：

```text
verify_p9_ui.py --only P9-01
[PASS] tasks empty state visible ... table_row_count=0
[PASS] report drawer renders paper reader -> {"srcdoc_len": 2538, "seeded_scan": false}
summary: PASS=52 FAIL=0

l5_gate --stages P9
clean_env=down_-v；run1 6 passed / run2 6 passed；negative PASS（P9-05 = PENDING-HUMAN）
level=L5  signoff P9-l5-20261210_205150.json
```

顺带一个环境陷阱：探针脚本留下的 2 条 task 行会让空态断言直接红
（`table_row_count: 2`）——这类残留必须用 R6 的三步法清掉再跑。

产品阶段 L5 更新为 **13 个**：P4.5 / P5 / P6 / P7 / P8 / P9 / P10 / P12A / P12B / P12C /
P12D / P13 / TENANT。只剩 **P11**（P11-05 的 L6-C：token 耗尽后任务停在 `running` 而不是
`waiting_user`，干净栈上可复现）。

"""


def main() -> int:
    text = FINAL.read_text(encoding="utf-8")
    if "四之补 9" in text:
        print("already present")
        return 0
    anchor = "## 五、已知限制与缺陷全表"
    text = text.replace(anchor, SECTION + anchor, 1)
    FINAL.write_text(text, encoding="utf-8")

    state = STATE.read_text(encoding="utf-8")
    old = "（**12 个**：另加 P12D / P13，超过任务书 §6.4 的 ≥10 门槛）"
    new = "（**13 个**：另加 P9 / P12D / P13，超过任务书 §6.4 的 ≥10 门槛）"
    if old in state:
        state = state.replace(old, new, 1)
        state = state.replace(
            "未达：P9（P9-01 report drawer）、P11（P11-05，失败来自它内部跑的 P12B 子断言）",
            "未达：只剩 P11（P11-05 的 L6-C：token 耗尽后停在 running，未转 waiting_user）", 1)
        STATE.write_text(state, encoding="utf-8")
        print("state updated")
    else:
        print("state anchor missing")

    if PHASE6.exists():
        phase6 = PHASE6.read_text(encoding="utf-8")
        if "P9 的 report drawer" not in phase6:
            phase6 = phase6.rstrip() + (
                "\n\n## 补记（2026-12-10 20:51）\n\n"
                "- P9-01 的 report drawer：数据源是 `scan_report`（`GET /api/reports` + "
                "`POST /api/reports/generate/{scanTaskId}`），不是 `task_report`；改用已有 scan_task 生成后\n"
                "  `PASS=52 FAIL=0`，四关 level=L5（signoff `P9-l5-20261210_205150.json`）。\n"
                "- 教训：先确认页面**真正调用**的接口，再决定怎么造数据；两次凭直觉的 seed 都白改了。\n")
            PHASE6.write_text(phase6, encoding="utf-8")
            print("phase6 note appended")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
