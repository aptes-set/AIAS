"""One-shot: PHASE-7 section 2/3 refresh after the destructive dimension passed 3/3."""
from __future__ import annotations

import pathlib

NEW = """## 2. ⑥ 破坏性（3/3 PASS，含一条环境发现）

脚本：`scripts/e2e/l6_gate.py --dim destructive`（真任务 + 三段破坏；判据 = 每次破坏后
steps 不回退、证据不丢、无重复 fingerprint，且破坏后能继续推进）。

```text
task=8f5f0f9b-... target=http://aias-backend:8080/actuator/health
initial progress -> steps=1 evidence=1 dup=0

A) docker kill aias-ai              -> [PASS] steps 1->2  evidence 1->2  dup=0
   note: restart=unless-stopped 没有把容器拉起来（30s 后仍 exited）；手动 start 后 30s 内继续推进
B) network disconnect 30s + connect -> [PASS] steps 2->3  evidence 2->3  dup=0
C) docker restart backend + ai      -> [PASS] steps 3->5  evidence 3->5  dup=0
[PASS] destructive dim cases=3 passed=3
signoff=docs/evidence/signoff/L6-destructive-20261210_153213.json
```

### 2.1 一条环境发现（不是产品缺陷，但要写进限制）

`docker kill` 之后，带 `restart: unless-stopped` 的容器**不会**被自动拉起：aias-ai 30s/60s 仍 `exited`，
用同样策略的 aias-redis 复测也是 `exited`（两个容器都如此）—— 这是这台 docker daemon 的行为，
不是 aias 的配置问题。所以判据按任务书原文"任务从断点继续（steps 不回退、证据不丢）"来判：
容器重新起来后 30s 内任务继续推进即 PASS；"谁来拉起容器"由编排层负责（compose/k8s/外部守护）。

### 2.2 中途被推翻的一次判定（保留过程）

第一版把 A 判成 FAIL（因为"没自动重启"），理由写的是"no auto-restart"；用 aias-redis 复测后
确认是 daemon 行为、且任务书的判据里并不包含"自动重启"，于是改回 PASS + environment_note。
B 的第一版 FAIL 也是假象：那一轮 A 把容器杀掉后没起来，B 是在**容器已停**的状态下测的。

"""


def main() -> int:
    path = pathlib.Path("docs/REPORT-2026-12-10-PHASE-7.md")
    text = path.read_text(encoding="utf-8")
    start = text.find("## 2. ⑥ 破坏性")
    end = text.find("## 3. ⑦ 稳定性")
    if start < 0 or end < 0:
        print("anchors not found")
        return 1
    path.write_text(text[:start] + NEW + text[end:], encoding="utf-8")
    print("phase7 section 2 replaced")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
