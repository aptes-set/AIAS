"""One-shot: P10 reaches L5 -> product-stage L5 = 10 (master threshold met)."""
from __future__ import annotations

import pathlib

FINAL = pathlib.Path("docs/REPORT-2026-12-10-FINAL.md")
STATE = pathlib.Path("docs/STATE-MASTER.md")

SECTION = """### 四之补 6 · **产品阶段 L5 达到 10 个（任务书 §6.4 门槛已满足）**

```text
python scripts/e2e/l5_gate.py --stages P10,P11,P13
[PASS] clean_env(multi) method=down_-v
P10  run1 3 passed / run2 3 passed   negative PASS  -> L5（P10-l5-20261210_201508.json）
P11  run1 3 passed + P11-05 FAIL / run2 同（P11-04 PENDING-HUMAN）-> BELOW-L5
P13  run1 1 passed + P13-01..05 FAIL（5.7s，登录被锁）-> BELOW-L5
multi summary: L5=1/3 -> ['P10']
```

产品阶段 L5 合计（按任务书 §6.1 的分母）：

```text
L5（10）：P4.5 / P5 / P6 / P7 / P8 / P10 / P12A / P12B / P12C / TENANT
未达：P9（P9-01 report drawer）、P11（P11-05）、P13（登录被锁）、P12D（未跑）、GLOBAL（它自己是闸门）
```

### 四之补 7 · 两个新发现（都在别人的失败里捞出来的）

1. **P13 的登录被锁**：`login failed for e2e_runner: {'code': 20002, 'message': '登录失败次数过多，请 5 分钟后重试'}`
   —— 我前面用错口令探测把账号/IP 打进了限流窗口。P13 脚本用的是固定账号登录，
   应改走 `_lab_auth.login_any`（admin 改密自举 + 其它账号缺失自动注册）。
2. **P11-05 的失败**是 `l6` 那套里 `P12B-01..05` 两条子断言（见 `docs/evidence/P11/l6-*.json` 的
   `summary: PASS=13 FAIL=2`），不是 P11 自己的治理断言。

"""


def main() -> int:
    text = FINAL.read_text(encoding="utf-8")
    if "四之补 6" in text:
        print("already present")
        return 0
    anchor = "## 五、已知限制与缺陷全表"
    text = text.replace(anchor, SECTION + anchor, 1)
    FINAL.write_text(text, encoding="utf-8")

    state = STATE.read_text(encoding="utf-8")
    old = "**P4.5 / P5 / P6 / P7 / P8 / P12A / P12B / P12C / TENANT** 已到 L5（9 个）"
    new = ("**P4.5 / P5 / P6 / P7 / P8 / P10 / P12A / P12B / P12C / TENANT** 已到 L5\n"
           "  （**10 个，达到任务书 §6.4 门槛**）")
    if old in state:
        state = state.replace(old, new, 1)
        state = state.replace("P9 剩 1 条（P9-01 的 report drawer），P10/P11/P12D/P13 未跑",
                              "未达：P9（P9-01 report drawer）、P11（P11-05）、P13（登录被限流锁）、P12D（未跑）", 1)
        STATE.write_text(state, encoding="utf-8")
        print("state updated")
    else:
        print("state anchor missing")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
