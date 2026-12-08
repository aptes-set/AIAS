# AIAS 8.0 P5–P11 交接与实施总文档

- 日期：2026-12-08（P2/P3/P4 + AUTH 收口后重写）
- 目的：让新会话/新工程师在不依赖历史上下文的情况下继续 P5–P11
- 硬规则：**[00-RULES.md](00-RULES.md)**（P 系列唯一主线、禁止双控制面、禁止旧残留）
- 当前状态：[00-CURRENT-STATE.md](00-CURRENT-STATE.md)
- CP 已封存：[CP任务计划现状总结.md](CP任务计划现状总结.md)

---

## 1. 当前真实基线（2026-12-08 23:2x 实测）

```text
P2/P3/P4 + P2-07 AUTH-CAPTCHA : 已按验收文档收口（PASS）
P0-1/P0-2/P0-3/P0-4           : 已修复并实测（见 P0-DEPLOY-CONTRACT-2026-12-08.md）
Backend   : 243 tests, 0 failed（测试库 aias_test，Flyway 自动建表）
Engine    : 293 tests, 0 failed
AI 本轮相关: 141 passed（runtime 契约 63 + auth 78）
AI 全量    : 1554 passed / 27 failed / 33 skipped（27 failed 全是旧路由测试，归 P10）
Frontend  : 31 tests / 7 files；npm run build 通过
真实栈 E2E : 54/54（scripts/e2e/verify_stack.py）
空 volume  : 16/16（scripts/verify-fresh-deploy.ps1：Flyway V1..V25 + admin 自举 + 404 契约）
Docker    : 10 个服务 healthy（含 engine-tools）；AUTH 模式 A/B 均已实机验证
主库      : task=0（无测试残留）；admin + e2e_runner 两个本地账号
```

不要把这些误读成：

```text
P5–P11 已完成
CP 已完成
AI 全量全绿
```

---

## 2. P5–P11 范围与入口文档

| 阶段 | 主题 | 验收文档 | 当前状态 |
|---|---|---|---|
| P5 | 报告 / PoC / RunPolicy / ProgressLedger / five_lens | [P5-REPORT-POC-DEFINITION-OF-DONE.md](P5-REPORT-POC-DEFINITION-OF-DONE.md) + [contracts/v8/06-REPORT-POC.md](contracts/v8/06-REPORT-POC.md) | 未开始（P2 已有 incomplete report + TaskReportWriter） |
| P6 | OOB（DNS/HTTP callback、oob_probe/oob_poll） | [P6-OOB-DEFINITION-OF-DONE.md](P6-OOB-DEFINITION-OF-DONE.md) + [contracts/v8/07-OOB-AUTH-SCOPE.md](contracts/v8/07-OOB-AUTH-SCOPE.md) | 未开始 |
| P7 | 认证 / 内网 / pivot / 资产图 | [P7-AUTH-INTERNAL-DEFINITION-OF-DONE.md](P7-AUTH-INTERNAL-DEFINITION-OF-DONE.md) | AUTH 部分已完成（P2-07）；pivot/内网图未开始 |
| P8 | RAG 可信度（trust/ttl/conflict/acl） | [P8-RAG-DEFINITION-OF-DONE.md](P8-RAG-DEFINITION-OF-DONE.md) | 未开始（Qdrant/knowledge 基础已有） |
| P9 | 前端正式收口（页面清单/交互/视觉） | [P9-FRONTEND-DEFINITION-OF-DONE.md](P9-FRONTEND-DEFINITION-OF-DONE.md) | 大部分已提前完成；未正式收口 |
| P10 | 旧代码/旧表/旧品牌清理 | [P10-CLEANUP-DEFINITION-OF-DONE.md](P10-CLEANUP-DEFINITION-OF-DONE.md) | 未开始（破坏性，最后做） |
| P11 | 全量测试 / 验收 / 门禁 | [P11-TEST-DEFINITION-OF-DONE.md](P11-TEST-DEFINITION-OF-DONE.md) | 未开始（基线见 §1） |

建议顺序：**P5 → P6 → P7 → P8 → P9 → P10 → P11**（P10 必须在功能稳定后）。

---

## 3. P 系列工作约束（摘要，全文见 00-RULES）

```text
1. 只走 backend /api/v1/tasks/** + ai /api/v1/runtime/**。
2. 不恢复 /api/v1/agent/*、/api/ai/orchestrator/*、/api/ai/pentest/*。
3. 不 import app/agents 旧栈；不调 AgentProxyService。
4. 新功能必须带：状态/事件写 task_event、树/证据写 task_tree/task_evidence、测试、真实链路验证。
5. 每次收口查四项：无旧路由、无旧前端调用、无旧测试红、无旧文档“现行”表述。
```

---

## 4. 现有可复用资产（不要重复造）

