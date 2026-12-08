# 未完成项与验收状态（2026-12-08 收口后）

- 日期：2026-12-08
- 结论：**P2 / P3 / P4 + AUTH 已按验收文档收口**
- 完整证据：[P2-P3-P4-ACCEPTANCE-REPORT-2026-12-08.md](P2-P3-P4-ACCEPTANCE-REPORT-2026-12-08.md)
- 标准原文：[P2-P3-P4-DEFINITION-OF-DONE.md](P2-P3-P4-DEFINITION-OF-DONE.md)

---

## 标记说明

```text
[DONE]                 已完成并有测试/真实链路验证
[HUMAN-OPTIONAL]       自动化已跑通，仅剩人眼确认视觉偏好
[DEFERRED:P5]          依赖 P5 证据/PoC/报告语义
[DEFERRED:LOCAL]       当前 Windows 本地环境不做
[P10]                  旧代码/旧业务表清理
```

---

## P2（DONE）

```text
[DONE] P2-01 Flyway 接管 V19~V23，空库自动建表，重复启动幂等
[DONE] P2-02 测试独立库 aias_test + 按 task_id 精确清理 + 主库零残留
[DONE] P2-03 stop → incomplete 报告、重复 stop 同一份、写入重试、唯一约束
[DONE] P2-04 SSE since / Last-Event-ID / id-event-data / 终态 done(state)
[DONE] P2-05 tree/frontier/attack-chain/evidence/findings 归属校验，内部 API 走 token
[DONE] P2-06 running → waiting_user/captcha/credential/approval/login + 事件 + resume
[DONE] P2-08 TaskView: scope/treeVersion/reportId/reportKind/findingCount
[DONE] P2-09 interventions（note/hint/pause/resume 走状态机，事件入时间线）
[DONE] P2-10 timeline 合并事件 + 证据表 + finding
[DONE] P2-11 错误 trace_id/details、分页、SSE done state、字段命名统一
[DONE] P2-12 前端任务闭环（创建/列表/详情/事件/SSE/停止/恢复/报告 + 空态/错误态/骨架）
```

## P2-07 AUTH-CAPTCHA（DONE）

```text
[DONE] Adapter v2：steps、9 种字段类型、label/label_orig、captcha 刷新、send_code 冷却、transitions
[DONE] 任务绑定 challenge/submit/send-code/captcha-refresh，跨任务 403
[DONE] 多步骤状态机 + 失败可重试 + 步骤字段动态渲染
[DONE] blocked_biometric（状态 + 横幅 + 浏览器接管）
[DONE] 模式 A：宿主机 browser-helper（task 绑定、biometric 检测）
[DONE] 模式 B：noVNC 容器实机启动，helper/noVNC 均可用（截图 17-novnc-mode-b.png）
[DONE] 密码红线：不落盘/不写事件/不进日志/不回显；浏览器模式密码不经后端
[DONE] 不自动点“发送验证码”、不自动识别图形验证码
[HUMAN-OPTIONAL] 视觉偏好人眼复核（截图已生成：09~13、15、17）
```

## P3（DONE）

```text
[DONE] P3-01 97 工具 input/output schema + 最小 fixture
[DONE] P3-02 Executor 输入校验；核心工具 strict / 非核心 warn + 事件
[DONE] P3-03 真实 DeepSeek 8 能力探针（docs/P3-03-REAL-PROBES.md）
[DONE] P3-04 history 去重 + 前后对比基线（docs/P3-04-DUPLICATE-BASELINE.md）
[DONE] P3-05 unknown 语义（不触发 dead）
[DONE] P3-06 Redis worker lease（第二个 worker 不可抢、完成释放、异常 fail-open 告警）
[DONE] P3-07 context：scope/dead_summary/tree_digest/决策去重/上一动作
[DONE] P3-08 路由硬过滤：capability/domains/preconditions/read_only/max_risk/top-k
[DONE] P3-09 Prompt 白名单，不注入 97 全量 schema
```

