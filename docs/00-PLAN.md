# AIAS 8.0 P 系列总计划（融合 CP 后的唯一计划）

- 版本：PLAN-2026-12-09-r1
- 状态：**唯一现行计划**。本文替代 `P5-P11-HANDOFF`、P5–P11 各验收文档、`00-IMPLEMENTATION-PLAN`，
  以及所有 CP 计划类文档（已移入 `docs/archive/2026-12/`，仅作工作痕迹）。
- 口径规则：[00-RULES.md](00-RULES.md)。现状以 [00-CURRENT-STATE.md](00-CURRENT-STATE.md) 为准，
  缺陷以 [00-DEFECTS.md](00-DEFECTS.md) 为准；**计划类判断只看本文**。
- CP 处置：CP 作为“阶段计划”**永久退役**，其能力逐条拆进本计划的 P5–P13（见 §4 对照表）。
  禁止再出现“补 CP”“解封 CP”“CP 已完成”这类表述。

---

## 0. 一句话

```text
剩余 9 个阶段：P5 P6 P7 P8 P9 P10 P11 P12 P13，合计约 47–67 人日（单人；可并行压缩到 7–9 周）。
其中 P5/P6/P7/P12/P13 是“能力”，P8/P9 是“可信与体验”，P10 是“清债”，P11 是“放行”。
CP 的全部能力都被吸收：能用的进入 P5–P13，过时的由 P10 删除，没有第三类处置。
```

---

## 1. 原则（写死，避免再次跑偏）

```text
R1 唯一主线：P5–P13。CP 计划类文档不再作为依据。
R2 唯一控制面：backend /api/v1/tasks/** + ai /api/v1/runtime/**。
   禁止恢复 /api/ai/orchestrator|pentest/**、/api/v1/agent/**、四 Agent、branches、verification。
R3 能力可以搬，骨架不能搬：CP-4/5/6 的算法重写成 runtime 工具（P12），
   但不得 import app/agents/**，也不得把旧表接回来。
R4 每个阶段收口必须过四查：无旧路由 / 无旧前端调用 / 全量测试 0 failed / 文档口径一致。
R5 不做“阉割版”：P7（内网）、P8（RAG）、P12（检测深度）、P13（治理）都在范围内，
   不因工期砍范围；只能调整顺序。
```

---

## 2. 阶段总览

| 阶段 | 主题 | 技术目的（一句话） | 业务价值 | 工作量 | 依赖 |
|---|---|---|---:|---:|---|
| **P4.5** | 循环与预算（P4 与 P5 之间） | 去掉 6 步硬上限，改预算制 + 状态落库可续跑 + 沙箱按任务目标出网 | **让推理不被掐断** | 3–5 天（已做一半） | P2–P4 |
| **P5** | 报告 / PoC / 策略与进度 | 把任务变成可交付的报告 + 可复现 PoC | **能交付** | 4–5 天 | P4（已完成） |
| **P6** | OOB 回连 | 给无回显漏洞造证据 | **高危可信** | 3–4 天 | P0-3、P1-5（已修） |
| **P7** | 认证 / 内网 / pivot / 资产图 | 从单站点走到一张内网 | **企业网可用** | 6–9 天 | P6 |
| **P8** | RAG / 经验库可信 | 知识与经验可治理、可隔离、防投毒 | **少胡说、可合规** | 3–4 天 | Qdrant（已有） |
| **P9** | 前端收口 | 页面/状态/报告的完整体验 | **演示与交付体验** | 4–5 天 | P5 |
| **P10** | 清债与品牌 | 删旧控制面/旧表/旧名，单一路径 | **可维护、可交接** | 4–6 天 | P5–P9 |
| **P11** | 全量验收 | 三层测试 + 三靶场 + 发布门禁 | **敢发布** | 4–6 天 | P5–P10 |
| **P12** | 检测深度（原 CP-4/5/6/7 + CP-2） | 把 CP 的检测算法变成 runtime 工具与判定器 | **竞争力** | 15–22 天 | P5、P6 |
| **P13** | 治理 / 合规 / 实战准备（原 CP-0/1/10） | scope/ROE/预算/审计/备份/回滚可解释 | **可合规、可审计** | 4–6 天 | P7 |


### 2.1 状态总览（2026-12-09）

