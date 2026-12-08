# CP 任务计划现状总结（封存）

- 日期：2026-12-08
- 状态：**封存（SEALED）**。不做 CP 功能开发、不接线、不恢复旧入口
- 主线：**P 系列（P5–P11）为唯一主线**
- 详细审计证据：[CP-AUDIT-2026-12-08.md](CP-AUDIT-2026-12-08.md)
- 项目硬规则：[00-RULES.md](00-RULES.md)

---

## 1. 一句话结论

CP 是 6.0 时代的计划（CP-0 ~ CP-10，约 266.5 人日）。7.0/8.0 换成
`backend TaskRuntime + ai-platform app/runtime` 后，**旧控制面被删了入口，但代码、脚本、
文档没有同步退役**。所以每次盘点都会同时看到“已完成”和“不可用”。

按“产品真实可达”口径：**CP 真实完成度约 50–55%**；按“代码存在度”约 85%。
差的 30 个点几乎全在**入口、部署、文档**，不是要重写 266 人日。

本文件封存 CP：不补功能，只保留结论与边界，避免继续污染 P 系列。

---

## 2. 封存规则（硬约束）

```text
R1  P 系列是唯一主线。CP 只读、不实现、不接线、不作为验收依据。
R2  禁止两套控制面。新功能只能走 backend TaskRuntime + ai-platform app/runtime。
    禁止恢复 /api/v1/agent/*、/api/ai/orchestrator/*、/api/ai/pentest/*。
R3  禁止旧版本残留。新代码不得 import app/agents 旧栈、AgentProxyService、
    旧 DAG/branches/verification/reflection；前端不得引用旧 orchestrator API。
R4  每次 P 收口必须查四项：无旧路由、无旧前端调用、无旧测试红、无旧文档“现行”表述。
R5  旧代码/旧表清理统一归 P10；CP 解封前不做任何“复活旧链路”的改造。
```

违反任意一条，视为该次 P 收口不通过。

---

## 3. CP-0 ~ CP-10 现状

| CP | 历史宣称 | 现状判定 | 真实完成度 | 还能用的部分 | 缺口 |
|---|---|---|---:|---|---|
| CP-0 G0 闸门 | 100%，32 表/12 CHECK | PARTIAL / BROKEN | ~70% | 运行库结构、CHECK 机制 | 新装迁移链断（见 §4） |
| CP-1 P0 底座 | 100%（同文件又写 95%） | PARTIAL，主力 ORPHANED | ~50% | 工具锁、限流、归档、脱敏、事件表 | DAG/四 Agent/持久化无入口 |
| CP-2 工具+树突 | 100%（同文件又写 27%） | PARTIAL，树突 ORPHANED | ~35% | http/browser/JS 语义、nuclei/sqlmap/nikto 工具壳 | branches/attack_tree/整合器/机制库 0 入口 |
| CP-3 协议层 | 100% | PARTIAL | ~55% | protocol_probe 9 协议（selftest 11/11）、engine 工具齐全 | 弱口令仅 3 协议有凭据；SMB 静默跳过；经验库死链 |
| CP-4 认证授权 | 0%（另有 final 称完成） | ORPHANED | ~20% | idor/jwt/oauth/graphql 代码 + 144 单测 | 8.0 无入口；GraphQL 归零、JWT 降级 |
| CP-5 文件类+攻击链 | 0%（另有 final 称完成） | ORPHANED | ~20% | attack_chain_build 工具可用 | upload/LFI/反序列化退化为通用 http；判定器丢失 |
| CP-6 业务逻辑+TDG | 0% | ORPHANED | ~40% | business 模型/状态空间/TDG/判定器代码 | 无入口；runtime 只剩 LLM 版 infer_state_machine |
| CP-7 CVE+云原生+MCP | 0% | PARTIAL | ~55–60% | CVE 41.6 万、CPE 271 万、KEV/EPSS；指纹→CVE | trivy/kube-bench 无 AI 工具；MCP 零接线；k8s_api_check TLS 假阴性 |
| CP-8 LLM 安全 | 0% | **OK** | ~95% | 注入/越狱/泄露/guard + 7 路由 + 112 测试 | retry 分支未包 guard；chat/analyze 未接 |
| CP-9 前端 | 3% | PARTIAL / SUPERSEDED | ~30% | 新任务详情/决策板/攻击链 | 队列/DAG/策略前端已删；报告下载退化；e2e 脚本失效 |
| CP-10 实战准备 | 0% | PARTIAL / DOC-DRIFT | ~40% | preflight、rollback 逻辑、报告后端 | 备份脚本硬编码旧名；授权口径三层不一致；基线过期 |