## P4（DONE）

```text
[DONE] P4-01/P4-10 TargetModel 全字段 + sources 溯源 + needs_browser
[DONE] P4-02/P4-05 假设生成、3 次无证据 dead + pivot、Reasoner 不选 dead
[DONE] P4-03/P4-11 Attempt/Edge 完整字段，未验证 edge 不 confirmed
[DONE] P4-04 Frontier 排序 top-5，仅 open/verifying
[DONE] P4-06 Evidence Gate：evidence 必须属于当前 task，自动 confirmed 只认显式 verified
[DONE] P4-07 DecisionBoard 三栏 + 节点 + edge 摘要 + 证据抽屉
[DONE] P4-08 tree version 冲突可读、不静默覆盖
[DONE] P4-09 组件测试 + 真实浏览器截图
[DONE] P4-12 timeline 与前端来源（树只读 task_tree/attack-chain）
[DONE] P4-13 Apple Design（浅色/留白/圆角/层级/动效一致）
```

---

## P0（2026-12-08 收口，见 P0-DEPLOY-CONTRACT-2026-12-08.md）

```text
[DONE] P0-1 空 volume 部署：Flyway 唯一 schema 来源 + AdminAccountInitializer 自举（16/16）
[DONE] P0-2 已删 API 404 / 方法不支持 405（实栈 + 单测双验证）
[DONE] P0-3 engine-tools 进默认 compose（healthy + AI 可探活）
[DONE] P0-4 删除破坏性 init.sql / 90-admin-user.sh / apply-migrations.ps1
```

## 仍未做（与本轮范围一致）

```text
[DEFERRED:P5]     最终报告正文、完整 PoC、verified finding 最终门禁
[DEFERRED:LOCAL]  高并发 / 压测 / 队列化；多 worker 会话共享（改 Redis）
[P10]             旧 AI 源码、旧业务表迁移
[LEGACY]          AI 全量 pytest 中 56 项历史失败（cp5/cp6 旧 API、engine 集成、
                  Redis 锁配置等），本轮未改这些模块；本轮相关子集 141 项全绿
```

---

## 验证码人工验收（已升级为自动化 + 可选人眼复核）

### 自动化（已跑通）

```powershell
cd D:\projects\AIAS
python scripts\e2e\verify_stack.py     # 54/54，含 P2-07 全流程
python scripts\e2e\capture_ui.py       # 生成 docs/evidence/screenshots/*
```

```text
1. /ai-scan 或任务创建 mode=login → challenge → waiting_login（显示登录页 URL + 动态字段）
2. 第一步账号密码 → 第二步出现邮箱码 + 图形验证码 + 安全问题 + 邀请码
3. 手动点“发送验证码” → 30s 倒计时；重复点击被禁用/429
4. 错误邮箱码 → 仍等待、可重试（截图 12）
5. 刷新图形码 + 正确信息 → auth_completed + local_login + session 证据 + running（截图 13）
6. 跨任务复用 session_token → 403
7. 刷脸站点 → blocked_biometric + 浏览器接管（截图 15）
```

### 可选人眼复核

```text
打开 docs/evidence/screenshots/ 下 09~13、15、17，确认：
- 验证码图片清晰、可刷新
- 中文/原始 label 同显
- 倒计时与禁用状态正确
- 错误提示可读、无密码回显
- noVNC 窗口里能实际输入（模式 B）
```

---

## 复跑命令

```powershell
cd D:\projects\AIAS
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\with-mvn-lock.ps1 -B test

cd ai-platform
python -m pytest tests/test_runtime_p3.py tests/test_runtime_p4.py `
  tests/test_runtime_p3_contract.py tests/test_runtime_p4_contract.py `
  tests/test_tool_contracts_97.py -q
python -m pytest (Get-ChildItem tests/test_auth_*.py).FullName -q

cd ..\frontend
npm test
npm run build

cd ..
python scripts/e2e/verify_stack.py
python scripts/e2e/capture_ui.py
```
