"""One-shot: PHASE-7 §4.4 refresh — container-name sweep done, B1 stage-level TRIVY passed."""
from __future__ import annotations

import pathlib

PHASE7 = pathlib.Path("docs/REPORT-2026-12-10-PHASE-7.md")
FINAL = pathlib.Path("docs/REPORT-2026-12-10-FINAL.md")
STATE = pathlib.Path("docs/STATE-MASTER.md")

OLD_44_START = "### 4.4 ⑨ 还是没到\"通过\"：两处硬缺口（都量化了）"
OLD_44_END = "### 4.5 顺带记一次 G-04 抖动"

NEW_44 = """### 4.4 容器名 sweep + 阶段级 B1 的一步（TRIVY）

上一轮说"53 个脚本写死容器名"。这轮做了 codemod（`tools/codemod_container_env.py`）：

```text
规则：只替换**整个字符串字面量** "aias-ai" / "aias-mysql" / "aias-engine-tools" / "aias-redis" /
      "aias-backend" -> AIAS_*_CONTAINER 常量（默认值 = 主栈容器名）；URL 里的 hostname 不动。
结果：26 个文件 / 79 处替换；全部文件 ast 语法检查 0 错；已是幂等（第二次跑 0 替换）。
```

替换后主栈回归（container 形态的 5 个 stage 全绿）：

```text
TRIVY 4/4  MCP 5/5  PIVOT 4/4  PROTO 4/4  P3B 15/15
```

阶段级 B1 的第一步（TRIVY 只需要 AI + engine-tools 两个容器，正好都被参数化了）：

```text
$env:AIAS_AI_CONTAINER="aias-ai-2"; $env:AIAS_ENGINE_TOOLS_CONTAINER="aias-engine-tools-2"
$env:AIAS_MYSQL_CONTAINER="aias-db-2"
powershell -File scripts\\acceptance.ps1 -Stage TRIVY
[PASS] TRIVY-01..04  结果: PASS=4 FAIL=0 -> docs/evidence/acceptance/TRIVY-20261210_173808.json
```

**这条证据的可信度是单独验证过的**（否则"在 B1 上跑绿"可能只是打到了主栈）：
把 env 指向一个不存在的容器再跑同一个 stage →

```text
$env:AIAS_AI_CONTAINER="aias-ai-NOPE"
powershell -File scripts\\acceptance.ps1 -Stage TRIVY
结果: PASS=0 FAIL=4 -> docs/evidence/acceptance/TRIVY-20261210_173929.json
```

说明这些脚本确实按 env 选容器；所以 `aias-ai-2` 那次是真打到 B1。

### 4.5 ⑨ 仍然 FAIL：剩下的硬缺口（重新量化）

```text
① matrix 里还有写死的容器名：MCP-01..05 / PIVOT-01..04 / PROTO-01..04 的 command 是
   `docker exec ... aias-ai python scripts/e2e/verify_*.py`（matrix 是静态字符串，不走 env）。
   要让这些 stage 也能在 B1 上跑，得给 matrix 加一个"容器名占位符"或改成 wrapper 脚本
   （G-07 已经这么做了，可以照抄）。
② 仍有 URL 里的 hostname 写死（"http://aias-backend:8080" 之类）——那是**目标地址**，
   跨环境时应当由 task.target / env 决定，不是这轮能一次扫完的。
③ B2 没跑：ai-platform/Dockerfile 没有 PYTHON_VERSION ARG（FROM python:3.11-slim 写死），
   env-b2.yml 的 build-arg 是空操作；本机没有 python:3.12-slim 且 registry 拉不动。
```

判定：⑨ 仍记 **FAIL**（任务书口径 = B1+B2 两套都过 L5 四关）。但相比上一轮，B1 已经从
"GLOBAL 9/9" 推进到"**至少一个 L5 阶段在 B1 上真跑绿**"，并且这条证据经过了反向验证。

"""


def main() -> int:
    p7 = PHASE7.read_text(encoding="utf-8")
    start = p7.find(OLD_44_START)
    end = p7.find(OLD_44_END)
    if start < 0 or end < 0:
        print("phase7 anchors missing")
        return 1
    p7 = p7[:start] + NEW_44 + p7[end:]
    PHASE7.write_text(p7, encoding="utf-8")

    text = FINAL.read_text(encoding="utf-8")
    repl = [
        (
            "⑨ **B1 过 GLOBAL 9/9**（G-06/G-07 已参数化，证据里能看到 aias-db-2 / aias-ai-2），"
            "但阶段级 B1（14 个 L5 的 verify_* 里还有 53 个脚本写死容器名）与 B2（Dockerfile 无 PYTHON_VERSION ARG）未完成 → ⑨ 记 FAIL。",
            "⑨ **B1 过 GLOBAL 9/9** + **TRIVY 阶段在 B1 上 4/4**（容器名 codemod 26 文件 79 处，"
            "并用\"指向不存在容器必须失败\"反向验证过）；未完成：matrix 里 MCP/PIVOT/PROTO 的 command 仍写死 aias-ai、"
            "URL hostname 写死、B2（Dockerfile 无 PYTHON_VERSION ARG 且无 3.12 镜像）→ ⑨ 记 FAIL。",
        ),
        (
            "3. **L6 ⑨ 跨环境**：B1 已过 GLOBAL 9/9；剩下①把 53 个 verify_* 的容器名参数化（阶段级 B1）\n   ②给 ai-platform/Dockerfile 加 `PYTHON_VERSION` ARG 并离线导入 python:3.12-slim 才能做 B2。",
            "3. **L6 ⑨ 跨环境**：B1 已过 GLOBAL 9/9 + TRIVY 阶段 4/4；剩下①给 matrix 的 MCP/PIVOT/PROTO\n   加容器名 wrapper（照抄 G-07）②URL hostname 参数化 ③Dockerfile 加 `PYTHON_VERSION` ARG 才能做 B2。",
        ),
    ]
    applied, missing = 0, []
    for old, new in repl:
        if old in text:
            text = text.replace(old, new, 1)
            applied += 1
        else:
            missing.append(old[:40])
    FINAL.write_text(text, encoding="utf-8")

    state = STATE.read_text(encoding="utf-8")
    old_line = "- ⑨ 跨环境：**B1 过 GLOBAL 9/9**"
    idx = state.find(old_line)
    if idx >= 0:
        end = state.find("\n", state.find("→ ⑨ 记 FAIL。", idx))
        new_line = (
            "- ⑨ 跨环境：**B1 过 GLOBAL 9/9 + TRIVY 阶段 4/4**（容器名 codemod：26 文件/79 处；\n"
            "  用 `AIAS_AI_CONTAINER=aias-ai-NOPE` 反向验证过 TRIVY PASS=0 FAIL=4，证明 env 真生效）。\n"
            "  未完成：matrix 里 MCP/PIVOT/PROTO 仍写死 `aias-ai`、URL hostname 写死、B2（Dockerfile 无\n"
            "  PYTHON_VERSION ARG + 无 3.12 镜像）→ ⑨ 记 FAIL。"
        )
        state = state[:idx] + new_line + state[end:]
        STATE.write_text(state, encoding="utf-8")
    print(f"final applied={applied} missing={missing}")
    return 0 if not missing else 1


if __name__ == "__main__":
    raise SystemExit(main())
