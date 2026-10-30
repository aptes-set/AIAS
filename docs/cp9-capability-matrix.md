# CP-9 能力矩阵（可视化与报告）

日期：2026-10-30
口径：以实际页面/接口为准；未完成项明确标注。

## 总览

| 子项 | 内容 | 状态 | 实现 |
|---|---|---|---|
| 9.1 队列可视化 | MQ 深度 + 任务状态分布 + 运行中任务 | ✅ | `GET /api/monitor/queue`、`QueueMonitor.vue` |
| 9.2 分支图 | 任务 DAG / 分支图 | ✅（先前交付） | `BranchDag.vue`、`/pentest/{id}/dag` |
| 9.3 专家策略可视化 | 规则层 / 信号层 / 分支权重 | ✅ | `app/agents/strategy.py`、`/pentest/strategy`、`ExpertStrategy.vue` |
| 9.4 报告 | 攻击链 / 证据 / 修复建议导出 | ⏳ 基础导出已有，内容编排待增强 | `ScanReportController`（HTML/PDF/download） |
| 9.5 浏览器 e2e | 登录→三栏→分支图→规划预览 | ✅（先前交付） | `scripts/e2e_frontend.py` |
| 9.6 品牌收口 | 版本号/邮箱/命名统一 | ✅ | 前端 v2.0/v4.0 → **v6.0**；联系邮箱统一 `aptes906@163.com` |

## 9.1 队列可视化

接口 `GET /api/monitor/queue`（登录态，无需额外权限）：

```json
{
  "available": true,
  "queues": [
    {"name":"scan_task_queue","messages":0,"ok":true},
    {"name":"scan_result_queue","messages":0,"ok":true},
    {"name":"scan_task_dlq","messages":0,"ok":true}
  ],
  "taskStats": {"PENDING":0,"RUNNING":0,"SUCCESS":0,"FAILED":18,"STOPPED":5},
  "running": [{"id":1,"taskName":"...","target":"...","progress":42,"updateTime":"..."}],
  "timestamp": 1793326795401
}
```

- 后端 `QueueStatsService`：RabbitMQ `messageCount` 只读探测；MQ 不可达时 `messages=null`，不抛异常。
- 前端 `QueueMonitor.vue`：4 KPI（排队/执行/失败/死信）、3 队列深度、任务状态环形图、运行中任务表；5s 自动刷新（页面不可见时暂停）。
- 路由 `/queue`，菜单「专家工具 → 队列监控」。

## 9.3 专家策略

接口 `GET /api/ai/orchestrator/strategy`（backend 代理 ai 的 `/api/v1/agent/users/{id}/pentest/strategy`）：

- 8 个 family（idor/jwt/oauth/graphql/upload/lfi/deser/business），带 `weight`、`keywords`、`description`；
- 3 层（规则层/信号层/分支层）与匹配优先级 `authz → web → business`；
- 纯只读，不参与执行；实际规划仍由 `planning.plan` 确定性规则完成，LLM 仅兜底。

前端 `ExpertStrategy.vue`：优先级链、family 权重卡（进度条 + 关键词标签）、三层说明；路由 `/strategy`。

## 9.6 品牌收口

- 前端版本字符串统一为 **v6.0**（原 Layout `v2.0`、Landing `v4.0`）；
- 联系方式统一为 `aptes906@163.com`（Landing 页 9 处 mailto/文案）；
- 侧边栏标题 `Sentinel-X v6.0`。

## 9.4 待办（下一轮）

现有能力：报告 HTML 内容、`/download`、`/pdf` 已具备。
缺：把 Finding 的 `attack_chain` / `evidence_ids` / `fix_suggestion` 编排出独立章节（攻击链图、证据引用、修复建议清单），并在前端报告页提供一键导出入口。

## 验证

- ai-platform **936 passed**（新增 strategy 4 例）；
- backend **83 passed**；
- 前端 vitest **15 passed**，`vite build` 成功；
- 浏览器 e2e 6 步全 ok；`/queue`、`/strategy` 截图见 `docs/assets/cp9-queue.png`、`cp9-strategy.png`。
