# P2/P3/P4 全量完成验收标准

- 日期：2026-12-08
- 适用：P2、P3、P4
- 不含：P5 最终报告/PoC、P10 旧代码清理、高并发/压测
- 原则：不把“核心完成”当“全部完成”

---

## 0. 状态说明

```text
AUTH-CAPTCHA：已并入 P2-07，当前 NOT STARTED，不标记完成
P2/P3/P4：按本文件逐项 PASS 才算完成
```

AUTH-CAPTCHA 现已并入本文件，作为 P2-07 正式验收项；不再单独维护。实现前仍按 `NOT STARTED` 处理。

高并发：

```text
[DEFERRED:LOCAL]
当前 Windows 本地阶段不做并发压测、不做队列化、不做水平扩展。
```

P5/P10 不作为本轮验收项；P4 自动 confirmed 只做到本轮定义的人工/显式契约。

---

# 1. 通用完成门槛

所有 P2/P3/P4 项必须同时满足：

```text
[ ] 代码已实现，不是占位/硬编码
[ ] 有对应自动化测试
[ ] 有真实 API/服务运行验证
[ ] 有前端交互验证（涉及 UI 的项）
[ ] Docker 从干净环境启动成功
[ ] 文档更新
[ ] 无临时硬编码测试数据
[ ] 无测试脏数据遗留
```

不允许：

```text
[ ] 只跑单元测试就报完成
[ ] 只用 curl 调 API 代替 UI 验收
[ ] 用固定验证码/固定账号绕过
[ ] 把 P5 依赖写成已完成
[ ] 把“核心路径”写成“全部完成”
```

---

# 2. P2 验收项

## P2-01 数据库迁移自动化

现状：V19/V20/V21 手工执行，未接 Flyway/init。

验收：

```text
[ ] Flyway 接管 V19/V20/V21
[ ] 空数据库启动后自动建表
[ ] 已有数据库 baseline 后可升级
[ ] task_report / task_tree / task_attempt / task_evidence / task_finding 全部存在
[ ] 重复启动不重复执行/不报错
[ ] 不再需要手工 docker exec mysql < xxx.sql
```

证据：

```text
空库启动日志
flyway_schema_history 记录
SHOW TABLES 结果
```

## P2-02 测试数据隔离与清理

验收：

```text
[ ] 测试使用独立 aias_test schema 或独立测试库
[ ] 主库不写入测试任务
[ ] E2E 测试使用独立测试用户/任务前缀
[ ] 测试结束可按 task_id 精确清理
[ ] 当前已产生的测试任务清理完毕
[ ] 不碰业务表 asset/vulnerability/scan_report
```

需要清理的已知测试任务：

```text
15019f81-...
cd73e28c-...
516f210a-...
574f447d-...
c4808d1b-...
1b56fadc-...
```

## P2-03 报告幂等与失败恢复

验收：

```text
[ ] stop 后生成 incomplete report
[ ] finalizing → stopped
[ ] 重复 stop 返回同一份报告
[ ] report insert 失败可重试
[ ] 并发 finalize 不产生第二份报告（代码/约束层验证，不做压测）
[ ] 报告失败不会让任务永久卡在 finalizing
```

## P2-04 SSE 与事件

验收：

```text
[ ] SSE 支持 since
[ ] SSE 支持 Last-Event-ID
[ ] 事件格式含 id/event/data
[ ] 断线重连从正确 cursor 开始
[ ] 终态 stream 正常结束
```

## P2-05 任务树/证据接口归属

验收：

```text
[ ] tree/frontier/attack-chain/evidence/findings 全部校验任务归属
[ ] 非所属用户返回拒绝
[ ] 内部 API 不走用户归属，只走 internal token
```

## P2-06 waiting 状态入口

验收：

```text
[ ] running → waiting_user
[ ] running → waiting_captcha
[ ] running → waiting_credential
[ ] running → waiting_approval
[ ] resume → running
[ ] 每次进入 waiting 都有事件
```

## P2-07 AUTH-CAPTCHA 通用登录/注册（正式实现项）

目标：

```text
不固定 username/password/captcha
按 Adapter 动态展示字段
展示登录页 URL
支持人工填写、验证码、短信/邮箱码、安全问题、邀请码
支持多步骤
识别不了或反爬强 → Playwright 浏览器交接
刷脸 → blocked_biometric
```

验收：

