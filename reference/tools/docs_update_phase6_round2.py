"""One-shot: replace PHASE-6 section 3 with the BYOK/ROE L5 results + the reverted fix."""
from __future__ import annotations

import pathlib

NEW = """## 3. 第二轮：BYOK / ROE 也升到 L5（并修掉一处错误的“修法”）

```text
python scripts/e2e/l5_gate.py --stages BYOK,ROE
[PASS] clean_env(multi) method=down_-v（四容器 healthy）
BYOK   [run1] 1 passed  60.4s  [run2] 1 passed  80.6s  negative=PASS  -> level=L5
ROE    [run1] 4 passed 169.8s  [run2] 4 passed 168.5s  negative=PASS  -> level=L5
multi summary: L5=2/2
signoff: BYOK-l5-20261210_143334.json / ROE-l5-20261210_143334.json
```

为了让它们在**空栈**上真的能跑，修了三处（都在脚本/自举层，是真 bug）：

1. `_lab_auth`：按登录响应里的 `data.mustChangePassword` 判断（不是等业务接口 403）；
   密码候选改为“缓存 → 原始默认 → 轮转后默认”，**任一失败继续试下一个**
   （之前第一个候选返回 20002 就直接放弃）；宿主侧不再解析服务名 `redis`
   （DNS 卡住，改走 `docker exec`）。
2. `verify_proto` / `verify_roe` / `verify_byok` 接入同一个 bootstrap。
3. BYOK 在**宿主**跑（脚本要用 `docker` 操作 AI 容器），`BACKEND_BASE` 默认
   `http://127.0.0.1:18082` 正好可用（容器内跑会连不上 127.0.0.1:18082）。

### 3.1 一处被推翻的修法（记下来，防止以后再犯）

第一轮为了 BYOK 我把状态机放开成 `PLANNING → WAITING_USER`，**GLOBAL 立刻变红**：

```text
[ERROR] TaskRuntimeP2ContractIntegrationTest.interventionsWriteEventsAndPauseResumeGoThroughStateMachine:132
        Expected BusinessException to be thrown, but nothing was thrown.
```

说明“planning 只能进 running / 等待登录 / 终结”是既有契约。已回滚状态机，把“能不能请用户介入”
交给 worker 的状态推进（脚本里 `warm=running(1 ticks)` 就是这一步）。回滚后
`TaskStateMachineTest` 8/8 + `TaskRuntimeP2ContractIntegrationTest` 5/5 同时绿，BYOK 仍 3 条 PASS
（BYOK-01 的 before=planning → after=waiting_user 成立）。`TaskStateMachineTest` 里留了这个反例的断言
（`planningCannotAskTheUserDirectly`）。

"""


def main() -> int:
    path = pathlib.Path("docs/REPORT-2026-12-10-PHASE-6.md")
    text = path.read_text(encoding="utf-8")
    start = text.find("## 3. 仍未达 L5 的 2 个阶段")
    end = text.find("## 4. 负向用例")
    if start < 0 or end < 0:
        print("anchors not found")
        return 1
    path.write_text(text[:start] + NEW + text[end:], encoding="utf-8")
    print("phase6 section 3 replaced")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
