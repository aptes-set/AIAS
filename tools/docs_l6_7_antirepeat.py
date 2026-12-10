"""One-shot: ⑦ 方案② 也被否掉（0.6333）—— 四组对照，⑦ 定性为产品级投入项。"""
from __future__ import annotations

import pathlib

FINAL = pathlib.Path("docs/REPORT-2026-12-10-FINAL.md")
STATE = pathlib.Path("docs/STATE-MASTER.md")

SECTION = """### 四之补 18 · ⑦ 方案②（反重复：最近 N 个动作入 prompt + 回落轮换工具族）也否掉了

实现（带开关，默认关，不改变产品行为）：

```text
ai-platform/app/runtime/reasoner.py
+ ANTI_REPEAT_FAMILIES = recon.http / authz.idor / web.sqli / web.xss / web.upload / web.ssrf
+ anti_repeat_enabled()   REASONER_ANTI_REPEAT=1 才生效
+ anti_repeat_note()      把最近 5 个已试动作整段塞进 prompt，并明确"必须换工具族"
+ anti_repeat_family()    回落时按 recent_decisions 条数轮换工具族（不是换 URL）
+ _from_provider 拼 note；_fallback 用轮换族替换 _infer_capability
tests/test_reasoner_anti_repeat.py  5 条（开关默认关 / note 带已试动作 / 空历史 / 族轮换 / 回落用轮换族）
实测：5 passed
```

打开开关后复测：

```text
REASONER_ANTI_REPEAT=1 docker compose up -d ai-platform   -> 容器内 REASONER_ANTI_REPEAT=1
python scripts/e2e/l6_dims.py --dim stability --runs 3 --steps 10
[run 1] 0.6   [run 2] 0.9   [run 3] 0.4   ->  avg 0.6333  (< 0.90)
log: docs/evidence/l6-stability-20261211-antirepeat.log
```

### 四组对照（同一台机器、同一晚）

```text
① 原样（默认 0.1、回落=换变体后缀）              0.6667 / 0.8333
② 回落改为"轮流探不同路径"（默认 0.1）            0.80        <- 目前最好
③ LLM_TEMPERATURE=0                              0.5909      <- 更差（确定性重复）
④ REASONER_ANTI_REPEAT=1（更长的反重复 prompt）   0.6333      <- 更差（prompt 变长，模型仍重复）
```

**结论**：这三个旋钮都不是 ⑦ 的解法；②是其中最好的（0.80），保留它但**不宣称通过**。
⑦ 剩下的差距不在"提示词/采样参数"这一层，而在**长程规划本身**（跨步记忆、换机制的真实决策）——
按任务书的说法这属于"产品级投入"，不是本轮再调参能解决的。⑦ 仍记 **FAIL**。

容器已恢复默认（`LLM_TEMPERATURE=0.1`、`REASONER_ANTI_REPEAT=0`），主库清回 task=0。

"""


def main() -> int:
    text = FINAL.read_text(encoding="utf-8")
    if "四之补 18" not in text:
        anchor = "## 五、已知限制与缺陷全表"
        text = text.replace(anchor, SECTION + anchor, 1)
        FINAL.write_text(text, encoding="utf-8")
        print("final updated")

    state = STATE.read_text(encoding="utf-8")
    if "四组对照" not in state:
        state += ("\n## ⑦ 四组对照（2026-12-11 00:32，同机同晚）\n\n"
                  "- ①原样 0.6667/0.8333  ②回落换真路径 **0.80（最好）**  ③temperature=0 0.5909  ④anti-repeat 0.6333\n"
                  "- 结论：三个旋钮都不是解法；②保留但不宣称通过；⑦ 记 FAIL，差距在长程规划（产品级投入）\n"
                  "- 开关与配置项都保留且默认关闭：LLM_TEMPERATURE=0.1、REASONER_ANTI_REPEAT=0\n"
                  "- 反重复有 5 条单测（tests/test_reasoner_anti_repeat.py），默认关不影响既有行为\n")
        STATE.write_text(state, encoding="utf-8")
        print("state updated")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
