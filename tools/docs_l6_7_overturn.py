"""One-shot: ⑦ 稳定性今天两次复测都没过 —— 推翻 FINAL 早先的 PASS 结论。"""
from __future__ import annotations

import pathlib

FINAL = pathlib.Path("docs/REPORT-2026-12-10-FINAL.md")
PHASE7 = pathlib.Path("docs/REPORT-2026-12-10-PHASE-7.md")
STATE = pathlib.Path("docs/STATE-MASTER.md")

SECTION = """### 四之补 15 · **推翻 ⑦ 稳定性 = PASS**：今天两次复测都没到 0.9

上一轮之后我改了 `reasoner`（DEF-01 的凭据错误不再回落）。改完必须重测 L6 维度，结果 ⑦ 翻了：

```text
python scripts/e2e/l6_dims.py --dim stability --runs 3 --steps 10      # 第一次复测
[run 1] ratio=0.7   [run 2] ratio=1.0   [run 3] ratio=0.3
[FAIL] stability avg_effective_ratio=0.6667 threshold=0.9

python scripts/e2e/l6_dims.py --dim stability --runs 3 --steps 10      # 第二次复测
[run 1] ratio=1.0   [run 2] ratio=1.0   [run 3] ratio=0.5
[FAIL] stability avg_effective_ratio=0.8333 threshold=0.9

logs: docs/evidence/l6-stability-20261210-r2.log / -r3.log
```

**根因（日志里能直接看到）**：模型反复提出同一个 next_action，运行时按设计回落确定性帧 →

```text
reasoner retry still repeated; falling back to deterministic frame
reasoner next_action repeated ('POST http://aias-backend:8080/login 使用 JSON 体 ...'); requesting a different action once
```

回落那一步不产生新证据 → 有效步下降。所以 ⑦ 的通过与否取决于"模型这一步会不会自我重复"，
**单次运行会在 0.3~1.0 之间跳**，三次平均没有稳定 ≥0.9。

同一天重测的另外两维是过的（留档）：

```text
⑥ 破坏性  python scripts/e2e/l6_gate.py --dim destructive
          A kill 1->6 steps / B 断网 30s 6->7 / C 整栈 restart 7->9，三次 duplicate_fingerprints=0 -> PASS 3/3
⑧ 成本    python scripts/e2e/l6_dims.py --dim cost
          tokens/step=2917.3（三次 3021.0 / 2823.1 / 2917.3）≤ 3684（旧基线 3070×1.2）-> PASS
          注意：脚本在未给 baseline 时会用本轮值当基线（日志 baseline=2917.3），
          所以这里同时用 FINAL 记录的 3070×1.2=3684 独立判过一次。
```

**结论调整**：L6 = ⑤ PASS / ⑥ PASS / ⑦ **FAIL（0.6667、0.8333 两次都未达 0.9）** / ⑧ PASS / ⑨ FAIL。
L6 阶段数仍为 0 —— 而且现在不止 ⑨ 一项挡着，⑦ 也挡着。
早先那次 0.9667 的 PASS 不是假数据，但它**不可复现**，按"不把 DEGRADED 写成 PASS"的口径，
这里必须改成 FAIL，并写明"降方差"才是下一步的真活儿（不是再跑一次碰运气）。

"""

UPD_97 = """⑤ 盲测         PASS  3/3（容器内无预期答案、无 stage 名）
⑥ 破坏性       PASS  3/3（2026-12-10 23:14 复测：kill / 断网 30s / 整栈 restart 后继续，duplicate_fingerprints=0）
⑦ 稳定性       FAIL  2026-12-10 两次复测 0.6667 / 0.8333 均 < 0.90（根因：模型重复 next_action -> 确定性回落 -> 有效步下降）
⑧ 成本         PASS  tokens/step 2917.3（三次均值）≤ 3684（3070×1.2）
⑨ 跨环境       FAIL  B1：GLOBAL 9/9 + 4 个阶段跑绿；B2：BLOCKED（registry 不可达 + build 无代理）"""


def main() -> int:
    text = FINAL.read_text(encoding="utf-8")
    if "四之补 15" not in text:
        anchor = "## 五、已知限制与缺陷全表"
        text = text.replace(anchor, SECTION + anchor, 1)
        # 同步 §4.3 的五维现状块
        old_block_start = text.find("⑤ 盲测         PASS  3/3（容器内无预期答案、无 stage 名）")
        if old_block_start >= 0:
            old_block_end = text.find("```", old_block_start)
            text = text[:old_block_start] + UPD_97 + "\n" + text[old_block_end:]
        FINAL.write_text(text, encoding="utf-8")
        print("final updated")

    if PHASE7.exists():
        phase7 = PHASE7.read_text(encoding="utf-8")
        if "推翻 ⑦" not in phase7:
            phase7 = phase7.rstrip() + "\n\n" + SECTION
            PHASE7.write_text(phase7, encoding="utf-8")
            print("phase7 updated")

    state = STATE.read_text(encoding="utf-8")
    if "⑦ 稳定性 FAIL" not in state:
        state += ("\n## L6 ⑦ 稳定性（推翻早先 PASS，2026-12-10 23:30）\n\n"
                  "- 两次复测 avg_effective_ratio=0.6667 / 0.8333，均 < 0.90 阈值 -> **FAIL**\n"
                  "- 根因：模型重复同一 next_action -> 运行时确定性回落 -> 该步不产生新证据（日志可见）\n"
                  "- ⑥ 破坏性 3/3 PASS、⑧ 成本 2917.3 ≤ 3684 PASS（同日复测）\n")
        STATE.write_text(state, encoding="utf-8")
        print("state updated")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
