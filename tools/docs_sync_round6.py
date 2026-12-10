"""One-shot: TRIVY closed -> L5 14/15 (PHASE-6 + FINAL + STATE-MASTER sync)."""
from __future__ import annotations

import pathlib

PHASE6 = pathlib.Path("docs/REPORT-2026-12-10-PHASE-6.md")
FINAL = pathlib.Path("docs/REPORT-2026-12-10-FINAL.md")
STATE = pathlib.Path("docs/STATE-MASTER.md")

PHASE6_HEAD_OLD = """达到 L5：13 个阶段  ✅（要求 ≥10）
  AUTHZ, LAB-IDOR, LAB-PH, LAB-RL, PH, EXP, TREE, P3B, MCP, PIVOT, PROTO, BYOK, ROE
未达 L5：0 个（TRIVY 未在窗口内跑，见下）"""
PHASE6_HEAD_NEW = """达到 L5：14 个阶段  ✅（要求 ≥10）
  AUTHZ, LAB-IDOR, LAB-PH, LAB-RL, PH, EXP, TREE, P3B, MCP, PIVOT, PROTO, BYOK, ROE, TRIVY
未达 L5：0 个（其余 17 个历史阶段本轮没有逐个 down -v）"""

PHASE6_32_OLD_ANCHOR = "### 3.2 TRIVY 为什么还是不到 L5（口径变更，不是放宽）"
PHASE6_32_NEW = """### 3.2 TRIVY 已关闭（引擎侧支持 `--input` 之后）

第一版失败的真因是：`engine-tools` 容器**没有 docker socket**，`trivy image node:14` 会去 registry
拉 manifest，本机无外网时 `connection refused`。三步修完：

1. 引擎侧 `engine/core/vuln_engine/trivy_scanner.py` 支持三种输入：tar 文件 →
   `trivy image --input <tar>`；`docker-archive:<path>` 前缀；其余仍按镜像引用。
   文件不存在时**明确报错**，不静默退化成 registry 拉取。
2. 脚本侧 `verify_trivy_db.py`：宿主先 `docker save` → 放进 engine-tools → 通过
   `-e TRIVY_PLATFORM_TAR` 把路径传给容器内阶段（容器里没有 docker CLI，不能在容器内 save）。
3. 平台路径（TRIVY-00b）与过期路径（TRIVY-03）都改成传 tar，不再用镜像引用。

```text
powershell -File scripts\\acceptance.ps1 -Stage TRIVY
[PASS] TRIVY-01 镜像扫描用内置离线库返回真 CVE（含编号与严重度）
[PASS] TRIVY-02 负向：库缺失必须 tool_degraded + 给出 download-db-only 提示，不许报 0 漏洞
[PASS] TRIVY-03 库过期（>7 天）仍出结果但带 db_age_days + warning
[PASS] TRIVY-04 跑完还原库状态且复扫仍有 CVE
结果: PASS=4 FAIL=0 -> docs/evidence/acceptance/TRIVY-20261210_164323.json

python scripts/e2e/l5_gate.py --stage TRIVY
[PASS] clean_env method=down_-v
[run 1] 4 passed 60.6s   [run 2] 4 passed 40.1s
[PASS] negative trivy must degrade instead of reporting zero vulns when the DB is missing
level=L5 signoff=docs/evidence/signoff/TRIVY-l5-20261210_164402.json
```

TRIVY-00b 的平台路径实测：`{"count": 1472, "cve_count": 1468, "target": "docker-archive:/tmp/node_14.tar"}`。

**下面是第一版的失败记录（保留，说明这轮不是"改判据"而是"补能力"）**：

"""

