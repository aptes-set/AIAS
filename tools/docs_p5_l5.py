"""One-shot: record P5 L5 (9 product stages) + the failed P9 seed attempt."""
from __future__ import annotations

import pathlib

FINAL = pathlib.Path("docs/REPORT-2026-12-10-FINAL.md")
STATE = pathlib.Path("docs/STATE-MASTER.md")

SECTION = """### 四之补 5 · P5 到 L5（第 9 个产品阶段）+ 一次"修错了"的 P9 尝试

**P5 的红因是产品契约变了**：Phase 2 给 backend PoC replay 补了 ROE 闸门（N-29），
没有 engagement 的任务 replay 直接 409 `ROE_DENIED`：

```text
{"code":"ROE_DENIED","message":"PoC replay 被 ROE 拒绝：task has no engagement",
 "details":{"layer":"poe_replay","roe_code":"no_engagement"}}
```

修法：`verify_p5_report.py` 建任务前先建一条 active 交战（`lab-l1` 在 scope 内）并绑定
`engagementId`；负向的"越界 replay -> 409 SCOPE_DENIED"原样保留。

```text
python scripts/e2e/verify_p5_report.py --only P5-07
[PASS] P5-07 按 PoC 真发请求并匹配 expected_result -> {'status': 200, 'matchedExpected': True}
[PASS] P5-07 越界目标 replay 被拒（409 SCOPE_DENIED）

python scripts/e2e/l5_gate.py --stages P5
clean_env=down_-v；run1 10 passed / run2 10 passed；negative PASS（P5-11 = PENDING-HUMAN）
level=L5  signoff P5-l5-20261210_195607.json
```

**P9 那一次尝试是错的，已回滚**（写在这里防止下次重犯）：为了让 `report drawer renders paper reader`
有数据，我在 P9 脚本里加了 `seed_report()`（建任务 + POST /report）。结果 P9-01 从 49 PASS/1 FAIL
变成 **48 PASS/2 FAIL** —— 新加的一条是 `tasks empty state visible (real empty data)`，
因为种的那条任务让"空态"不再是空。说明 P9-01 要的是**已 finalize 的任务 + 真报告行**，
且不能污染空态检查；正确做法应是在抽屉检查期间临时造、检查完立刻删，且不能影响 `/tasks` 空态断言。

产品阶段 L5 更新为 **9 个**：P4.5 / P5 / P6 / P7 / P8 / P12A / P12B / P12C / TENANT（门槛 10，差 1）。

"""


def main() -> int:
    text = FINAL.read_text(encoding="utf-8")
    if "四之补 5" in text:
        print("already present")
        return 0
    anchor = "## 五、已知限制与缺陷全表"
    text = text.replace(anchor, SECTION + anchor, 1)
    FINAL.write_text(text, encoding="utf-8")

    state = STATE.read_text(encoding="utf-8")
    old = "**P4.5 / P6 / P7 / P8 / P12A / P12B / P12C / TENANT** 已到 L5（8 个）"
    new = "**P4.5 / P5 / P6 / P7 / P8 / P12A / P12B / P12C / TENANT** 已到 L5（9 个）"
    if old in state:
        state = state.replace(old, new, 1)
        state = state.replace("P5、P9 各剩 1 条（P5-07 / P9-01），其余未跑",
                              "P9 剩 1 条（P9-01 的 report drawer），P10/P11/P12D/P13 未跑", 1)
        STATE.write_text(state, encoding="utf-8")
        print("state updated")
    else:
        print("state anchor missing")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