> 表中“真实完成度”按“产品可达 + 可复现”评估，不按文件是否存在。

---

## 4. 封存时必须记住的 P0（与 P 系列直接相关）

这四条不是 CP 功能，而是当前 8.0 自身的缺陷；P 系列收口前应优先处理：

```text
P0-1 空库部署会挂
  init.sql 只建 40 张旧表、0 张 task_*；Flyway baseline 21 后执行 V22 失败：
  Table 'task_event' doesn't exist（2026-12-08 已实测复现）。
  另：init.sql 硬编码 USE `aias` + 大量 DROP TABLE，误执行会重建 user_account。

P0-2 已删 API 返回 200 + code 50000，而不是 404
  /api/ai/orchestrator/*、/api/ai/pentest/*、任意不存在路径都是 50000。

P0-3 默认部署缺 engine-tools
  基础 compose 没有 engine-tools，quickstart 只跑基础 compose；
  AI 默认 ENGINE_TOOLS_URL=http://engine-tools:8081 → nuclei/sqlmap/nikto/protocol_probe 断。

P0-4 旧测试与 CI 不可作为门禁
  AI 全量 1536 passed / 56 failed（约 27 条是已删路由的旧测试）；
  .github/workflows 路径仍指向 sentinel-x / sentinel-x-frontend。
```

其余 P1 缺陷（SMB 静默跳过、finding 双轨、tree_update 空实现、task 无回收、egress 未登记、
trivy/kube-bench 未工具化、备份脚本旧名等）见审计报告 §3。

---

## 5. 已删除 / 保留的资产

### 5.1 已删除（2026-12-08）

```text
归档 CP 文档（_AIAS-archive-20261207/docs-superseded/，20 个）
  cp-progress / cp10-readiness / cp123-final / cp2..cp9 的 capability-matrix、status、final、seal-checklist

CP 验收脚本（AIAS/scripts/，24 个 + 1 个截图脚本）
  cp2_verify / cp3_verify / cp4_verify / cp5_verify / cp6_verify / cp7_verify / cp8_verify
  cp2_e2e_sqli / cp3_probe_selftest / cp3_step2_verify / cp3_step3_deepseek / cp3_step4_reasoning
  cp3_weak_integration / cp4_routes_check / cp4_smoke / cp5_smoke / cp6_smoke
  cp7_db_check / cp7_live_lab / cp7_routes_check / cp7_smoke
  cp8_routes_check / cp8_smoke / e2e_frontend.py / shot_cp9.py

CP 截图（docs/assets/，4 个）
  cp4-e2e-dag.png / cp4-e2e-plan.png / cp9-queue.png / cp9-strategy.png

CP 时代交接快照（docs/archive/2026-10-legacy/，3 个）
  HANDOFF-20261029.md / HANDOFF-20261030.md / HANDOFF-20261030-final.md
```

删除理由：内容与当前代码/运行态不符，且引用的脚本/页面/接口已不存在，继续保留会反复制造
“CP 已完成/CP 没做完”的矛盾结论。

### 5.2 保留（LEGACY，不参与产品路径）

```text
ai-platform/app/agents/**            67 文件 / 11,729 行（旧 Orchestrator/分支/判定器）
backend .../service/AgentProxyService.java   23 个代理方法，无调用方
AIAS/scripts/e2e/                    新的 P 系列 E2E（verify_stack.py / capture_ui.py）
docs/CP-AUDIT-2026-12-08.md          CP 审计证据（本总结的底稿）
```

保留原因：审计可追溯；代码清理归 P10。**P 系列任何改动不得 import/调用它们。**

---

## 6. 日后解封条件

```text
1. P5–P11 全部收口，且 P11 的“无旧路由/无旧测试红/无旧文档”检查通过；
2. 明确要补的 CP 能力（建议只挑：GraphQL/JWT forge/OAuth 深检、上传/LFI/反序列化判定、
   TDG 业务判定、trivy/kube-bench 工具化），写成新的 P 阶段需求；
3. 先做入口与数据契约设计，再动代码；禁止直接恢复旧 routes；
4. 解封走新文档，不再复活已删除的 CP 文档/脚本。
```

---

## 7. 复跑审计 / 门禁（如需）

```powershell
# 全量缺陷与证据
Get-Content D:\projects\AIAS\docs\CP-AUDIT-2026-12-08.md

# 旧控制面/旧残留门禁（必须 exit 0；已知例外见 00-RULES）
powershell -NoProfile -ExecutionPolicy Bypass -File D:\projects\AIAS\scripts\check-no-legacy.ps1

# 当前门禁
cd D:\projects\AIAS
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\with-mvn-lock.ps1 -B test
python scripts\e2e\verify_stack.py
```
