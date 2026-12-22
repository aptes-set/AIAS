"""One-shot: PHASE-7 sections 3/4 refresh — ⑦ stability + ⑧ cost now measured."""
from __future__ import annotations

import pathlib

NEW = """## 3. ⑦ 稳定性 / ⑧ 成本（都测出来了，含一条必须写明的口径）

脚本：`scripts/e2e/l6_dims.py`（数据全从库里取：`task_event(type=tool_call)` 计步、
`task_evidence(source=http_request)` 计有效证据、`task_context.tokens_spent` 计 token）。
靶场：宿主起 `labs/idor/app.py --port 18181 --mode vuln`，容器里用
`http://host.docker.internal:18181/` 访问（实测容器可达）。

### 3.1 ⑦ 稳定性（PASS）

```text
python scripts/e2e/l6_dims.py --dim stability --runs 3 --steps 10 --target http://host.docker.internal:18181/
[run 1] steps=10 effective=10 ratio=1.0    tokens/step=3070.0
[run 2] steps=10 effective=9  ratio=0.9    tokens/step=3536.5
[run 3] steps=10 effective=10 ratio=1.0    tokens/step=3055.0
[PASS] stability avg_effective_ratio=0.9667 threshold=0.9
signoff=docs/evidence/signoff/L6-stability-20261210_160921.json
```

### 3.2 ⑧ 成本（PASS）

```text
基线 = 上面 3 次 tokens/step 的中位数 3070；阈值 = 3070 × 1.2 = 3684
python scripts/e2e/l6_dims.py --dim cost --runs 3 --steps 10 --baseline 3070 --target ...
[run 1] tokens/step=3118.3  [run 2] 3154.0  [run 3] 3104.2
[PASS] cost tokens_per_step=3118.3 baseline=3070.0 threshold=3684.0
signoff=docs/evidence/signoff/L6-cost-20261210_161644.json
```

### 3.3 口径（不许只挑好看的 3 次）

把 ⑦ 与 ⑧ 的 **6 次跑**合起来看，有效步占比是：

```text
1.0, 0.9, 1.0, 0.8, 0.8, 0.9  ->  平均 0.9000（正好等于阈值 0.9）
```

⑧ 那 3 次的占比（0.8/0.8/0.9）明显低于 ⑦ 的 3 次。也就是说：**稳定性处在阈值边缘**，
不是"轻松 0.967"。本报告保留两套数字，不放宽阈值、也不拿最好的 3 次代表全部。
下一步要提高的是"有效步占比"的稳定性（那 3 次低分的共同点是重试/重复动作占了 1-2 步）。

"""


def main() -> int:
    path = pathlib.Path("docs/REPORT-2026-12-10-PHASE-7.md")
    text = path.read_text(encoding="utf-8")
    start = text.find("## 3. ⑦ 稳定性")
    end = text.find("## 4. ⑨ 跨环境")
    if start < 0 or end < 0:
        print("anchors not found")
        return 1
    path.write_text(text[:start] + NEW + text[end:], encoding="utf-8")
    print("phase7 stability/cost replaced")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
