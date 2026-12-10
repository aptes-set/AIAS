"""One-shot: ⑦ 第二次尝试（fallback 换路径探新证据）—— 0.80，仍 FAIL，但方差来源已定位。"""
from __future__ import annotations

import pathlib

FINAL = pathlib.Path("docs/REPORT-2026-12-10-FINAL.md")
STATE = pathlib.Path("docs/STATE-MASTER.md")

SECTION = """### 四之补 16 · ⑦ 的第一次"降方差"尝试：0.6667/0.8333 → **0.80**（仍未过）

思路：上次定位到"模型重复同一 next_action → 运行时回落确定性帧 → 那一步没新证据"。
于是把**回落动作**从"同一句话加变体后缀"改成"按 `recent_decisions` 条数轮流探一个不同路径"：

```text
ai-platform/app/runtime/reasoner.py
+ _PROBE_PATHS = ("/", "/healthz", "/login", "/robots.txt", "/api", "/admin",
+                 "/sitemap.xml", "/.well-known/security.txt", "/favicon.ico")
+ _probe_action(): index = len(recent_decisions) % len(_PROBE_PATHS) -> "采集 {target}{path} 的响应（变体 N）"
  _fallback(): 优先用 _probe_action()，再交给 _distinct_action() 兜底
```

为什么保留"（变体 N）"这几个字：P3 合同测试 `test_fallback_frame_never_repeats_recent_action`
要求回落动作必须带"变体"标记 —— 这条**不允许放宽**，所以是"换真路径 + 保留合同标记"，
而不是把测试改掉。

实测（重新构建 ai-platform 镜像后）：

```text
python scripts/e2e/l6_dims.py --dim stability --runs 3 --steps 10
[run 1] ratio=0.5   [run 2] ratio=1.0   [run 3] ratio=0.9
[FAIL] stability avg_effective_ratio=0.8 threshold=0.9
log: docs/evidence/l6-stability-20261210-r4.log
全量 AI 单测：1762 passed, 36 skipped（含 P3 合同 34 条、BYOK 14 条）
```

对比三次复测：**0.6667 → 0.8333 → 0.80**。有改善但**没到 0.9**，所以 ⑦ 仍记 FAIL。

**方差到底来自哪**：三次里总有一次掉到 0.5 —— 那一次是模型连续几步都在重复同一个动作，
运行时的"重试一次"也救不回来。剩下的手段有两条（都要动产品行为，得先问）：
1. 把 `LLM_TEMPERATURE` 暴露成配置，验收时给 0（降低非确定性）；
2. 更强的防重复：把"最近 N 个动作"整段塞进 prompt 并明确禁止，或换动作族（tool family）而不是换 URL。

另外顺手修了测量卫生：`l6_dims.cleanup()` 现在对"运行中删不掉（409）"的任务先 stop 再 delete，
失败会打印 `删除失败 status=...` 而不是假装成功（上一版 `deleted=0/3` 就是运行中删不掉）。

"""


def main() -> int:
    text = FINAL.read_text(encoding="utf-8")
    if "四之补 16" not in text:
        anchor = "## 五、已知限制与缺陷全表"
        text = text.replace(anchor, SECTION + anchor, 1)
        FINAL.write_text(text, encoding="utf-8")
        print("final updated")

    state = STATE.read_text(encoding="utf-8")
    if "第一次降方差尝试" not in state:
        state += ("\n## ⑦ 第一次降方差尝试（2026-12-11 00:08）\n\n"
                  "- 改动：reasoner 回落时按 recent_decisions 轮流探不同路径（保留 P3 合同的\"变体\"标记）\n"
                  "- 复测：0.5 / 1.0 / 0.9 -> avg **0.80**（前两次 0.6667 / 0.8333）—— 有改善但仍 < 0.90 -> ⑦ 仍 FAIL\n"
                  "- 剩余方差来源：总有一步模型连续重复动作，运行时重试救不回；下一步要么暴露 LLM_TEMPERATURE=0，\n"
                  "  要么把\"最近 N 个动作\"整段入 prompt 强禁重复/换动作族\n"
                  "- 顺手修 l6_dims.cleanup()：运行中任务 409 时先 stop 再 delete，失败打印真实状态\n")
        STATE.write_text(state, encoding="utf-8")
        print("state updated")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