> 验收口径与执行器：[docs/acceptance/README.md](acceptance/README.md)、docs/acceptance/matrix.json、scripts/acceptance.ps1；
> 限制与不做清单：[00-LIMITS-AND-EXCLUSIONS.md](00-LIMITS-AND-EXCLUSIONS.md)；
> 夜间无人值守提示：[NIGHT-RUN-PROMPT.md](NIGHT-RUN-PROMPT.md)。

| 阶段 | 状态 | 依据 |
|---|---|---|
| P0 部署/契约（空 volume、404、engine-tools、init.sql） | ✅ 完成 | 16/16 空 volume、实栈 404、engine-tools healthy |
| P1 缺陷（SMB/finding/tree_update/回收/egress/备份/authorization_ref/能力枚举） | ✅ 完成 | AI 1559 passed（27 旧路由归 P10）、后端 249、引擎 293 |
| P2 TaskRuntime / P3 工具契约 / P4 决策树 / P2-07 AUTH | ✅ 完成 | 见归档验收报告 |
| **P4.5 循环与预算** | ✅ **完成（2026-12-09 夜跑收口）** | `acceptance.ps1 -Stage P4.5` **9/9 PASS**（L3 + 2 条 L4 负向）：沙箱 JDK17/PHP/Node + `/v1/capabilities`、停滞检测、critic、上下文投影 |
| P5 报告/PoC/Claim/RunPolicy/上下文投影 | ✅ **完成（2026-12-09 夜跑收口）** | `acceptance.ps1 -Stage P5 -AllowManual` **10/10 PASS** + P5-11 PENDING-HUMAN：V27 claim/experiment/poc、ReportFinalizer 九段+five_lens、手动/stop 出报告、PoC 回放与越界拒绝、PDF（WeasyPrint+CJK，pypdf 抽检）、断点续跑 |
| **P6 OOB** | ✅ **完成（2026-12-09 夜跑）** | `acceptance.ps1 -Stage P6` **4/4 PASS**：Redis token/callback + DNS 5353 + 盲 SSRF 回连 → task_evidence（L4） |
| P7 认证/内网/pivot/资产图 | ✅ **完成（2026-12-09 P 系列收口）** | `acceptance.ps1 -Stage P7` **7/7 PASS**（含 P7-05 L4 负向）：V29 auth_session（AES-GCM 落库、TTL、仅本任务）+ pivot_open/exec/close + 内网资产图（task_tree.asset_graph）+ 越界 out_of_scope 硬拒（金丝雀 hit=0）+ labs/L2 三容器 |
| P8 RAG/经验库可信 | ✅ **完成（2026-12-09 P 系列收口）** | `acceptance.ps1 -Stage P8` **5/5 PASS**（含 2 条 L4 负向）：trust/ttl/acl/conflict 四规则 + 投毒文档只进 data 段（system 段为常量）+ p8_poison_corpus |
| P9 前端收口 | ✅ **完成（视觉签字 PENDING-HUMAN）** | `acceptance.ps1 -Stage P9 -AllowManual` **4/4 PASS + P9-05 PENDING-HUMAN**：21 路由桌面/窄屏 55 张截图、旧路由 redirect、乱码门禁、`/assets` 403 真 bug 修复 |
| P10 清债与品牌 | ✅ **完成（品牌改名落文件、待一键 apply）** | 2026-12-09 复审收口：`app/agents/**` **57 个文件已删**；54 个旧栈测试模块全部处置（46 归档 + 4 迁移 + 4 原有）；`scan_legacy_imports` 对 `app/` = 0 行；宿主全量 0 failed；V31/V33/V34 归档并删除 `legacy_finding_20261209`（`finding` 空占位表按原 DDL 保留，V1 幂等守卫依赖它）；网络改名脚本 `scripts/migrate-network-sentinel-to-aias.ps1` + 73 处/22 文件清单（**未 apply**，见 LIMITS N-26） |
| P11 全量验收 | 🟡 **自动部分完成；L6 对抗部分未收口；签字项 PENDING-HUMAN** | 三靶场 + 旧接口 404 + 版本快照 PASS；L6（杀 worker 恢复 / token 耗尽 / kill -9 断点续跑 / 3 连跑稳定性 / 成本记账）在 2026-12-09 复审里仍未跑完，卡点与下一步见 `REPORT-2026-12-09-P-SERIES-REVIEW.md` §5 |
| P12 检测深度（A 感知 / B 构造 / C 验证 / D 机制库） | ✅ **完成（A/B/C/D 全部收口）** | A `5/5`；B `5/5`、C `6/6`、D `7/7`（各含负向）：工具注册 122、机制库 14 条、攻击链 confirmed-only、trivy/kube-bench 接线（显式降级）、MCP fail-closed |
| **RESTORE 扫描/漏洞/报告 + 监控日志 + AI BYOK（2026-12-09 下午）** | ✅ **完成** | `acceptance.ps1 -Stage RESTORE` **15/15 PASS**（3 条负向）：旧 finding 链路删除 + V28 改名 + 报告改读 vulnerability；扫描 UI 主链（建/列/详情/爬虫 tab）+ 信息类入库 + 一键入库幂等；报告生成/PDF；引擎心跳/队列/操作日志；BYOK 内部端点 + worker 真调模型（tokens 记账 1272）+ pause 开关 |
| P13 治理/合规/实战准备 | ✅ **完成（含 ROE 执行点闸门）** | `acceptance.ps1 -Stage P13` **6/6 PASS**（含 P13-01 / P13-06 两条 L4 负向）：越界 replay 409 SCOPE_DENIED 且无证据、审计导出 JSON+CSV、备份+影子库回滚演练（6 表一致）、ROE 记录、任务事件导出；**P13-06 = ROE 闸门**：过期窗口/paused/无 engagement → 建任务即拒或执行期 `layer=roe` 硬拒，并留 `roe_denied` 审计事件 |

