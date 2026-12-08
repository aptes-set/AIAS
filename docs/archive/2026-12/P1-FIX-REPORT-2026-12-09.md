# P1 缺陷修复报告（2026-12-09）

- 范围：`docs/00-DEFECTS.md` 里 P1-1…P1-11 中**不属于“旧控制面/旧品牌”**的部分
- 不进本轮（按用户决定归 P10）：旧 `app/agents/**`、旧路由测试（cp4/cp5/cp6/pentest API）、
  旧表 `finding`/`http_exchange` 的退役、`sentinel*` 命名、CI 工作流路径
- 规则：[00-RULES.md](00-RULES.md)；前一轮 P0 收口见 [P0-DEPLOY-CONTRACT-2026-12-08.md](P0-DEPLOY-CONTRACT-2026-12-08.md)

---

## 0. 一目了然

| 缺陷 | 状态 | 关键改动 | 验证 |
|---|---|---|---|
| P1-1 SMB 弱口令静默跳过 | **已修** | `weak_password_engine` 里 impacket 导入写错（`compute_lm_hash/compute_nthash` 在 impacket 里不存在）→ 只导 `SMBConnection/SMB3`；缺依赖时结果带 `capability_gap` | 容器内 `HAS_IMPACKET=True (0.13.1)`；`test_weak_password_smb.py` 5/5 |
| P1-2 finding 写旧表 / UUID 截断 | **已修** | 新增 `POST /api/internal/v1/tasks/{taskId}/tree/finding`（`TaskTreeService.addFinding`）+ V24 放宽 `task_finding.hypothesis_id`；AI `finding_create` 改走新接口，UUID 原样透传 | 后端 6 用例 + AI 9 用例 |
| P1-3 tree_update 空实现 | **已修** | 新增 `PATCH /api/internal/v1/tasks/{taskId}/tree/hypothesis/{id}`（`updateHypothesisStatus`）；AI `tree_update` 真调 target/hypothesis/PATCH 并回读树 | 后端 2 用例 + AI 5 用例 |
| P1-4 新 task 无超时回收 | **已修** | 新增 `TaskRuntimeReaperTask`（默认 30 分钟，`aias.task.stale-minutes`）：planning/running → `finalizeExternal` → incomplete 报告 + STOPPED | `TaskRuntimeReaperIntegrationTest` 4/4（含 waiting_* 不误杀） |
| P1-5 runtime 未登记 egress 白名单 | **已修** | `ReasoningRuntime` 每步用 `task_targets(...)` 包裹工具执行，目标 = `task.target` + `scope.allowed_targets` | `test_runtime_p1_egress.py` 2/2（执行期可见、结束后还原） |
| P1-8(部分) k8s 自签名 TLS 假阴性 | **已修** | `k8s_api_check` 先校验证书探测，`CERTIFICATE_VERIFY_FAILED` 时自动放宽并返回 `tls_verified=false`；新增 `insecureTls` 参数 | `cloud_tools` 导入 + schema 校验（真实集群需授权环境复测） |
| P1-9 测试口径（非旧路由部分） | **已修** | 见 §7：浏览器 `hooks_data` UnboundLocal、跨平台路径白名单、引擎 pytest 收集、环境依赖测试显式 skip | AI 1554 passed / 27 failed（27 全是旧路由，归 P10）；引擎 293 passed |
| AUTH 同秒撤销竞态（本轮发现） | **已修** | `JwtAuthenticationFilter` 把 revoke 时间对齐到秒再比较（JWT iat 只有秒精度） | 空 volume 验收里“改密后立刻重登”从 401 变 200（16/16） |
| backup-db.sh 旧名（P1-10 补漏） | **已修** | 读 `.env` 的 `MYSQL_DATABASE`、容器探测优先 `aias-mysql`、失败提示改可操作 | `bash -n` 通过 |
| P1-10 备份/回滚脚本旧名 | **已修** | `backup-db.ps1` 重写（读 `.env`、容器探测、`-DryRun`、失败不留空文件）；`rollback.sh` 快照缺失可读报错；`health-check.sh` 用真实端口 18082 | 见 [AIAS-docker 运维脚本] 实跑输出（12 PASS） |
| P1-11 authorization_ref 三层不一致 | **已修** | `TaskCreateRequest.authorizationRef` → 写入 `task_scope.scope.authorization_ref` → `TaskView.authorizationRef`；缺失只 WARN（ADR-004 口径）；V25 补 `scan_task.authorization_ref` 等 8 列 | 后端编译 + 集成测试；契约口径写进本文 §6 |
| P2-4 能力枚举/兜底工具 | **已修** | reasoner prompt 补全 30+ capability；router 补 `CAPABILITY_RULES/DOMAINS/BOOST`；弱匹配时强制补 `tool_search`/`execute_code`；`domains=["any"]` 不再被域过滤 | `test_runtime_p2_capabilities.py` 6/6 |

