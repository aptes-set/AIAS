"""One-shot: record the transient G-04 crash observed on 2026-12-10 17:06 into PHASE-7 §4.3."""
from __future__ import annotations

import pathlib

PHASE7 = pathlib.Path("docs/REPORT-2026-12-10-PHASE-7.md")
NOTE = """
### 4.5 顺带记一次 G-04 抖动（不是 B1 引起，但要留档）

B1 拆栈后第一次跑 GLOBAL，G-04 直接红了：`counts passed=-1 ... 未解析到 passed 计数（测试可能没跑）`，
`output_tail` 里是 pytest 自身的栈（`in _console_main` → 进程异常退出）。手动重跑
`python -m pytest -q --no-header` → `1760 passed, 36 skipped`（232s）；再跑 GLOBAL → 9/9，
`g04_retries_total=1`（重试留痕生效，见 N-31）。

结论：这是 Windows 上 pytest 进程的偶发崩溃（与 B1 无因果，时间上相关），
gate 的"重试 + 留痕"机制按设计工作；但**同一现象在两次 GLOBAL 里出现一次**，说明
N-31 的"传输层抖动"之外还有"解释器级崩溃"，下一轮值得单独观察。
"""


def main() -> int:
    text = PHASE7.read_text(encoding="utf-8")
    if "### 4.5" in text:
        print("already noted")
        return 0
    anchor = "## 5. 下一步"
    if anchor not in text:
        print("anchor missing")
        return 1
    text = text.replace(anchor, NOTE + "\n" + anchor, 1)
    PHASE7.write_text(text, encoding="utf-8")
    print("note added")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