```text
后端
  TaskRuntimeController / TaskRuntimeServiceImpl      任务状态机/事件/报告/干预/时间线
  TaskTreeService                                     树/假设/attempt/evidence/finding/攻击链
  AuthLoginController / AuthLabService / AuthLab*     AUTH 全链路（Adapter 多步骤/证据/事件）
  BrowserHandoffController / BrowserHelperClient      模式 A / B
  FlywayConfig + V18–V23                              迁移（注意 §5 P0-1）
AI
  app/runtime/**                                      Reasoner / ToolRouter / Executor / tree / worker
  app/auth/**                                         Adapter v2 / 多步骤 / 会话 / 脱敏
  app/agent/executor.py + tools.py                    97 工具与执行器
  app/cve/**                                          CVE/CPE/KEV/EPSS（41.6 万 CVE）
  engine/core/protocols/**                            9 协议探测 + 弱口令（见 §5 P1）
前端
  views/TasksView / TaskDetailView / AiScanView        任务闭环
  components/DecisionBoard / AttackChainView / AuthPanel / EvidenceDrawer
  utils/taskStream.js                                  SSE 断线续传
  api/tasks.js                                         新契约唯一入口
脚本
  scripts/e2e/verify_stack.py                          真实栈逐项验收
  scripts/e2e/capture_ui.py                            界面/浏览器证据截图
  scripts/with-mvn-lock.ps1                            Maven 串行锁
```

---

## 5. 已知缺陷 / 必须先处理的坑

缺陷台账（以代码 + 运行态为准）：[00-DEFECTS.md](00-DEFECTS.md)；
P0 证据：[P0-DEPLOY-CONTRACT-2026-12-08.md](P0-DEPLOY-CONTRACT-2026-12-08.md)。

```text
[已修复 2026-12-08] P0-1 空 volume 部署：删 mysql/init.sql，schema 唯一来源改为 backend Flyway，
      admin 由 AdminAccountInitializer 在 Flyway 之后自举；验收 16/16。
[已修复 2026-12-08] P0-2 已删 API → HTTP 404 + code 40400（方法不支持 405 + 40500），带 details.path。
[已修复 2026-12-08] P0-3 engine-tools 并入默认 docker-compose.yml（含 healthcheck），三个部署脚本都覆盖。
[已修复 2026-12-08] P0-4 删除破坏性 init.sql / 90-admin-user.sh，并删除第二条迁移路径
      scripts/apply-migrations.ps1 与失效的 check-schema-parity.ps1。

[已修复 2026-12-09] P1-1 SMB 静默跳过、P1-2 finding 双轨（已写 task_finding、UUID 不截断）、
      P1-3 tree_update 真落库、P1-4 task 超时回收、P1-5 egress 白名单、P1-8 k8s 自签名 TLS、
      P1-10 备份/回滚脚本、P1-11 authorization_ref 口径、P2-4 能力枚举与兜底工具。
      详见 P1-FIX-REPORT-2026-12-09.md。
[仍存在] P1-6/7/8 的能力缺口（GraphQL/JWT/OAuth 深检、upload/LFI/deser 判定、TDG、
      trivy/kube-bench 工具化、MCP 接线）→ 建议新开 P12「检测深度补齐」，不在 CP 里复活。
[仍存在] AI 全量 27 项旧路由测试失败 + CI 路径指向 sentinel-x → P10。
```

建议：**P5 开工前先处理 P1-2**，否则 P5 的“verified finding 最终门禁”会建在错表上。

---

## 6. 复跑命令

```powershell
cd D:\projects\AIAS

# 规则与状态
Get-Content docs\00-RULES.md
Get-Content docs\00-CURRENT-STATE.md

# 后端
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\with-mvn-lock.ps1 -B test

# AI（本轮相关）
cd ai-platform
python -m pytest tests/test_runtime_p3.py tests/test_runtime_p4.py `
  tests/test_runtime_p3_contract.py tests/test_runtime_p4_contract.py `
  tests/test_tool_contracts_97.py -q
python -m pytest (Get-ChildItem tests/test_auth_*.py).FullName -q

# 前端
cd ..\frontend
npm test
npm run build

# 真实栈
cd ..
python scripts\e2e\verify_stack.py
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\verify-fresh-deploy.ps1
python scripts\e2e\capture_ui.py
```

---

## 7. 新会话开工检查

```powershell
# 0) 旧控制面/旧残留门禁（必须 exit 0）
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\check-no-legacy.ps1

# 1) 旧控制面没有被误挂载（期望 []）
docker exec aias-ai python -c "from app.main import app; print([getattr(r,'path','') for r in app.routes if '/agent/' in getattr(r,'path','')])"

# 2) 后端没有旧路由（期望 0）
Select-String -Path backend\src\main\java\com\sentinel\sentinel_x\controller\*.java -Pattern '/api/ai/orchestrator|/api/ai/pentest'

# 3) 前端没有旧调用（期望 0）
Get-ChildItem frontend\src -Recurse -File | Select-String -Pattern 'orchestrator|/api/v1/agent'

# 4) 主库没有测试任务（期望 0）
docker exec aias-mysql mysql -uroot -plocal_root_123 -N -D aias -e "SELECT COUNT(*) FROM task;"

# 5) 默认栈含 engine-tools（期望输出里有 engine-tools）
cd D:\projects\AIAS-docker
docker compose config --services

# 6) 空 volume 部署门禁（期望 16 passed / 0 failed）
cd D:\projects\AIAS
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\verify-fresh-deploy.ps1
```

以上任意一项不符合，先停下修干净，再开始 P5。