```text
[ ] Adapter 声明字段，不固定 username/password
[ ] 展示登录页 URL
[ ] 展示原始 label + 中文 label
[ ] 每个字段可人工填写
[ ] 支持 text/email/password/tel/select/checkbox/textarea
[ ] 支持 image_captcha
[ ] 图形验证码可刷新
[ ] 支持手动点击“发送验证码”
[ ] 验证码按钮有倒计时/防重复点击
[ ] 支持多步骤登录状态机
[ ] A 宿主机浏览器窗口可操作
[ ] B noVNC 服务器模式可操作
[ ] 浏览器 session 仅当前任务使用
[ ] 浏览器模式密码不经过后端
[ ] Adapter 模式密码不落盘/不写事件/不写日志
[ ] 刷脸检测 → blocked_biometric
[ ] 靶场可测多字段/多步骤/验证码
[ ] 无法识别字段时切浏览器，不硬猜
[ ] 不自动点击“发送验证码”
[ ] 不自动识别/破解图形验证码
```

验收流程：

```text
1. /ai-scan 选择“仅登录测试”
2. 任务进入 waiting_login / waiting_captcha
3. 页面显示登录页 URL + 动态字段
4. 用户手动填写
5. 多步流程继续出现下一步
6. 手动点击发送验证码
7. 正确完成后 running
8. 错误验证码保持 waiting_captcha
9. 刷脸页面进入 blocked_biometric
10. 浏览器模式下用户在实际窗口完成登录
```

证据：

```text
[ ] 等待态截图
[ ] 动态字段截图
[ ] 错误验证码截图
[ ] 正确完成截图
[ ] local_login / auth_completed 事件
[ ] session evidence
[ ] 浏览器模式窗口截图
[ ] 靶场测试记录
```

技术选型：

```text
Adapter 配置：JSON 文件 + Registry
字段识别：DOM label/aria/placeholder/name/autocomplete + 中文映射
中文标签：规则 + 可选 LLM，允许人工修正
普通站点：API Adapter
复杂/反爬：Playwright 有头浏览器
Windows 本地：A 宿主机 browser-helper
服务器：B noVNC
普通用户标签页：不支持自动续接
刷脸：blocked_biometric，不支持
```


---

# 3. P3 验收项

## P3-01 97 工具 Schema

验收：

```text
[ ] registered_names = 97
[ ] schema_map = 97
[ ] 每个工具有 input_schema
[ ] 每个工具有 output_schema
[ ] 没有空 properties
[ ] 每个工具至少一个 fixture
```

## P3-02 输入/输出校验

验收：

```text
[ ] Executor 校验 input_schema
[ ] 非法参数返回 invalid_args，不调用 handler
[ ] Executor 校验 output_schema
[ ] 97 个 fixture 的 output 全部通过 schema
[ ] 核心工具 strict
[ ] 非核心工具先记录 warn，再逐步 strict
```

不允许：

```text
[ ] 统一 additionalProperties 糊过去
[ ] 只校验 http_request 一个工具
```

## P3-03 真实 DeepSeek

验收：

```text
[ ] LLMClient.available = true
[ ] worker 使用真实 LLMClient
[ ] 固定 8 个能力探针
[ ] 每个返回合法 DecisionFrame
[ ] capability 与探针一致
[ ] 失败时 fallback 且事件记录
[ ] 记录 latency / model / fallback
```

不做：

```text
[ ] 不要求与外部标准对标
[ ] 不做模型质量评分排名
```

目标：

```text
恢复推理能力，能稳定产生合法 frame。
```

## P3-04 history / 重复动作

验收：

```text
[ ] ToolRouter 读取 task_attempt history
[ ] duplicate 不执行工具
[ ] duplicate 记录写入
[ ] stats.attempts / duplicate_rate 可读
[ ] 固定任务集有前后对比数据
```

## P3-05 unknown

验收：

```text
[ ] timeout → unknown
[ ] 连接中断 → unknown
[ ] 结果不可判定 → unknown
[ ] invalid_args → failed
[ ] unknown 不直接触发 dead
```

## P3-06 worker lease

验收：

```text
[ ] Redis lease 可获取
[ ] 第二个 worker 不能拿同一任务
[ ] 任务完成后释放
[ ] Redis 不可用时降级策略明确
```

不做：

```text
[ ] 不做 RabbitMQ
[ ] 不做 Kafka
[ ] 不做高并发压测
```

---

# 4. P4 验收项

## P4-01 TargetModel

验收：

