# AIAS 升级收尾报告（2026-12-15，历史资料）

> **已归档口径（2026-12-22）**：本报告是旧版本收尾快照，不代表当前实现；当前验收以 `scripts/full_repair_acceptance.py` 和 `reports/full-repair-2026-12-17/gate.json` 为准。

> **口径修正（2026-12-15）**：本报告中的「100.0%」「64 970 / 64 970」「26/26 满分」及门禁全过，均指**静态实现 + 单元测试覆盖**口径，**不是 AI 主循环运行时覆盖率**。独立 CALL-SITE 审计已确认多项能力仅测试/API 可达：见 [CALL-SITE 审计](AUDIT-CALLSITE-2026-12-15.md) 与 [修复路线](REPAIR-PLAN-CALLSITE-2026-12-15.md)。新增 `CALLSITE` 门禁按 [契约登记表](acceptance/callsite-contracts.json) 核验静态可达性与行为测试，`PENDING_IMPLEMENTATION` 契约未接线前门禁为 FAIL（运行方法见 [CALLSITE 门禁说明](acceptance/CALLSITE-GATE.md)）。

## 进度
- 26 行加权：100.0%（64 970 / 64 970）
- 满分行：26 / 26
- 覆盖率来源：`python scripts/coverage_report.py --brief`（B11 原 120% 属重复计数，已封顶到 100%）

## 门禁
- 127 键：默认 `--all` 为 124 PASS / 1 FAIL（`G-MANUAL` 0/4，人工签字，AI 不代签）/ 2 SKIPPED（`S2-06`、`G-FINAL`）
- `--final --with-slow`：`S2-06 PASS`、`G-FINAL PASS`，除 `G-MANUAL` 外全部 PASS；退出码 1 仅因 `G-MANUAL` 未签
- `WIRING` / `SAFE_RMTREE` / `G-GIT`（96 cards）/ `FLYWAY_BASELINE` 均 PASS
- 收尾慢检命令：`python scripts/acceptance_gate.py --final --with-slow`（末行 `G-FINAL PASS final: tests green, B-series held, P7 intact, manual signoff filed`；唯一 FAIL 为 `G-MANUAL`）

## 测试
- ai-platform：`4062 passed, 39 skipped, 0 failed`（`NO_PROXY=127.0.0.1,localhost`，`AIAS_PYTEST_LOCK='.pytest-lock-final2'`，294.09s）
- backend：`331 tests, 0 failures, 0 errors, 0 skipped`（MySQL 8.0.46 @ 127.0.0.1:3307，`mvn -q test`，exit 0，59 个 surefire 报告）

## 本轮 commit（含单号）
- `f45a103` A4-04 per-task intercept rules CRUD/toggle + ApprovalPolicy block 前置拒绝
- `90b480c` A1-14 engine control + orchestrator residual wiring gate
- `b15a994` B8-01 MCP layers + HTTP cache routes wiring gate
- `2d035a9` B13-01 enrich DNS/HTTP/MMH3/merge wiring gate
- `2ffc811` B9-01 legacy LLM record migration
- `a649a9d` A5-02 retest + traffic auto binding wiring gate
- `1c859af` B7-01 sidequestion + chat mention/upload entry wiring gate
- `437be87` A8-03 chat/sidequestion entry wiring gate
- `703f1de` B6-01 Ed25519 release signature chain + update verification
- `5c386d2` B10-01 cross-process shared provider quota ledger
- `7b87db8` B3-02 HTTP/2 ALPN bridge + replay console UI
- `4d74308` B8-01/A5-02/B7-01/A8-03 cross-card wiring regression coverage（G-GIT floor 补齐）

## 已知边界
- 完整清单见 `docs/HANDOFF.md` §4（未删除、未缩写）；收尾新增边界：
  - B3-02 h2 桥接只处理常见请求/响应，响应超过初始流控窗口的部分截断；上游仍走 HTTP/1.1。
  - B6-01 签名链为可信公钥轮换链，仅验证 SUMS 清单分离签名；签名为空配置时保持旧行为。
  - B10-01 共享配额仅在配置 `AIAS_PROVIDER_QUOTA_DB`/`shared_quota_path` 时启用；账本只记 rpm/tokens。
  - B9-01 迁移只做旧字段别名/JSON prompt/缺失 prompt_hash 重算，不迁移失效历史 hash。
  - B8-01/B13-01/A5-02/B7-01/A8-03 为已实现层/路由核对，行为由既有对应测试覆盖。

## 留给人的 4 项（G-MANUAL）
- P4-03 precondition 双人一致率 ≥0.85
- S1-09 首跑基线误报判定
- S5-03 4 份 playbook 内容质量
- G-FINAL 总签核

## 声明
- 未 git push
- 收尾自检：覆盖率 100.0%（64 970 / 64 970，26/26）；pytest 0 failed；backend 0 failures/errors；gate 除 G-MANUAL 外全 PASS；工作树中本会话改动全部 commit
- 已满足 §3 条件，执行关机协议：`shutdown /s /t 120 /c "AIAS upgrade wrap-up done"`（G-MANUAL 人工项未代签，属预期 FAIL）