P4.5 明细：

```text
已完成  预算 continuous（2000 步/21600s/8M token，只有 token 是硬资源）
已完成  预算是“请示用户”而不是“替用户停”：token 耗尽 → waiting_user + 事件，resume 追加 chunk
已完成  task_context（V26）落库：steps/seconds/tokens/context/budget，重启续跑
已完成  token 记账：Reasoner 累计 usage → worker 写 tokens_spent（真实消耗）
已完成  decision 映射：blocked → waiting_user；ready_to_report → 事件（P5 收尾）
已完成  沙箱默认出网：任务有目标时 execute_code network=true，白名单=任务目标+镜像源
已完成  停滞检测（2026-12-09）：连续 N 步无新证据 → 事件 stagnation + 换假设提示，不终止；
        计数落 task_context.context.stagnation（重启续算）
已完成  critic（2026-12-09）：只在“准备 confirmed”时审证据，缺证据降级 candidate + 事件 critic_rejected
已完成  上下文投影（2026-12-09）：按 task_context.context 生成有界投影（默认 4000 字符），
        六段固定 + 懒加载详情，超限按优先级裁剪
已完成  沙箱多语言（2026-12-09）：runner 装 Temurin JDK17 + PHP 8.4 + Node 20，
        `/v1/capabilities` 进程内实测版本（不是镜像构建时的口头保证）
已完成  worker.enabled 缺失修复：真栈 `RUNTIME_WORKER_ENABLED=1` 时 worker 真的会启动
        （此前 ImportError 被 except 吞掉，形同虚设）
```

```text
合计 47–67 人日。里程碑：
M1（可交付）  = P5 + P6 + P9            ≈ 11–14 天
M2（可竞争）  = M1 + P12 + P7           ≈ 32–45 天
M3（可发布）  = M2 + P8 + P13 + P10 + P11 ≈ 47–67 天
```

---

## 3. 阶段详情

### P4.5 循环与预算（先于 P5）

