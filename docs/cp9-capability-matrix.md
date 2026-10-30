# CP-9 能力矩阵（可视化与报告）

日期：2026-10-30
口径：以实际页面/接口为准；未完成项明确标注。

## 总览

| 子项 | 内容 | 状态 | 实现 |
|---|---|---|---|
| 9.1 队列可视化 | MQ 深度 + 消费者 + 任务状态分布 + 运行/失败任务 | ✅ | `GET /api/monitor/queue`、`QueueMonitor.vue` |
| 9.2 分支图 | 任务 DAG / 分支图 | ✅（先前交付） | `BranchDag.vue`、`/pentest/{id}/dag` |
| 9.3 专家策略可视化 | 规则层 / 信号层 / 分支权重 | ✅ | `app/agents/strategy.py`、`/pentest/strategy`、`ExpertStrategy.vue` |
| 9.4 报告 | 攻击链 / 证据 / 修复建议导出 | ✅ | `ScanReportServiceImpl` 新增三章节 + 仅 Finding 任务可出报告；前端 PDF/HTML 双下载 |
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
- 前端 `QueueMonitor.vue`：4 KPI（排队/执行/失败/死信）、3 队列深度 + 消费者数、任务状态环形图、运行中任务表、最近失败任务表；5s 自动刷新（页面不可见时暂停）。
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

## 9.4 报告增强（已完成）

- 报告 HTML 新增三个章节：**攻击链**（按 finding 渲染有序步骤）、**修复建议**（按漏洞类型去重）、**证据引用**（evidence_ids + 位置 + PoC 片段，超长截断）。
- **修复功能缺口**：AI 渗透任务只有 Finding 没有 `result_json` 时，原逻辑直接 40002 拒绝出报告；现在允许「仅 Finding」出报告，并在报告里注明「无原始扫描结果 JSON」。
- 前端报告页新增「下载 HTML」（原有 PDF 保留）。
- 实测：task 36（1 条 Finding、无 result_json）生成报告成功，HTML 同时包含三章节。

## 验证

- ai-platform **939 passed**（strategy 5 例 + authRef 提示 2 例）；
- backend **83 passed**；
- 前端 vitest **15 passed**，`vite build` 成功；
- 浏览器 e2e 6 步全 ok；`/queue`、`/strategy` 截图见 `docs/assets/cp9-queue.png`、`cp9-strategy.png`。
