"""One-shot: record the single-session 14/14 L5 run (end-to-end re-verification)."""
from __future__ import annotations

import pathlib

FINAL = pathlib.Path("docs/REPORT-2026-12-10-FINAL.md")
STATE = pathlib.Path("docs/STATE-MASTER.md")

SECTION = """### 四之补 14 · 端到端复验：一条命令跑出 **L5=14/14**（一次性，不再靠多轮攒）

前面 14 个阶段的 signoff 是分多轮攒出来的。这轮做了一次**连续复验**：只做一次 `down -v`，
随后按顺序把 14 个产品阶段全跑两遍（含各自的负向探针）：

```text
python scripts/e2e/l5_gate.py --stages "P4.5,P5,P6,P7,P8,P9,P10,P11,P12A,P12B,P12C,P12D,P13,TENANT"
[PASS] clean_env(multi) method=down_-v containers={aias-ai/backend/mysql/browser: healthy}
P4.5  L5   P5  L5（P5-11 PENDING-HUMAN）   P6  L5   P7  L5
P8    L5   P9  L5（P9-05 PENDING-HUMAN）   P10 L5   P11 L5（P11-04 PENDING-HUMAN）
P12A  L5   P12B L5   P12C L5   P12D L5   P13 L5   TENANT L5
multi summary: L5=14/14 -> ['P4.5','P5','P6','P7','P8','P9','P10','P11','P12A','P12B','P12C','P12D','P13','TENANT']
log: docs/evidence/l5-all-stages-20261210.log
```

紧接着在**同一套栈**上跑 GLOBAL：

```text
docker exec aias-mysql mysql ... "SELECT COUNT(*) FROM aias.task"  -> 0     # 各阶段自己清干净了
powershell -File scripts/acceptance.ps1 -Stage GLOBAL              -> PASS=9 FAIL=0
evidence: docs/evidence/acceptance/GLOBAL-20261210_230616.json
```

这条证据的意义：14/14 不是"每个阶段各自那一次绿"拼起来的，而是**一次干净环境、一条命令、连续跑完**；
而且跑完主库仍是 task=0，GLOBAL 仍然 9/9。

"""


def main() -> int:
    text = FINAL.read_text(encoding="utf-8")
    if "四之补 14" in text:
        print("already present")
        return 0
    anchor = "## 五、已知限制与缺陷全表"
    text = text.replace(anchor, SECTION + anchor, 1)
    FINAL.write_text(text, encoding="utf-8")

    state = STATE.read_text(encoding="utf-8")
    if "端到端复验" not in state:
        state += ("\n## 端到端复验（2026-12-10 22:52~23:06）\n\n"
                  "- 一条命令、一次 down -v：`l5_gate --stages P4.5,P5,P6,P7,P8,P9,P10,P11,P12A,P12B,P12C,P12D,P13,TENANT`\n"
                  "  -> **L5=14/14**（log `docs/evidence/l5-all-stages-20261210.log`）\n"
                  "- 同一套栈上紧接着 GLOBAL 9/9（`GLOBAL-20261210_230616.json`），主库 task=0（各阶段自清）\n")
        STATE.write_text(state, encoding="utf-8")
        print("state updated")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
