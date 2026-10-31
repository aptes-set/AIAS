# LLM-Core 7.0 迁移记录（P1–P2）

## 原则

- LLM 是唯一决策者
- 浏览器/工具/证据/审批是 LLM 的感官和执行器
- 确定性代码只做运行时、证据、安全、检查点
- 不允许确定性扫描先于 LLM 决定测试路径
- 不允许预算耗尽冒充“手段穷尽”

## P1：冻结旧主流程

- 分支：`feat/llm-core-7.0`
- 5.0 `ai-platform/app/agent/planner.py` 恢复为默认 LLM 主循环
- 6.0 `Orchestrator` 保留为 legacy/工具，不再作为 AI 测试默认入口

## P2：默认入口切换

前端 `src/api/orchestrator.js` 已切换到核心接口：

| 动作 | 接口 |
|---|---|
| 创建 | `POST /api/ai/pentest/start` |
| 列表 | `GET /api/ai/pentest/tasks` |
| 详情 | `GET /api/ai/pentest/{taskId}` |
| 事件 | `GET /api/ai/pentest/{taskId}/events` |
| 停止 | `POST /api/ai/pentest/{taskId}/stop` |

5.0 planner 使用 `llm.chat_with_tools(messages, ALL_TOOLS)`，不是 JSON 伪工具协议。

## 本轮同时修正

- `continuous` 模式不再 2 小时自动结束
- `NO_PROGRESS_LIMIT=0`，不再 10 步无进展自动结束
- `MAX_TOOL_RESULT` 6000 → 32000，JS/源码能进入上下文
- 浏览器/JS/Canvas 目标要求 `browser_capture` + 实际 JS 读取
- `pending_approval` 在 planner 内真实暂停，等待审批后重试
- 业务模型/假设/证据由 LLM 维护

## 验证

- 核心 API 实测创建任务：
  - `task_id=75f35810108e45b1bc95d4c2b1d9d844`
  - LLM 第 1 步自行选择 `crawl_website`
  - 第 2 步自行选择 `http_request`
  - 第 3 步自行选择 `port_scan`
- 停止接口返回 `state=stopped`
- AI：**1434 passed**
- frontend：18 passed / build OK
- 同一阶段仍保留旧接口，便于回滚

## 下一步

P3：把 browser_capture 的 JS/HAR/DOM/console 真正结构化进 LLM 上下文；P6：fishjoy 回归。

## P3/P5 实跑证据（2026-11-01）

- 核心任务 `task_id=dafd94690add4fe9b9712c4bfe22c5c9`
  - LLM 自行 `fetch_js_content` 读取 `Player.js`
  - LLM 自行识别 RC4
  - LLM 请求 `execute_code`，审批中心出现 `approval_id=11`
  - 批准后 planner 继续，随后自行修正解码算法、请求 `approval_id=12/13`
- 审批 `taskId` 为 UUID 时已映射为稳定 Long，不再退化成 `uuid:execute_code`。
- 新增 `decode_js_strings` 工具，支持 atob/base64 + JS `charCodeAt` RC4；测试用 fishjoy 数组可解出 `DASCTF{...}`。
- 浏览器结果现在带 `domText` / `jsContentSamples`；工具结果上限 32k。
- AI 测试：**1435 passed**。
## P6 实跑进展（2026-11-01）

- 核心 LLM 任务 `6de44553fa5742fe91da35443dcdf027`：
  - LLM 读取 `Player.js`
  - 自动/手动识别两个 RC4 块
  - 触发 `execute_code` 审批 18/19
  - 批准后由 LLM 重建完整 flag：
    - `DASCTF{d91c2bd2d78dfc928169f1f35c88c1a2}`
- 说明 LLM 已能主导“读 JS → 反混淆 → 业务条件 → flag 组合”，不是固定扫描。
- 尚未完成：
  - 自动用 `browser_capture(evaluate)` 改 coin 并捕获 alert
  - 自动提交到 DASCTF challenge
- 因此 P6 仍为进行中，不合并 main。
## P7 报告后处理（2026-11-01）

- `task_registry.mark_done` 调用 `augment_report`。
- 保留 LLM 正文；缺 `## 五位一体分析` 时追加：
  - 攻击面：工具/交换 ID
  - 数据流：不足时 `insufficient_data`
  - 代码审计：是否读取 JS
  - 业务与心理：用户意图
  - 证据链：flag 候选/假设数
- 测试：`tests/test_llm_core_report.py`；全量 **1437 passed**。
## P4 工具编排（2026-11-01）

- 首轮只给 LLM 核心工具：浏览器、JS、HTTP、执行、解码、证据、CTF。
- 新增 `tool_search`：按能力发现完整 80+ 工具，planner 动态追加 schema。
- 实测 tool_search：
  - `k8s` -> `k8s_api_check`
  - `jwt` -> `decode_jwt`, `jwt_analyze`
  - `browser` -> `browser_capture`
  - `ctf` -> 5 个 CTF 工具
- 实测核心任务仍自行选择 `crawl_website` / `http_request`。
- 全量测试 **1437 passed**。