```text
[ ] headers → tech_stack
[ ] links → attack_surface
[ ] forms → fields/workflows
[ ] actors 至少 anonymous
[ ] trust_boundaries 至少 external:host
[ ] 每个字段来源可追溯
```

JS 页面：

```text
[ ] JS 渲染页面识别不了时，切浏览器/人工，不硬猜
```

## P4-02 假设生成

验收：

```text
[ ] 从 TargetModel 生成多个 hypothesis
[ ] 每个 hypothesis 有 dimension/claim/impact/cost
[ ] 至少一个 open 分支
[ ] 失败 3 次 → dead + pivot
```

## P4-03 Attempt 完整性

验收：

```text
[ ] args_hash
[ ] result_hash
[ ] success/failed/unknown/duplicate
[ ] duplicate_of
[ ] evidence_ids
[ ] attempt 可在 UI 查看
```

## P4-04 Frontier

验收：

```text
[ ] open/verifying 才进入 frontier
[ ] dead/rejected 排除
[ ] 按 confidence/impact/cost/freshness 排序
[ ] top-5
[ ] 前端显示下一步
```

## P4-05 无新证据 dead

验收：

```text
[ ] 连续 3 轮无 evidence → dead
[ ] dead → pivot
[ ] Reasoner 下一轮不再选 dead
```

## P4-06 Evidence Gate / 自动 confirmed

验收：

```text
[ ] verify 需要 evidence_ids
[ ] evidence 必须属于当前 task
[ ] 工具显式 verified + evidence → 自动 verify
[ ] 未显式 verified → 不自动 confirmed
[ ] confirmed edge 只引用 verified finding
[ ] finding/edge 可在 UI 查看
```

## P4-07 AttackChain / DecisionBoard（Apple Design）

验收：

```text
[ ] candidate/confirmed/dead 三层
[ ] node 显示 dimension/claim/evidence count
[ ] edge 摘要显示 status/evidence
[ ] 点击节点打开证据抽屉
[ ] 不要求完整连线图
[ ] UI 符合 Apple 视觉规范：留白、层级、字体、圆角、浅色优先
```

## P4-08 Tree version

验收：

```text
[ ] stale version 被拒绝
[ ] 冲突错误可读
[ ] 不会静默覆盖
```

## P4-09 E2E

验收：

```text
[ ] TaskDetail 能加载树
[ ] DecisionBoard 能渲染 frontier
[ ] AttackChain 能渲染 confirmed
[ ] 节点点击有响应
[ ] 证据抽屉能打开
[ ] 不要求全站 Playwright 套件
```

---

# 5. 最终完成判定

P2 PASS 条件：

```text
P2-01 ~ P2-06 全部通过
AUTH-CAPTCHA 单独标记 DESIGN ONLY
```

P3 PASS 条件：

```text
P3-01 ~ P3-06 全部通过
```

P4 PASS 条件：

```text
P4-01 ~ P4-09 全部通过
```

全部完成：

```text
[ ] P2 全 PASS
[ ] P3 全 PASS
[ ] P4 全 PASS
[ ] Backend 全量测试通过
[ ] AI P3/P4 测试通过
[ ] Frontend build/test 通过
[ ] Docker 健康
[ ] 主库无测试任务残留
[ ] 文档更新
```

只有以上全部打勾，才能说：

```text
P2/P3/P4 全部完成
```

否则只能说：

```text
P2/P3/P4 部分完成
```

---

# 6. 本轮明确不做

```text
P5 final report / PoC
P10 旧代码清理
高并发压测
RabbitMQ/Kafka
K8s/HPA
刷脸识别
普通用户标签页直接续接
```

---

# 7. 仍需用户确认的唯一产品项

```text
DAG 展示深度：
当前建议 = 三栏 + 节点 + edge 摘要 + 证据抽屉
不引入完整连线图库。
```

除此之外，技术选型按本文件默认执行：

```text
Flyway
独立测试库
核心工具 strict，非核心 warn
真实 DeepSeek，但不做质量排名
Apple Design 前端
A 宿主机浏览器优先，B noVNC 后续
```

---

# 8. 契约对齐补充（必须并入最终验收）

之前版本遗漏了以下契约级项目，不能视为最终版。

## P2 补充