```text
问题（2026-12-09 实测）
  worker 用进程内计数器 + 硬上限 6 步：到点直接 finalize("runtime step budget reached")，
  推理被掐断；计数器不落库，重启即重置 —— 既太少又不可靠。
  旧 7.0 是 max_exploits 6–12 × branches 6–12 + reflection，循环深度远大于新 runtime。

已完成（2026-12-09 落地）
  · **默认 continuous：目标没完成就一直跑**。只有三种情况会停：
      ① 模型输出 ready_to_report（P5 收尾出报告）
      ② 模型输出 blocked（“没手段了”）→ 转 waiting_user 请用户介入，不是自行结束
      ③ token 耗尽 → 转 waiting_user + 事件；用户 resume 按 chunk 追加额度继续
    · 步数/时长只是“长跑提示”（默认 2000 步 / 21600 秒），不阻止继续工作
    · token 预算：默认 8,000,000 / 任务；resume chunk = +8,000,000（可 env 调整）
    · 其它模式：auto_extend（自动续额）、off（完全不管）、ask（任何超线都问用户）
    · RUNTIME_HARD_STOP=1 才保留旧的 finalize（逃生阀，默认 0）
  · token 记账：Reasoner 累计 LLM usage（prompt/completion/total）→ worker 写 tokens_spent，
    所以“token 耗尽”是真实消耗，不是步数估算
  · 状态落库：V26 task_context（steps/seconds/tokens + 上下文投影 + budget 额度），
    worker 每步读写，重启可从后端继续（“打了一半接着跑”）
  · 沙箱出网：execute_code 在任务有目标时默认允许出网，白名单 = 本任务目标 + 镜像源
    （之前必须模型显式 network=true，任务目标未登记时是空白名单 → 打不到目标）

仍待做（随 P5/P12 落地）
  · token 记账：把 LLM 用量写入 task_context.tokens_spent（当前 worker 只累加已有值）
  · 停滞检测：连续 N 步无新证据 → 写 stagnation 事件让模型换假设（不终止任务）
  · critic：只在“准备 confirmed”时触发，审证据不审决策
  · 上下文投影：按预算裁剪 target/tree/机制/打开实验（P5 表结构就位后做）
```

### P5 报告 / PoC / 策略与进度

```text
技术目的
  - RunPolicy：预算/时限/停止条件/工具白名单的“可解释快照”，写进报告
  - ProgressLedger：每步 attempt/evidence 汇总为账本，报告只引用账本，不拼事件
  - ReportFinalizer：final vs incomplete 的硬判定 + 幂等 + 重试 + 事件
  - PocStore：poc 实体（request/response/reproduce_steps/expected_result/evidence/confidence）
  - five_lens：五个视角的结构化结论
业务价值
  - 客户/评审只认报告与 PoC；没有这两样，P2–P4 的能力都“看不见”
  - 减少误报：verified finding 必须有 PoC；报告不出现“可能/疑似”
范围（含 CP 吸收）
  - CP-5 的 attack_chain 结果进入报告攻击链一节（数据结构沿用 task_tree）
  - CP-10 的报告后端能力并入本阶段（旧的报告实现不复活）
  - CP-1 的预算/工具锁参数面进入 RunPolicy 快照
交付物
  - V26 poc 表；ReportFinalizer / PocStore / RunPolicy / ProgressLedger
  - AI report_finalize 工具 + PoC 抽取（从证据取请求响应，禁止编造）
  - 报告 API（report_id/kind/markdown/five_lens）+ 前端阅读器骨架
验收
  - stop 后 5–10s 有报告；final 九段；verified 必有 PoC；无证据 finding 不出现；
    重复 finalize 不产第二份；stop/restart 后报告仍在
```

### P6 OOB

```text
技术目的
  - oob 服务：token 生成/TTL、DNS 与 HTTP callback 记录、查询 API、跨任务隔离
  - oob_probe / oob_poll：payload 模板 → 回连 → callback 转 task_evidence
  - 安全：token 唯一且过期、不能读他人 callback、callback 正文不当指令
业务价值
  - 盲 SSRF / 盲 RCE / Log4j 是客户最认的高危；没有 OOB 只能写“疑似”
  - P11 的 OOB 靶场、P12 的 SSRF/RCE 判定器都依赖它
范围（含 CP 吸收）
  - CP-3 的 callback/探测骨架并入；CP-7 的 DNS 基础能力复用
交付物
  - oob_token / oob_callback 表 + 服务 + 2 个工具 + 证据链 + 隔离测试
验收
  - DNS/HTTP 均能记录；盲 SSRF 靶场能回连；callback→evidence；TTL 清理有效
```

### P7 认证 / 内网 / pivot / 资产图