此外发现并修复（同族漂移，属于“新装 ≠ 运行库”）：

```text
V25__scan_task_http_exchange_drift.sql
  新装 Flyway 库缺 8 列：scan_task.authorization_ref / token_budget / token_used /
  max_duration_seconds / stop_reason，http_exchange.source / body_truncated / body_omitted
  这些列以前只存在于手工 migration/V8（而且写的是 TABLE_SCHEMA='sentinel_x'），
  backend Flyway 的 V1 基线里没有 → 新装环境 ScanTask/HttpExchange 查询报 Unknown column。
```

---

## 1. P1-2：Finding 只写 task_finding

```text
之前：AI finding_create → POST /api/internal/finding/{Long taskId} → FindingService → 旧表 finding
      任务号 UUID 被截断成 int，新 UI 读 task_finding → 看不到 / 可能挂错任务
现在：AI finding_create → POST /api/internal/v1/tasks/{uuid}/tree/finding → TaskTreeService.addFinding
      · evidence 必须属于当前任务（跨任务 40002）
      · confirmed 必须有 evidence（无证据不确认，40002）
      · 同一 hypothesis 幂等；无 hypothesis 时按 (task_id,title) 幂等并合并 evidence
      · V24 把 task_finding.hypothesis_id 放宽为 NULL（唯一键仍约束“有假设的”那条）
```

证据：`TaskTreeFindingContractIntegrationTest` 6/6（无假设落库、无证据拒绝、跨任务证据拒绝、
同假设幂等合并、状态落库、`verified` 必须走 verify 门禁）；`tests/test_p1_finding_tree.py` 9/9。

## 2. P1-3：tree_update 真的落库

```text
之前：utility_tools.tree_update 把入参原样 {"ok": True} 返回（no-op），模型以为树更新了
现在：executor 里给 tree_update 单独注册 ToolSpec(extra=("user_id","task_id"))，
      调 backend：POST /tree/target、POST /tree/hypothesis、PATCH /tree/hypothesis/{id}，
      最后 GET /tree 回读真实摘要；任何一步失败 → ok=False + errors[]
      backend 侧新增 updateHypothesisStatus：只允许 open/verifying/dead/rejected
      （verified 必须走 /tree/verify，带 evidence 门禁并产出 finding）
```

## 3. P1-4：任务超时回收

```text
TaskRuntimeReaperTask(@Scheduled fixedDelay=120s, initialDelay=60s)
  只回收 planning / running；waiting_* 是等人，不碰
  动作：TaskRuntimeService.finalizeExternal(taskId, "worker_lost: ...")
        → FINALIZING → incomplete 报告 → STOPPED（写 transition + 事件）
  阈值：aias.task.stale-minutes（默认 30）
  状态机不允许 running→failed，所以语义落在“被系统停止”，不伪造 failed
```

## 4. P1-5：egress 白名单

```text
app/runtime/service.py：with task_targets(_egress_targets(task)): await executor.execute(...)
_egress_targets = task.target + scope.allowed_targets/targets/allowed_hosts（去重保序）
效果：本地靶场/内网目标不再被自家 egress 策略挡住；step 结束 ContextVar 自动还原
```

## 5. P1-1：SMB 弱口令

```text
根因：from impacket.ntlm import compute_lm_hash, compute_nthash —— impacket 里没有这两个名字，
      整个 try 失败 → HAS_IMPACKET=False → 装了 impacket 也永远 skipped
修复：只 import SMBConnection/SMB3，额外记录 impacket 版本；缺依赖时 evidence 里带
      capability_gap=["smb"] 与 impacket_version，扫描结果不再伪装成“未发现弱口令”
验证：容器内 HAS_IMPACKET=True 0.13.1；engine 单测 5/5
```

## 6. P1-11：authorization_ref 口径

```text
统一口径（与 ADR-004 一致）：记录 + 提示，不拦截
- 契约：TaskCreateRequest.authorizationRef（≤255）；TaskView.authorizationRef 回显
- 存储：task_scope.scope.authorization_ref（不新开列）
- 缺失：log.warn("任务创建未填写 authorizationRef（只提示不拦截）…")
- 旧链路：scan_task.authorization_ref / CHECK 约束保留（V25 让新装库也有该列），
  但新任务链路不再依赖它，也不做硬拦截
```

