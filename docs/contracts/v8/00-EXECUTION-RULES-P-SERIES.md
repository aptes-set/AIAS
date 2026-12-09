# P 系列剩余阶段执行规则（2026-12-09，lead + 子写者共用）

> 本文件是本次“一口气做完 P 系列”的**执行口径**。所有子写者开工前必读；与 docs/00-RULES.md 冲突时以 00-RULES.md 为准。

## 0. 一句话

交付由**证据**决定：`scripts/acceptance.ps1 -Stage <X>` 与 `-Stage GLOBAL` 全 PASS 才算完成。
自述“已完成”、截图、口头结论一律不算数。

## 1. 硬约束（H1/H2/H3）

```text
H1  L3/L4 条目必须是产品路径证据（走工具 / 走 API / 走真栈脚本），
    禁止 docker exec <bin> --version、printenv、ls、cat 这类“东西在不在”的检查。
H2  每个 L3+ 阶段至少一条负向用例（该拒的必须拒），标题里必须含“负向”二字。
H3  每阶段收口必须跑代码自检 G-07（scripts/e2e/audit_code_selfcheck.py）。
    自检 FAIL 只能修，不许记 BLOCKED。
```

## 2. 文件所有权（防写域重叠）

| 范围 | 唯一写者 |
|---|---|
| `docs/acceptance/matrix.json` | **仅 lead**（子写者写 fragment，见 §4） |
| `docs/00-PLAN.md` / `docs/00-CURRENT-STATE.md` / `docs/00-DEFECTS.md` | **仅 lead** |
| `docs/REPORT-*` | 仅 lead |
| `docs/evidence/acceptance/*` | acceptance.ps1 自动写；子写者只写自己阶段的 `docs/evidence/<STAGE>/` |
| `backend/**` | 分配到的子写者或 lead（同一时间只允许一个人改） |
| `ai-platform/**` | 分配到的子写者或 lead（按 app 子目录切分） |
| `frontend/**` | 分配到的子写者 |
| `scripts/e2e/**` | 各自新建自己的文件，禁止改别人的 |
| `labs/**` | lead（P12-B/P7 靶场） |

**禁止**：子写者执行 `git commit` / `git push`（lead 统一提交，避免冲突）。
**禁止**：子写者改 `docs/00-*.md`、`docs/acceptance/matrix.json`、`docs/contracts/v8/0*-*.md`（除自己阶段的契约文件）。

## 3. 编码与脚本约束

```text
- scripts/*.ps1 含中文必须 UTF-8 with BOM（否则 Windows PowerShell 5.1 读成 GBK 乱码）。
- scripts/e2e/*.py 运行时设 PYTHONIOENCODING=utf-8；输出只用 ASCII 片段做 expect.contains
  （中文 check 名在 PS 5.1 控制台会变 mojibake，导致 -notmatch 假失败）。
- matrix 的 command 不要嵌套双引号；复杂命令写成 scripts/e2e 脚本再调用。
- Maven 走 scripts/with-mvn-lock.ps1。
- 后端/AI/engine 改完必须重建镜像/重启容器后再验；ai 容器的 app/scripts/tests 是 bind mount，
  改 Python 只需 docker restart aias-ai；改 Java 需 mvn package + docker compose build backend。
```

## 4. 子写者交付格式（每个阶段）

1. `docs/contracts/v8/P<N>-CONTRACT.md`（先写契约，再写码；沿用 P5-P6-P12A-CONTRACT 的写法）。
2. 代码 + 单测（负向必须覆盖“该拒的会拒”）。
3. `scripts/e2e/verify_p<N>_*.py`（可 `--only <ID>` 单跑；自己造的数据自己清理）。
4. 矩阵 fragment：`docs/acceptance/_fragments/<STAGE>.json`，格式如下（lead 负责合并进 matrix.json）：

```json
{
  "stage": "P12B",
  "items": [
    {"id": "P12B-01", "title": "...", "level": "L4", "kind": "cmd", "cwd": ".",
     "command": "docker exec -w /app -e PYTHONPATH=/app -e ALLOW_INTERNAL_TARGETS=1 aias-ai python scripts/e2e/verify_p12b_lab.py --only P12B-01",
     "expect": {"exit": 0, "contains": ["[PASS] P12B-01", "FAIL=0"]}}
  ]
}
```

5. 自测结论：把 `python scripts/e2e/verify_p<N>_*.py ...` 的**原始输出尾部**贴进最终答复，
   并说明哪一条是负向、负向为什么“正确失败”。
6. 不要宣布阶段完成；由 lead 跑 `acceptance.ps1` 判定。

## 5. 验收环境注意事项

```text
- 验收期 runtime worker 会被 acceptance.ps1 暂停（touch /tmp/runtime.pause）。
  子写者自己跑会造任务的 e2e 时，先 docker exec aias-ai touch /tmp/runtime.pause，跑完 rm -f。
- 主库必须无残留（G-06 task=0 / scan_task=0 / vulnerability=0）。造的记录自己删。
- 靶场只在 sentinel-net / 本地使用；禁止把靶场端口暴露公网；flag 每次启动随机。
- 不碰资产模块（asset / asset_group / 资产页）的既有行为。
- 不改 Apple 视觉语言（token 见 docs/FRONTEND-APPLE-REDESIGN.md）。
```

## 6. 阶段失败处理

```text
同一项连续失败 3 次 → 记 BLOCKED（写清卡在哪、下一步怎么继续），跳过并继续后续阶段；
最后统一列进 docs/REPORT-<date>-P-SERIES.md。G-07 代码自检 FAIL 不适用此条（只能修）。
```
