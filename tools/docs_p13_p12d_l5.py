"""One-shot: P13 + P12D reach L5 -> product-stage L5 = 12."""
from __future__ import annotations

import pathlib

FINAL = pathlib.Path("docs/REPORT-2026-12-10-FINAL.md")
STATE = pathlib.Path("docs/STATE-MASTER.md")

SECTION = """### 四之补 8 · P13 / P12D 也到 L5 —— 产品阶段 **12 个**

`verify_p13_governance.py` 的登录也改走 `_lab_auth.login_any`（之前用固定账号，
干净栈上要么 20001，要么把自己打进"登录失败次数过多，请 5 分钟后重试"的限流窗口）。

```text
python scripts/e2e/l5_gate.py --stages P13
clean_env=down_-v；run1 6 passed / run2 6 passed；negative PASS  -> L5（P13-l5-20261210_202703.json）

python scripts/e2e/l5_gate.py --stages P11,P12D
P12D  run1 7 passed / run2 7 passed；negative PASS  -> L5（P12D-l5-20261210_202805.json）
P11   run1 3 passed + P11-05 FAIL / run2 同（P11-04 PENDING-HUMAN）-> BELOW-L5
```

产品阶段 L5 合计（§6.1 分母 15）：

```text
L5（12）：P4.5 / P5 / P6 / P7 / P8 / P10 / P12A / P12B / P12C / P12D / P13 / TENANT
未达（2）：P9（P9-01 report drawer 需要"已 finalize 任务 + 真报告行"且不能污染空态断言）、
          P11（P11-05 的失败其实来自它内部跑的 P12B 子断言，见 docs/evidence/P11/l6-*.json）
说明：GLOBAL 本身是闸门（9/9），不参与"阶段 L5"计数。
```

任务书 §6.4 的 **≥10 个阶段 L5 已满足（12 个）**；L6 仍差 ⑨（B1 已过 GLOBAL + 4 个阶段，B2 环境阻塞）。

"""


def main() -> int:
    text = FINAL.read_text(encoding="utf-8")
    if "四之补 8" in text:
        print("already present")
        return 0
    anchor = "## 五、已知限制与缺陷全表"
    text = text.replace(anchor, SECTION + anchor, 1)
    FINAL.write_text(text, encoding="utf-8")

    state = STATE.read_text(encoding="utf-8")
    old = "（**10 个，达到任务书 §6.4 门槛**）"
    new = "（**12 个**：另加 P12D / P13，超过任务书 §6.4 的 ≥10 门槛）"
    if old in state:
        state = state.replace(old, new, 1)
        state = state.replace(
            "未达：P9（P9-01 report drawer）、P11（P11-05）、P13（登录被限流锁）、P12D（未跑）",
            "未达：P9（P9-01 report drawer）、P11（P11-05，失败来自它内部跑的 P12B 子断言）", 1)
        STATE.write_text(state, encoding="utf-8")
        print("state updated")
    else:
        print("state anchor missing")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
