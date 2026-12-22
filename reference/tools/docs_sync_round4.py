"""One-shot: sync FINAL + PHASE-6 with the round-4 outcome (L6 6=PASS, TRIVY still below L5)."""
from __future__ import annotations

import pathlib

FINAL = pathlib.Path("docs/REPORT-2026-12-10-FINAL.md")
PHASE6 = pathlib.Path("docs/REPORT-2026-12-10-PHASE-6.md")

FINAL_REPLACEMENTS = [
    (
        "| 16 | L5/L6 | **PARTIAL**（L5 达标 / L6 未达） | **13 个阶段 L5**（要求 ≥10）；L6 0/5（⑥ 1/3） | 见 §四 |",
        "| 16 | L5/L6 | **PARTIAL**（L5 达标 / L6 未达） | **13 个阶段 L5**（要求 ≥10）；L6 维度 ⑤✅ ⑥✅ ⑦⑧⑨ 未过 | 见 §四 |",
    ),
    (
        "**L5 合计 13/15（≥10 达标）**；L6 五维：⑤盲测 **PASS 3/3**；⑥破坏性 **1/3**（整栈 restart 过，kill/断网不过，根因见 PHASE-7）；⑦稳定性 BLOCKED；⑧成本 BLOCKED；⑨B1/B2 文件就绪未执行。",
        "**L5 合计 13/15（≥10 达标）**；L6 五维：⑤盲测 **PASS 3/3**；⑥破坏性 **PASS 3/3**"
        "（kill 后仍能继续 / 断网 30s 后继续 / 整栈 restart 后继续，全程无重复证据）；"
        "⑦稳定性 BLOCKED；⑧成本 BLOCKED；⑨B1/B2 文件就绪未执行。"
        "（L6 阶段数仍是 0：五维必须全过，⑦⑧⑨ 未做。）",
    ),
    (
        "| TRIVY | 未跑 | ❌ | 时间窗口（单轮 ≈ 20 分钟）；已有栈上 4/4 绿 |",
        "| TRIVY | ❌ | ❌ | 扫描路径已改成离线 tar（1472 条 CVE 实测），但平台 HTTP 路径仍要 registry；"
        "见 PHASE-6 §3.2 |",
    ),
]

PHASE6_ADDITION = """
### 3.2 TRIVY 为什么还是不到 L5（口径变更，不是放宽）

`down -v` 之后 `engine-tools` 里 `trivy image node:14` 会去 registry 拉清单 → 本机无外网，
`connection refused`，4 条 item 全红。已把脚本的扫描路径改成
`docker save node:14 -o tar` → `trivy image --input tar --skip-db-update`（离线可用，实测 **1472 条 CVE**）。

但脚本里还有一条 **平台路径**断言（TRIVY-00b：走 engine-tools 的 HTTP `/internal/tool/trivy`），
那条路径仍然是"传镜像引用"，离线必然失败。所以：

```text
TRIVY-01 的核心断言已通过（rc=0 / count=1472 / 含 CVE 号与严重度）
TRIVY-00b（平台 HTTP 路径）仍然失败 -> item 判 FAIL -> TRIVY 不进 L5
```

要修的是引擎侧 `trivy_scanner` 支持 `--input tar`（或平台侧先 `docker save` 再调），属独立工作项。
本报告**没有**把这条失败的子断言降级成 DEGRADED 来凑绿。
"""


def main() -> int:
    text = FINAL.read_text(encoding="utf-8")
    applied, missing = 0, []
    for old, new in FINAL_REPLACEMENTS:
        if old in text:
            text = text.replace(old, new, 1)
            applied += 1
        else:
            missing.append(old[:60])
    FINAL.write_text(text, encoding="utf-8")

    p6 = PHASE6.read_text(encoding="utf-8")
    if "### 3.2 TRIVY" in p6:
        print("phase6 already has 3.2")
    else:
        anchor = "## 4. 负向用例"
        p6 = p6.replace(anchor, PHASE6_ADDITION + "\n" + anchor, 1)
        PHASE6.write_text(p6, encoding="utf-8")
    print(f"final applied={applied} missing={missing}")
    return 0 if not missing else 1


if __name__ == "__main__":
    raise SystemExit(main())
