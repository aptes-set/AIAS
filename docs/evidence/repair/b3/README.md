# B3 · N-39 跨步占位符重启可续 — 证据目录

主题：把每步 observation 的**摘要**写进 `task_context.context.step_history`，`aias-ai`
重启后 `{{stepN.x}}` 仍能解析（任务书 `docs/PROMPT-2026-12-11-REPAIR-ALL.md` §7）。

## 文件

| 文件 | 内容 |
|---|---|
| `pytest-step-history-host.txt` | 宿主 `python -m pytest -q tests/test_step_history.py` → **3 passed in 0.57s**（A3-1） |
| `pytest-step-history-container.txt` | 容器内（aias-ai，Python 3.11.17）同一条命令 → **3 passed in 3.36s** |
| `pytest-full-baseline.txt` | 改动**前**的宿主全量 → **1774 passed, 36 skipped**（A3-5 基线，0 failed） |
| `pytest-full-after-b3.txt` | 改动**后**的宿主全量 → **1777 passed, 36 skipped**（A3-5，+3 = 新增三条单测，skip 不变） |
| `restart-resume.json` | A3-2/A3-3/A3-4 真栈证据：`checks` 11 项全 true |
| `verify-run.txt` | 上面那次真栈验收的运行日志（含 `docker restart aias-ai`） |
| `task-context-before-restart.json` | `SELECT context FROM task_context WHERE task_id=…` 原始输出（重启前，A3-2） |
| `task-context-after-restart.json` | 同上（重启后，第 6/7 步已落盘） |
| `leftover-task.txt` | 收尾：探针任务的 db-safe-delete 三步法清理命令（任务已 stop，未硬删） |

## 复跑命令

```powershell
# A3-1 单测
cd D:\projects\AIAS\ai-platform
python -m pytest -q tests/test_step_history.py

# A3-2 / A3-3 / A3-4 真栈（会暂停 worker、重启 aias-ai、结束后恢复）
cd D:\projects\AIAS
python scripts\e2e\verify_b3_step_history.py

# A3-5 全量
cd D:\projects\AIAS\ai-platform
python -m pytest -q
```

## 实现要点（为什么要按步号铺位）

`app/runtime/placeholder.py` 用 `history[step-1]` 取"第 step 步"。落盘只保留最近 20 条，
窗口可能是 6..25；如果直接把 20 条塞进 list，`{{step1.url}}` 会读到第 6 步的值。
`app/runtime/step_history.py::history_for_placeholders` 因此按**步号**铺位，窗口外的步位
留空表 `{}`：引用它必得 `placeholder_undefined`（A3-4），绝不会给出别的步的错值。
