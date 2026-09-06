# AI 黑盒数据流追踪使用指南（模块三）

## 概述

AI 黑盒数据流追踪让 AI 读取网页内容理解业务，追踪关键参数在浏览器数据流中的传递
路径，把"渗透测试工程师人脑追踪参数"的过程转化为**可计算的数据流模型**：

```
浏览器捕获 → 关键词语义标注 → 数据流图构建 → AI 越权推理 → 黑盒测试自动执行 → AI 复核
```

## 1. 数据流捕获（扫描引擎）

`sentinel-x-engine/core/dataflow_capture.py`：

- Playwright 无头浏览器访问目标（支持 Token/Cookie 授权态注入）；
- 注入 JS Hook 捕获全部 Fetch/XHR：`url / method / headers / params /
  response_status / response_body_sample / trigger_page / timestamp`；
- 凭证脱敏：`Authorization`、`Cookie` 等敏感头即刻打码为 `Bearer ***`；
  响应体中 `token=xxx` 等字段值掩码；
- 并发限制：同时打开的浏览器数受 `DATAFLOW_CAPTURE_CONCURRENCY`（默认 2）约束；
- 优雅降级：Playwright 未安装时回退离线模式（调用方注入 `captured_requests`），
  不阻断扫描主流程。

## 2. 关键词提取与语义标注（AI 中台）

`POST /api/v1/extract-keywords`（后端代理 `/api/ai/extract-keywords`）：

```json
{"keywords": [
  {"name": "order_id", "type": "resource_id", "risk_level": "high", "evidence": "URL 参数，可能用于数据库查询"},
  {"name": "token", "type": "session_credential", "risk_level": "none"},
  {"name": "bill_no", "type": "business_ref", "risk_level": "medium"}
]}
```

类型枚举：`resource_id / session_credential / business_ref / state_field / pii /
identity_field / other`。

## 3. 数据流图构建（扫描引擎）

`core/dataflow_graph.py` 把请求构建为有向图（节点 = 页面/接口，边 = 请求）：

- `keyword_requests(kw)`：关键词出现在哪些请求；
- `endpoints_receiving_resource_ids()`：哪些接口接收了资源型 ID；
- `keyword_flow(kw)`：参数从哪个页面出发、流经哪些接口；
- `to_ai_payload(keywords)`：输出 AI 中台要求的 `{nodes, requests, keywords}`。

## 4. AI 数据流推理（AI 中台）

`POST /api/v1/analyze-dataflow`：

```json
{"risk_findings": [{
  "param": "order_id", "endpoint": "GET /api/order/detail", "risk_type": "idor",
  "confidence": 0.82,
  "reasoning": "order_id 作为资源标识符直接传入，响应包含其他用户的手机号，推测服务端未做归属校验",
  "test_suggestion": "替换 order_id 为其他值，观察响应是否包含不同用户数据"
}]}
```

## 5. 黑盒测试执行器（扫描引擎）

`core/ai_blackbox.py` + `AuthorizedPentestEngine.ai_blackbox_test`：

1. 接收 AI 推理的测试建议（`risk_findings`）；
2. 构造"替换资源 ID"的测试 URL（查询参数 / 路径尾部数字 / UUID 相邻值替换）；
3. 复用授权/匿名双会话执行四段对照（必然不存在基线 → 授权态替换 ID → 匿名态对照），
   自动收集响应差异；
4. 调用 AI `assess-authz` 复核结论（fail-open）。

## 一键串联

扫描任务 options 开启即走完整链路：

```json
{
  "scanType": "authorized_pentest",
  "options": {
    "enable_ai_dataflow": true,
    "token": "<授权态凭证>",
    "psychology_profile": { "...": "模块四画像输出（可选，用于测试优先级排序）" },
    "ai_blackbox_max_tests": 10
  }
}
```

也可只注入预推理结果跳过捕获/推理：`options.ai_test_suggestions = [...]`；
离线环境可注入 `options.captured_requests = [...]`。

## 前端入口

漏洞详情页 →「数据流分析」标签页：粘贴捕获请求（可填示例）→ 本地简化数据流图
（页面 → 接口边表，资源 ID 高亮）→ 一键关键词标注 → AI 数据流推理（风险发现 +
测试建议）。

## 测试

`sentinel-x-engine/test_dataflow_blackbox.py`：11 个单元测试 + 1 个集成测试
（本地 aiohttp mock 站点全链路验证 IDOR 检出）。运行：`python test_dataflow_blackbox.py`。