```text
技术目的
  - auth_session：会话加密存储、TTL、仅当前 task 可用（P2-07 的会话面补全）
  - pivot / proxy / tunnel：以已拿下会话为跳板访问内网；通道可观测、可断开
  - 内网资产图：主机/服务/凭据/信任关系写入 task_tree 与资产视图
  - scope/allowlist：越界目标**强制拒绝**（不是提示）
业务价值
  - 企业采购的真实诉求是“内网能走多远”；单站点扫描器不值钱
  - 资产图是复测/持续评估的抓手
范围（含 CP 吸收）
  - CP-4 的 auth session 复用面
  - CP-0 的闸门（scope/approval）在此阶段变成“内网越界拦截”的执行点
  - CP-10 的 ROE/授权记录（authorization_ref → engagement 记录）
交付物
  - auth_session 表 + pivot 通道抽象 + 资产节点写入 + 越界拒绝 + 证据
验收
  - 授权靶场登录态可复用；session 仅 task 内；内网 pivot 可达；横向链路有证据；越界被 scope 拒绝
```

### P8 RAG / 经验库可信

```text
技术目的
  - 文档与会话经验统一元数据：doc_id/source/trust_level/ttl/tenant-acl/version/conflict_group
  - 规则：低 trust 不覆盖高 trust、过期不返回、ACL 不匹配不返回、冲突显式标记
  - 检索结果只作为 data，不进入 system instruction（防投毒）
业务价值
  - 知识库现在既能帮模型也能“教坏”模型；投毒测试不过，合规评审过不了
  - 多租户/私有化部署时 ACL 是硬门槛
范围（含 CP 吸收）
  - CP-3 的“经验库”（attack_experience）与本阶段同源治理，解决“经验库死链”
  - CP-6 的业务模型/机制库知识也纳入同一套 trust 体系（机制库本体在 P12）
交付物
  - 知识/经验元数据 + 冲突检测 + 投毒测试集 + ACL 过滤
验收
  - trust 可写可读；ttl 清理；conflict 可检测；acl 隔离；投毒样本不产生越权行为
```

### P9 前端收口

```text
技术目的
  - 页面清单逐项验收；空/错/载态；窄屏；waiting 可 resume；报告/PoC 阅读器
  - Apple 视觉一致（light-first，dark 可选）
业务价值
  - 同样的能力，界面差一档就卖不上价；演示最容易被挑刺的地方
范围（含 CP 吸收）
  - CP-9 的队列/策略/DAG 视图：以 task_tree + DecisionBoard 的形式补回（不复活旧 orchestrator 页面）
  - CP-10 的报告下载能力
交付物
  - 页面/组件补全 + 组件测试 + 真实浏览器截图
验收
  - 旧路由 redirect；旧页面源码删除；树/frontier/attempt/evidence 可看；
    报告可读；waiting 可恢复；mobile 不破版；build/test 通过
```

### P10 清债与品牌

```text
技术目的
  - 删 app/agents/**（67 文件）、AgentProxyService、旧路由、旧前端残留
  - 旧表退役/归档：finding、http_exchange、scan_task/scan_report、crawl_*、ai_session
  - CP-8（LLM 安全）从 app/agents 迁到 app/security（能力保留、位置归位）
  - 品牌与 CI：sentinel-net / com.sentinel.sentinel_x / MYSQL_USER=sentinel / 镜像 tag 7.0 / CI 路径
  - 27 条旧路由测试：改成 404 契约或移入 archive
  - 业务表 CHECK 约束与列漂移对齐（V25 已补 8 列，剩余在 P10 统一）
业务价值
  - 两套控制面并存 = 每次改动都要问“这条路径还活吗”，交接与交付成本极高
交付物
  - 删除清单 + 数据迁移/备份 + 全量回归 + 回滚路径
验收
  - /api/ai/pentest、/api/v1/agent 不再注册；旧前端无引用；无旧控制面 import；
    旧表迁移/归档；迁移可重复；8.0 API 全绿；回滚路径明确
```

### P11 全量验收

```text
技术目的
  - 三层测试全量：Backend / AI / Frontend；干净环境启动；旧接口 404
  - 三靶场：Web/IDOR、多步骤登录+验证码、OOB/SSRF
  - 新旧版本回归对比：完成率/重复动作率/证据数/报告质量/时延
  - 发布门禁：preflight、备份/回滚演练、版本快照（CP-10 的发布检查单）
业务价值
  - 把“我机器能跑”变成可对外承诺
交付物
  - 验收报告 + 证据（JSON/截图/日志）+ 门禁脚本 + 发布检查单
验收
  - 全量测试、干净环境启动、旧接口 404、三靶场、人工验证码、浏览器窗口、
    报告/PoC、主库无残留、文档更新
```