## 7. P1-9：测试口径修复（非旧路由部分）

```text
真实 bug：
  · browser_engine._do_capture 在异常路径引用未初始化的 hooks_data（UnboundLocalError）
  · binary/ad_endpoint/privacy 三个工具的白名单写死 POSIX 路径 → Windows 上所有文件类工具
    返回 "path outside ... roots"（连 P5 真实靶场都全红）→ 新增 app/agent/path_roots.py
    （跨平台允许根：/app/data、/tmp、/var/tmp、/etc、/root、/home + 系统 temp + 用户目录）
  · engine/test_fingerprint_expansion.py 导入不存在的模块名与方法名（os_finger_printer_plugin /
    _classify / _guess_os / _infer_initial_ttl）→ 对齐到当前 `_determine_os(ttl, ports)` 契约
  · engine/test_dataflow_blackbox.py 的 async 用例缺 @pytest.mark.asyncio（pytest 9 直接报错）
  · engine 同名测试文件（test_path_traversal.py 等）在默认 import 模式下互相覆盖 →
    engine/pytest.ini 固定 --import-mode=importlib

环境依赖测试改为显式 skip（不再伪装成红）：
  · tests/test_http_engine.py      需要 compose 内网 backend:8080
  · tests/test_tool_lock_redis.py  需要 REDIS_URL
  · tests/test_browser_engine.py   两个真实 capture 需要 playwright 浏览器
  · tests/test_bench_p6.py         真实 binary 靶场需要 Linux /bin/ls

仍红（**归 P10**，与旧控制面一起清）：test_cp4_api / test_cp5_api / test_cp6_api /
test_pentest_api / test_ai_strategy / test_cve_planner，共 27 条，全部在断言已删除的旧路由。

顺带修掉的 AUTH 竞态（本轮由空 volume 验收暴露）：

```text
现象：改密后“立刻”用新密码登录（同一秒内）→ 后续请求全 401
根因：revoke 时间写 System.currentTimeMillis()（毫秒），JWT iat 只有秒精度；
      tokenIssuedTime < revokeTime 在“同一秒”内恒成立 → 新 token 被判已撤销
修复：revokeSecond = revokeTime / 1000 * 1000 后再比较（撤销时只杀“之前秒”签发的 token）
```

运维脚本补漏（P1-10 之前只改了 ps1）：

```text
scripts/backup-db.sh：默认库名 sentinel_x → 读 .env / 回退 aias；
                      容器硬编码 sentinel-mysql → 优先 aias-mysql，其次任意 *mysql* 容器，
                      可用 MYSQL_CONTAINER 覆盖；mysqldump 增加 --default-character-set=utf8mb4
```
```

## 7.5 真栈验证（2026-12-09 01:4x，主库 aias）

```text
1) 建任务（带 authorizationRef）
   POST /api/v1/tasks {"target":"AIAS-TEST-p12-finding","authorizationRef":"AUTH-2026-TEST-001"}
   → state=planning，TaskView.authorizationRef=AUTH-2026-TEST-001（P1-11 生效）

2) 写证据（内部接口）
   POST /api/internal/v1/tasks/{uuid}/tree/evidence → evidence=b12f5790-…

3) 写 finding（内部接口，模拟 AI finding_create）
   POST /api/internal/v1/tasks/{uuid}/tree/finding
   {"title":"Git 目录泄露","severity":"high","status":"confirmed","evidence_ids":["b12f…"]}
   → id=67384c9f-…  status=confirmed  hypothesis_id=null
   → task_finding 行数 = 1（**新表**；旧表 finding 无新增）

4) 门禁
   同一接口 status=confirmed + evidence_ids=[] → {"code":40002,"message":"confirmed finding 必须有 evidence（无证据不确认）"}

5) 清理
   任务域 8 张表按 task_id 删除，task 剩余 0
```

## 8. 本轮回归数字（2026-12-09）

```text
Backend       243 passed / 0 failed（新增 11：finding 6 + reaper 4 + 1）
AI            1554 passed / 27 failed / 33 skipped（27 failed 全为旧路由，归 P10）
Engine        293 passed / 0 failed
Frontend      31 passed / 7 files（本轮未改页面）
空 volume     16/16（verify-fresh-deploy.ps1；Flyway 应用 9 个迁移，V1 + V18..V25）
真实栈 E2E    54/54（scripts/e2e/verify_stack.py，evidence: docs/evidence/e2e-stack-*.json）
check-no-legacy  exit 0
```
