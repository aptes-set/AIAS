"""One-shot: ⑦ 方案①（temperature=0）被实测否掉 —— 0.5909，比不改还差。"""
from __future__ import annotations

import pathlib

FINAL = pathlib.Path("docs/REPORT-2026-12-10-FINAL.md")
STATE = pathlib.Path("docs/STATE-MASTER.md")

SECTION = """### 四之补 17 · ⑦ 方案①（`temperature=0`）被自己的实测否掉：0.5909，比不改更差

上一节列了两条降方差路线，先试了"把模型采样固定掉"：

```text
+ ai-platform/app/llm.py: llm_temperature() —— 默认 0.1（产品行为不变），可用 LLM_TEMPERATURE 覆盖
+ docker-compose.yml: ai-platform 增加 LLM_TEMPERATURE: ${LLM_TEMPERATURE:-0.1}
  LLM_TEMPERATURE=0 docker compose up -d ai-platform  -> 容器内 env LLM_TEMPERATURE=0

python scripts/e2e/l6_dims.py --dim stability --runs 3 --steps 10
[run 1] ratio=0.2727   [run 2] ratio=1.0   [run 3] ratio=0.5
[FAIL] stability avg_effective_ratio=0.5909 threshold=0.9
log: docs/evidence/l6-stability-20261211-temp0.log
```

**这个结果很反直觉，但讲得通**：temperature=0 让模型**确定性地**重复同一个 next_action，
于是"重复 → 回落"变成每一步都触发，有效步反而更少。三次复测的趋势因此是：

```text
原始（默认 0.1）       0.6667 / 0.8333
回落换真路径（仍是 0.1） 0.80
temperature=0          0.5909   <-- 更差
```

所以：**方案① 证伪**，配置项保留（默认 0.1，不改产品行为），但不再作为 ⑦ 的解法。
剩下只有方案②："把最近 N 个动作整段塞进 prompt + 强制换动作族（而不是换 URL）"，
它的风险是 prompt 变长、token 成本上升（会牵动 ⑧）。

⑦ 结论维持 **FAIL**，且现在有三次不同方案的对照数据，不是"没想办法"。

顺带修了测量卫生：这个后端**没有** `DELETE /api/v1/tasks/{id}`（实测 405，stop 之后仍是 405），
所以 `l6_dims.cleanup()` 不再假装删除成功 —— 改成把 id 写进
`docs/evidence/l6-leftover-tasks.txt`，由收尾按 R6 的 `db-safe-delete` 三步法清理。

"""


def main() -> int:
    text = FINAL.read_text(encoding="utf-8")
    if "四之补 17" not in text:
        anchor = "## 五、已知限制与缺陷全表"
        text = text.replace(anchor, SECTION + anchor, 1)
        FINAL.write_text(text, encoding="utf-8")
        print("final updated")

    state = STATE.read_text(encoding="utf-8")
    if "方案① 证伪" not in state:
        state += ("\n## ⑦ 方案① 证伪（2026-12-11 00:20）\n\n"
                  "- 加了 LLM_TEMPERATURE（默认 0.1，产品不变）；用 0 复测 -> 0.2727/1.0/0.5，avg **0.5909**\n"
                  "  （比默认 0.1 的 0.6667/0.8333 更差）：temperature=0 让模型确定性地重复同一动作。\n"
                  "- 趋势对照：默认 0.1 -> 0.6667/0.8333；回落换真路径 -> 0.80；temperature=0 -> 0.5909。\n"
                  "- ⑦ 仍 FAIL；下一步只剩方案②（最近 N 个动作入 prompt + 强制换动作族），会牵动 ⑧ 成本。\n"
                  "- l6_dims.cleanup() 修正：后端无 DELETE 任务接口（405），改为写 l6-leftover-tasks.txt 交收尾清理。\n")
        STATE.write_text(state, encoding="utf-8")
        print("state updated")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