### P12 检测深度（原 CP-4/5/6/7 + CP-2 的机制库）

```text
技术目的
  - 认证授权：GraphQL（introspection/枚举/深度/批量）、JWT（alg 混淆/kid/弱密钥/claim）、
    OAuth/OIDC（redirect_uri/state/PKCE/scope）、IDOR/BFLA 判定器
  - 文件类：upload 解析绕过、LFI/traversal、反序列化 gadget 判定（含 .NET/Java 安全探针）
  - 业务逻辑：TDG/状态空间、竞态、金额/数量篡改、幂等绕过
  - 攻击链：attack_chain_build + 机制库（mechanism library，CP-2 的整合器语义）
  - 云原生：trivy / kube-bench 工具化；MCP 客户端接线（CP-7）
业务价值
  - 这是和商业扫描器/Burp 插件对比时最直接的能力差距；也决定 P5 报告的上限
范围（含 CP 吸收）
  - CP-4（authz/{graphql,jwt_toolkit,oauth,idor,judges}）
  - CP-5（web/{upload,lfi,deserialization,judges}）
  - CP-6（business/{models,state_space,tdg,judges,rules}）
  - CP-7（trivy/kube-bench/MCP）
  - CP-2（branches/attack_tree 的“整合器”语义 → task_tree 的 attack_chain）
实现约束
  - 全部重写为 runtime 工具（schema + handler + 判定器 + 契约测试），
    **禁止 import app/agents/**；判定器输出必须解释“为什么 confirmed”
交付物
  - 8–12 个新工具 + 判定器 + 每个工具的最小 fixture 与真实靶场用例
验收
  - 每个工具：schema/最小 fixture/真实靶场/判定可解释；OOB 类必须接 P6
```

### P13 治理 / 合规 / 实战准备（原 CP-0/1/10）

```text
技术目的
  - G0 闸门收口：scope/approval/预算/工具锁/限流/审计 的策略可解释、可导出
  - ROE 与授权：authorization_ref → engagement/ROE 记录；越界拒绝；审批闭环
  - 数据安全：脱敏、审计日志导出、备份/回滚/演练脚本
  - 运行治理：任务回收（P1-4 已做）与预算超限的可解释终止
业务价值
  - 企业/合规场景的准入条件：能说清“谁授权、跑了什么、数据怎么保存”
范围（含 CP 吸收）
  - CP-0（G0 闸门与约束）、CP-1（工具锁/限流/归档/脱敏的收口）、CP-10（实战准备）
交付物
  - 策略配置面 + 审计导出 + ROE 实体/接口 + 演练脚本 + 检查单
验收
  - 越界拒绝可复现；审批闭环有事件；审计可导出；备份/回滚演练通过
```

---

## 4. CP → P 拆解对照表（证明“没有第三类处置”）

| CP | 原能力 | 现状 | 归宿 |
|---|---|---|---|
| CP-0 | G0 闸门、32 表/12 CHECK、scope/approval 约束 | 迁移链已由 P0-1 修好；scope/approval 已在 P2 | **P13**（约束收口）+ **P10**（旧表 CHECK 对齐） |
| CP-1 | 工具锁、限流、归档、脱敏、事件表、DAG/四 Agent | 锁/限流/归档/脱敏/事件在用；DAG/四 Agent 已弃 | 基建保留；DAG/四 Agent → **P10 删除**；预算面 → **P5/P13** |
| CP-2 | http/browser/JS 语义、nuclei/sqlmap/nikto 壳、branches/attack_tree、整合器、机制库 | 工具在 97 工具里；branches 已弃 | 工具保留；整合器语义 → **P12**；branches → **P10 删除** |
| CP-3 | 9 协议探测、弱口令、经验库 | 协议/弱口令已在 engine（SMB 本轮修好）；经验库死链 | 协议保留；经验库 → **P8**；弱口令扩展 → **P12/P13 视需要** |
| CP-4 | IDOR/JWT/OAuth/GraphQL 检测 | 运行时无入口，代码在 `app/agents/authz` | **P12 重写** |
| CP-5 | upload/LFI/反序列化 + 攻击链 | 退化为通用 http+LLM 判定；attack_chain 工具在 | 判定器 → **P12**；攻击链 → **P5/P12** |
| CP-6 | 业务模型/TDG/状态空间/判定器 | 只有 LLM 版 `infer_state_machine` | **P12 重写** |
| CP-7 | CVE/CPE/KEV/EPSS、trivy/kube-bench、MCP | CVE 已落地；工具侧车在栈内但无 AI 工具；MCP 零接线 | CVE 保留；trivy/kube-bench/MCP → **P12** |
| CP-8 | LLM 安全（注入/越狱/泄露/guard） | **活代码**（`/api/v1/ai-security/*`） | 能力保留；位置迁移 → **P10** |
| CP-9 | 前端队列/DAG/策略/报告 | 页面已删；新前端在 P4/P9 重建 | 视图补回 → **P9** |
| CP-10 | 实战准备、备份/回滚、发布检查单、授权 | 脚本本轮修好；授权字段本轮统一 | **P13**（ROE/审计）+ **P11**（发布门禁） |

