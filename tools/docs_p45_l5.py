"""One-shot: record P4.5 L5 + P5/P9 single-failure state (product L5 = 8)."""
from __future__ import annotations

import pathlib

FINAL = pathlib.Path("docs/REPORT-2026-12-10-FINAL.md")
STATE = pathlib.Path("docs/STATE-MASTER.md")

SECTION = """### 四之补 4 · 登录自举再扩两个脚本；P4.5 到 L5，P5/P9 各剩 1 条

新增 `_lab_auth.login_any(client, username, password)`：
* `admin` → 走 `login_with_bootstrap`（清 must_change_password + 恢复默认口令）；
* 其它账号（如 `e2e_runner`）→ 先登录，20001/20002 时**带验证码自动注册**再登录。

接入 `verify_stack.py`（P45-06 的项目路径）与 `verify_p5_report.py`（P5-07/09）。

```text
python scripts/e2e/verify_stack.py         -> 54/54 checks passed（P45-06 修好）
```

干净环境批跑（一次 `down -v`）：

```text
P4.5  run1 9 passed / run2 9 passed   negative PASS  -> **L5**（P4.5-l5-20261210_194227.json）
P5    run1 9 passed + P5-07 FAIL / run2 同（P5-11 = PENDING-HUMAN）  -> BELOW-L5
P9    run1 5 passed + P9-01 FAIL / run2 同（P9-05 = PENDING-HUMAN）  -> BELOW-L5
```

两个剩余失败的现状（下一轮继续）：

```text
P5-07  PoC 复跑没拿到响应：{'status': None, 'matchedExpected': None}；
       同一条 item 的负向（越界 replay -> 409 SCOPE_DENIED）是 PASS 的。
P9-01  verify_p9_ui.py 退出码 1，但 output_tail 里能看到的子断言都是 PASS
       （not-found 真态、无未捕获 JS 错误、无 404 静态资源；routes=19 screenshots=51）。
       需要看 docs/evidence/p9/<ts>/review.md 定位那一条。
```

产品阶段 L5 更新为 **8 个**：P4.5 / P6 / P7 / P8 / P12A / P12B / P12C / TENANT（门槛 ≥10，差 2）。

"""


def main() -> int:
    text = FINAL.read_text(encoding="utf-8")
    if "四之补 4" in text:
        print("already present")
        return 0
    anchor = "## 五、已知限制与缺陷全表"
    text = text.replace(anchor, SECTION + anchor, 1)
    FINAL.write_text(text, encoding="utf-8")

    state = STATE.read_text(encoding="utf-8")
    old = "**P6 / P7 / P8 / P12A / P12B / P12C / TENANT** 已到 L5（7 个）"
    new = ("**P4.5 / P6 / P7 / P8 / P12A / P12B / P12C / TENANT** 已到 L5（8 个）；\n"
           "  P5、P9 各剩 1 条（P5-07 / P9-01），其余未跑")
    if old in state:
        state = state.replace(old, new, 1)
        STATE.write_text(state, encoding="utf-8")
        print("state updated")
    else:
        print("state anchor missing")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
