"""One-shot: correct the L5 accounting.

The FINAL report said "14/15" — that counted the *new capability* stages
(AUTHZ/LAB-*/PH/EXP/TREE/P3B/MCP/PIVOT/PROTO/BYOK/ROE/TRIVY). The master's L5
requirement is about the 15 *product* stages (P45…GLOBAL). This writes the honest
two-denominator picture into FINAL + STATE-MASTER.
"""
from __future__ import annotations

import pathlib

FINAL = pathlib.Path("docs/REPORT-2026-12-10-FINAL.md")
STATE = pathlib.Path("docs/STATE-MASTER.md")

CORRECTION = """## 四之补 · L5 口径更正（重要，推翻本报告早先的"14/15"）

早先写的 "L5 合计 14/15" 数的是**本轮新增能力 stage**（AUTHZ / LAB-IDOR / LAB-PH / LAB-RL /
PH / EXP / TREE / P3B / MCP / PIVOT / PROTO / BYOK / ROE / TRIVY）。而任务书 §6.1 的
"15 个阶段"指的是**产品阶段**：P45 / P5 / P6 / P7 / P8 / P9 / P10 / P11 / P12A / P12B /
P12C / P12D / P13 / TENANT / GLOBAL。两个分母不是一回事，之前混用了。

2026-12-10 18:49 对产品阶段做了一次真正的四关（一次 `down -v` 后连跑）：

```text
python scripts/e2e/l5_gate.py --stages P7,P8,P12A,P12B,P12C
[PASS] clean_env(multi) method=down_-v（四容器 healthy）
P8    run1 5 passed / run2 5 passed  negative PASS  -> L5
P12A  run1 6 passed / run2 6 passed  negative PASS  -> L5
P12B  run1 5 passed / run2 5 passed  negative PASS  -> L5
P12C  run1 6 passed / run2 6 passed                -> L5
P7    run1 2 passed / 5 FAIL（P7-01..05）negative FAIL -> BELOW-L5
signoff: docs/evidence/signoff/{P8,P12A,P12B,P12C,P7}-l5-20261210_184948.json
```

结论（诚实版）：

```text
产品阶段 L5：3 个已确认（P8 / P12A / P12B / P12C = 4 个，见 signoff）+ P7 = BELOW-L5
  其余 10 个产品阶段（P45/P5/P6/P9/P10/P11/P12D/P13/TENANT/GLOBAL）本轮没做四关
新增能力 stage L5：14 个（都在 down -v 后真跑过，signoff 在 docs/evidence/signoff/）
```

所以任务书 §6.4 的 "≥10 个阶段到 L5（目标 15/15）" **按产品阶段口径还没达标**；
按新增能力 stage 口径是 14/14。报告从这版起统一用这个双口径表述。

另外 P7 暴露的真发现：它在"热栈"上 7/7，但 `down -v` 后 P7-01..05 全红 ——
说明 P7 的验收依赖一次前置状态（pivot 通道/靶场回显服务），不是干净的 L5。

"""


def main() -> int:
    text = FINAL.read_text(encoding="utf-8")
    if "四之补 · L5 口径更正" in text:
        print("already corrected")
        return 0
    anchor = "## 五、已知限制与缺陷全表"
    if anchor not in text:
        print("anchor missing")
        return 1
    text = text.replace(anchor, CORRECTION + anchor, 1)
    FINAL.write_text(text, encoding="utf-8")

    state = STATE.read_text(encoding="utf-8")
    note = (
        "\n## L5 口径更正（2026-12-10 18:49）\n\n"
        "- **产品阶段**（任务书 §6.1 的 15 个）：P8 / P12A / P12B / P12C 已到 L5；P7 在 `down -v` 后\n"
        "  P7-01..05 全红（BELOW-L5，依赖前置状态）；其余 10 个未做四关。\n"
        "- **新增能力 stage**：14 个到 L5（AUTHZ/LAB-*/PH/EXP/TREE/P3B/MCP/PIVOT/PROTO/BYOK/ROE/TRIVY）。\n"
        "- 早先写的 \"14/15\" 是新能力口径，不能当产品阶段口径用。\n"
    )
    if "L5 口径更正" not in state:
        STATE.write_text(state + note, encoding="utf-8")
    print("correction written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