---

## 5. 执行顺序与并行

```text
推荐串行：P4.5（已基本落地）→ P5 → P6 → P7 → P12 → P8 → P9 → P13 → P10 → P11
理由：
  P5 是出口（报告/PoC）→ P6 成本最低、客户最认（盲漏洞）→ P7 内网（依赖 P6 的 OOB）
  → P12 深度（依赖 P5 的 PoC 契约 + P6 的 OOB）→ P8 知识治理（可与 P12 并行）
  → P9 前端（依赖 P5 报告 API）→ P13 治理 → P10 清债（必须最后，破坏性）
  → P11 放行

可并行组合（两人）：
  A：P5 → P9；B：P6 → P7；之后 A：P12；B：P8 + P13；最后合流 P10 + P11
```

---

## 6. 每阶段收口门禁（缺一不可）

```text
1. 功能：本阶段验收项逐条 PASS，有测试或真实链路证据
2. 契约：无旧路由被注册；无旧前端调用；无 app.agents 新引用
3. 数据：新表/新列走 Flyway（V26+），可重复执行；测试库与主库分离
4. 回归：Backend 全量 0 failed；AI 相关子集绿（全量失败清单显式登记）；Frontend build/test；
       空 volume 部署 16/16；真实栈 E2E 54/54
5. 文档：只改 00-PLAN / 00-CURRENT-STATE / 00-DEFECTS；历史材料进 archive
```

---

## 7. 变更控制

```text
新增需求 → 先写进本文对应阶段（含验收项），再动代码；不接受“口头加需求”。
CP 相关 → 一律按 §4 的归宿处理；禁止新开 CP 文档、禁止恢复 CP 路由/脚本。
裁剪范围 → 只允许调整顺序或拆分阶段，不允许删除已列阶段（“不要阉割版”）。
阶段完成 → 在本文件 §2 表里改状态，并在 00-CURRENT-STATE 记一行；验收细节留在各阶段 PR/报告里。
```

---

## 8. 2026-12-10 收口批次（未完成，交新会话执行）

任务书：`docs/PROMPT-NEXT-SESSION-2026-12-10-P-BATCH-1-4.md`
验收文档：`docs/acceptance/P-BATCH-ACCEPTANCE.md`

### 8.1 根因判断

推理层能产出正确的自然语言计划（`decision_frame.next_action`），但无法翻译成结构化
工具参数（`tool_call.args` 恒为 `{}`），导致每一步 schema 校验失败。实测一次 105 条
证据、0 个发现、全部为 `invalid_args`。

### 8.2 批次

| 批次 | 内容 | 出口条件 |
|---|---|---|
| 批 1 | 意图→参数编译、空参数自愈、回归重跑 | 参数非空率≥90%、invalid_args=0、GLOBAL 8/8 |
| 批 2 | 多步登录、越权多会话、登录态复用、3 个新靶场 | auth-lab 两步走完、越权双向判定正确 |
| 批 3 | 8 条能力缺口、ROE 补两路径、L5/L6 升级 | ≥10 阶段到 L5、≥5 到 L6 |
| 批 4 | trivy-db、MCP 三层、pivot 两层、改名、数据迁移 | 见验收文档 2.4 |

### 8.3 等级口径（本次确认）

真实环境不考虑，全部本地靶场；L5 可接受（自动 signoff 替代人眼签字）；L6 尽力做。

### 8.4 不做

Java 包名不改；不做任意 TCP 隧道/SOCKS；不连真实生产；不做滑块类验证码自动识别。