```text
[ ] P2-08 任务详情字段
         scope
         tree_version
         report_id
         report_kind
         finding_count

[ ] P2-09 任务干预
         POST /tasks/{id}/interventions
         干预请求进入事件/状态机

[ ] P2-10 时间线
         GET /tasks/{id}/timeline
         状态/工具/证据统一时间线

[ ] P2-11 API 契约对齐
         错误格式 trace_id/details
         SSE done 带 state
         字段命名（task_id vs taskId）明确
         任务列表分页

[ ] P2-12 前端任务闭环
         创建/列表/详情/事件/SSE/停止/恢复/报告
         空态/错误态/加载态
```

## P3 补充

```text
[ ] P3-07 Reasoner 输入完整性
         scope
         dead_summary
         tree_digest
         最近决策去重

[ ] P3-08 路由硬过滤
         scope 不允许 → 排除
         preconditions 不满足 → 排除
         只执行 top-k

[ ] P3-09 Prompt 约束
         不注入 97 全量 schema
         只注入 frontier/evidence/最近决策
```

## P4 补充

```text
[ ] P4-10 TargetModel 完整字段
         objects
         workflows
         attack_surface
         evidence_ids

[ ] P4-11 Edge 完整字段
         from/to/type
         precondition/effect
         evidence_ids/confidence
         不把未验证 edge 标为 confirmed

[ ] P4-12 Timeline 与前端来源
         任务详情 timeline
         树只来自 task_tree，不从 events 拼假树

[ ] P4-13 UI Apple Design
         浅色优先
         留白/层级/字体/圆角
         节点/证据抽屉一致
```

## 最终判定

```text
原 P2-01...P2-06 不是完整 P2 标准
原 P3-01...P3-06 不是完整 P3 标准
原 P4-01...P4-09 不是完整 P4 标准
新增 P2-08...P2-12 / P3-07...P3-09 / P4-10...P4-13 全部加入后，
才能称为 P2/P3/P4 全量验收标准。
```

---

# 9. 最终范围确认（重要）

这份标准覆盖的是：

```text
P2 工程闭环
P2-07 AUTH-CAPTCHA 通用登录/注册
P3 推理/路由/工具契约闭环
P4 树/DAG/证据/前端决策闭环
```

明确不包含：

```text
P5 final report / PoC
P10 旧代码/旧业务表
高并发 / 压测 / 队列化
刷脸自动识别
```

因此：

```text
P2/P3/P4 全量 = 工程主线 + AUTH-CAPTCHA
本文件覆盖完整。
```

AUTH-CAPTCHA 不再是设计清单：

```text
[ ] P2-07 必须实现
[ ] 必须人工验收
[ ] 必须有多字段/多步骤/验证码靶场
[ ] 必须有 A 宿主机浏览器窗口
[ ] 必须有 B noVNC 路径
```

另外补充以下契约细节，避免再次漏项：

```text
[ ] P2 报告 API 返回 report_id / kind / markdown
[ ] P2 TaskView 返回 scope / tree_version / report_id / report_kind / finding_count
[ ] P3 DecisionFrame 只允许一个 current_hypothesis
[ ] P3 不允许重复上一 frame 的 next_action
[ ] P3 不输出原始 chain-of-thought
[ ] P4 LLM 不得直接修改 tree JSON，必须经过 TaskTreeService 校验
[ ] P4 前端不得从 events 拼假树，只能读 task_tree
```



---

# 10. 2026-12-08 验收结果

本文件已按逐条 PASS 收口，详细证据见
[P2-P3-P4-ACCEPTANCE-REPORT-2026-12-08.md](P2-P3-P4-ACCEPTANCE-REPORT-2026-12-08.md)。

```text
P2-01 ~ P2-12        PASS   Backend 222 tests / E2E 54 checks
P2-07 AUTH-CAPTCHA   PASS   AI 78 + Backend 35 tests + UI 流程截图 + noVNC 实机
P3-01 ~ P3-09        PASS   AI 63 runtime tests + 真实 DeepSeek 8/8 探针
P4-01 ~ P4-13        PASS   Backend 树/证据门禁测试 + 前端 31 tests + 截图
```

复跑入口：

```text
scripts/with-mvn-lock.ps1                 Backend 全量（含并发安全锁）
scripts/e2e/verify_stack.py               真实栈逐项验收（P2/P3/P4/AUTH）
scripts/e2e/capture_ui.py                 界面与 noVNC 证据截图
```

仍未展开（与第 6 节一致）：

```text
P5 final report / PoC
P10 旧代码清理
高并发 / 压测 / 队列化（DEFERRED:LOCAL）
刷脸自动识别（blocked_biometric）
普通用户标签页直接续接
```
