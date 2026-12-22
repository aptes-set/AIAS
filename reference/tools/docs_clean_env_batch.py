"""One-shot: record the clean-env L5 batch results (P6 L5; P4.5/P5/P9 below with reasons)."""
from __future__ import annotations

import pathlib

FINAL = pathlib.Path("docs/REPORT-2026-12-10-FINAL.md")
STATE = pathlib.Path("docs/STATE-MASTER.md")

SECTION = """### 四之补 3 · 干净环境批跑（P4.5/P5/P6/P9）与一个系统性修法

发现一个**系统性根因**：新卷上管理员带 `must_change_password=1`，凡是"自己登录 + 调写接口"的
`verify_*` 都会 403 `40301`。之前只在少数脚本里加了 bootstrap，于是 P4.5/P5/P6/P9 在干净栈上
成片红（例：P5-02 `create task failed: 403 {'code': 40301}`）。

修法不在每个脚本里重复，而在**"干净环境"这一关统一清标志**：`l5_gate.gate_clean_env()` 起栈后
调一次 `_lab_auth.login_with_bootstrap()`（改密→改回默认），并把结果写进 signoff 的
`admin_bootstrap` 字段。

修完重跑（每次都是一次 `down -v`）：

```text
P6    run1 4 passed / run2 4 passed  negative PASS  -> **L5**（signoff P6-l5-20261210_193106.json）
P4.5  run1 8 passed + P45-06 FAIL / run2 同        -> BELOW-L5（signoff P4.5-l5-20261210_193106.json）
P5    run1 8 passed + P5-07/P5-09 FAIL / run2 同    -> BELOW-L5（P5-11 是 PENDING-HUMAN）
P9    未在修完后重跑（单轮 ≈ 7 分钟 ×2；上一轮 P9-01/02 红，原因同 40301）
```

P5-09 的失败信息仍值得记：`login failed: {'code': 20001 ... 用户名或密码错误}` —— 该脚本用**固定账号**
登录，不是 bootstrap 那条路径，属"待统一 bootstrap"清单里的下一条。

产品阶段 L5 更新为 **7 个**：P6 / P7 / P8 / P12A / P12B / P12C / TENANT。

"""


def main() -> int:
    text = FINAL.read_text(encoding="utf-8")
    if "四之补 3" in text:
        print("already present")
        return 0
    anchor = "## 五、已知限制与缺陷全表"
    text = text.replace(anchor, SECTION + anchor, 1)
    FINAL.write_text(text, encoding="utf-8")

    state = STATE.read_text(encoding="utf-8")
    old = "**P8 / P12A / P12B / P12C / TENANT** 已到 L5"
    new = "**P6 / P7 / P8 / P12A / P12B / P12C / TENANT** 已到 L5（7 个）"
    if old in state:
        state = state.replace(old, new, 1)
        STATE.write_text(state, encoding="utf-8")
        print("state updated")
    else:
        print("state anchor missing")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