FINAL_REPLACEMENTS = [
    (
        "| TRIVY | ❌ | ❌ | 扫描路径已改成离线 tar（1472 条 CVE 实测），但平台 HTTP 路径仍要 registry；见 PHASE-6 §3.2 |",
        "| TRIVY | ✅ | — | 引擎侧支持 `--input tar` 后 4/4 全绿，L5 signoff `TRIVY-l5-20261210_164402.json` |",
    ),
    (
        "| 16 | L5/L6 | **PARTIAL**（L5 达标 / L6 差 ⑨） | **13 个阶段 L5**（要求 ≥10）；L6 维度 ⑤✅⑥✅⑦✅⑧✅，⑨ 未做 | 见 §四 |",
        "| 16 | L5/L6 | **PARTIAL**（L5 达标 / L6 差 ⑨） | **14 个阶段 L5**（要求 ≥10）；L6 维度 ⑤✅⑥✅⑦✅⑧✅，⑨ 未做 | 见 §四 |",
    ),
    (
        "**L5 合计 13/15（≥10 达标）**",
        "**L5 合计 14/15（≥10 达标）**",
    ),
    (
        "1. **L5：13/15 达标，剩 TRIVY + 17 个历史阶段未跑**：TRIVY 是时间窗口（单轮约 20 分钟），\n   其余 17 个历史阶段未逐个 down -v。",
        "1. **L5：14/15 达标，只剩 17 个历史阶段未跑**（它们需要逐个 `down -v`；TRIVY 已在本轮关闭）。",
    ),
]

STATE_PHASE6 = """## Phase 6（L5）— 达标（14/15）

**14 个阶段到 L5**：AUTHZ / LAB-IDOR / LAB-PH / LAB-RL / PH / EXP / TREE / P3B / MCP / PIVOT / PROTO /
BYOK / ROE / TRIVY（signoff：`docs/evidence/signoff/*-l5-*.json`；clean_env 全部是 `down -v`）。

- 空栈根因 1：新卷管理员 `must_change_password=1` → 写接口 403 `40301`；
  修法 `scripts/e2e/_lab_auth.py`（按 `data.mustChangePassword` 判断、密码三候选、容器/宿主两套 redis 取码）。
- 空栈根因 2：BYOK 必须在宿主跑（脚本要 `docker` 操作 AI 容器），`BACKEND_BASE` 用 `127.0.0.1:18082`。
- TRIVY：引擎侧 `trivy_scanner.scan_image` 支持 `--input tar` / `docker-archive:` 前缀后，
  宿主 `docker save` → 传 `TRIVY_PLATFORM_TAR` 给容器内阶段 → 平台路径也走 tar，4/4 全绿。
- 被推翻的修法：把 `PLANNING → WAITING_USER` 加进状态机会让 `TaskRuntimeP2ContractIntegrationTest` 变红
  （既有契约）。已回滚，改由 worker 先 `planning→running`。
- 未跑：其余 17 个历史阶段没有逐个 down -v。
"""


def main() -> int:
    p6 = PHASE6.read_text(encoding="utf-8")
    if PHASE6_HEAD_OLD in p6:
        p6 = p6.replace(PHASE6_HEAD_OLD, PHASE6_HEAD_NEW, 1)
    if PHASE6_32_OLD_ANCHOR in p6:
        p6 = p6.replace(PHASE6_32_OLD_ANCHOR, PHASE6_32_NEW, 1)
    PHASE6.write_text(p6, encoding="utf-8")

    text = FINAL.read_text(encoding="utf-8")
    applied, missing = 0, []
    for old, new in FINAL_REPLACEMENTS:
        if old in text:
            text = text.replace(old, new, 1)
            applied += 1
        else:
            missing.append(old[:50])
    FINAL.write_text(text, encoding="utf-8")

    state = STATE.read_text(encoding="utf-8")
    s6 = state.find("## Phase 6（L5）")
    s7 = state.find("## Phase 7（L6）")
    if s6 > 0 and s7 > s6:
        state = state[:s6] + STATE_PHASE6 + "\n" + state[s7:]
        STATE.write_text(state, encoding="utf-8")
    print(f"final applied={applied} missing={missing}")
    return 0 if not missing else 1


if __name__ == "__main__":
    raise SystemExit(main())
