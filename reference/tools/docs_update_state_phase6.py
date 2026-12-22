"""One-shot: refresh the Phase 6 block in docs/STATE-MASTER.md (11/15 L5)."""
from __future__ import annotations

import pathlib

NEW = """## Phase 6（L5）— 达标（11/15）

**11 个阶段到 L5**：AUTHZ / LAB-IDOR / LAB-PH / LAB-RL / PH / EXP / TREE / P3B / MCP / PIVOT / PROTO
（signoff：`docs/evidence/signoff/*-l5-*.json`，四关布尔可逐条复核；clean_env 全部是 down -v）。
本轮根因修复：新卷上管理员 `must_change_password=1` → 所有写接口 403 `40301`；新增
`scripts/e2e/_lab_auth.py` 共享 bootstrap（自动改密 + 容器内直连 redis 取验证码），
MCP / PIVOT / PROTO 因此从 BELOW-L5 升到 L5（各自 2 轮 + 负向 + acceptance 全绿）。
仍未达：**BYOK**（clean 后 BYOK-01 红：planning 阶段无 key 不转 waiting_user，与 DEF-01 同源）、
**ROE**（clean 后 ROE-03 红：超范围用例依赖已存在的 engagement，需用例自建）。
TRIVY 未在窗口内跑（已有栈上 4/4 绿）。
"""


def main() -> int:
    path = pathlib.Path("docs/STATE-MASTER.md")
    text = path.read_text(encoding="utf-8")
    start = text.find("## Phase 6（L5）")
    end = text.find("## Phase 7（L6）")
    if start < 0 or end < 0 or end < start:
        print("anchor not found")
        return 1
    path.write_text(text[:start] + NEW + "\n" + text[end:], encoding="utf-8")
    print("state-master phase6 block replaced")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
