# Sentinel-X API 说明（4.0 新增商业化与 AI 接口）

> 既有接口（认证/资产/任务/漏洞/报告/AI 五维分析等）见各控制器源码注释与
> `docs/` 既有文档；本页记录 4.0 商业化新增接口。

## 1. AI 模型目录

### GET /api/ai/models（登录用户）
当前可选模型 + 余额。
```json
{
  "code": 200,
  "data": {
    "models": [
      {"provider": "deepseek", "model": "deepseek-chat", "displayName": "DeepSeek Chat",
       "price": 1.0, "status": "enabled", "description": "高性价比通用对话与代码分析"}
    ],
    "balance": 100.0
  }
}
```

### 管理端（system:user:manage 权限）
| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/ai/models/admin/all` | 全量模型目录 |
| POST | `/api/ai/models/admin` | 新增模型（provider/model/price 必填） |
| PUT | `/api/ai/models/admin/{id}` | 调价/启停/改描述 |
| DELETE | `/api/ai/models/admin/{id}` | 删除模型 |

## 2. 钱包

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/wallet/balance` | 余额/累计充值/累计消费/充值汇率 |
| GET | `/api/wallet/transactions?page=&size=` | 流水分页（recharge/consume/refund/grant，含 balance_after） |
| POST | `/api/wallet/recharge` | 充值下单 `{channel: "wechat"|"alipay", amount}` → 订单（真实渠道接入前无 payUrl） |
| POST | `/api/wallet/mock-pay` | 模拟支付 `{outTradeNo}`（生产开关关闭后 404 语义拒绝） |

## 3. 支付回调

### POST /api/payment/callback/{channel}（公开，渠道服务器调用）
- `channel` ∈ wechat / alipay；
- 验签：`X-Signature` Header = `hex(HmacSHA256(callbackKey, 原始报文))`；
  `PAYMENT_CALLBACK_KEY` 未配置时**一律拒绝**；
- 报文约定（渠道适配层负责转换）：
```json
{"out_trade_no": "SN17152345678901234", "trade_status": "success", "channel_trade_no": "..."}
```
- 幂等：重复通知零副作用；成功应答 `{"result": "success"}`。

## 4. AI 调用计费字段（全 /api/ai/** 生效）

所有 AI 代理接口的响应自动附加：
```json
{
  "...": "原有业务字段",
  "usage":  {"prompt_tokens": 812, "completion_tokens": 344},
  "billing": {"provider": "deepseek", "model": "deepseek-chat",
              "inputTokens": 812, "outputTokens": 344,
              "creditsCharged": 1.1560, "balance": 98.8440}
}
```
余额不足时返回 `code=21001`（积分余额不足，请先充值）。

### POST /api/ai/chat 模型选择
请求新增可选字段：`{"provider": "deepseek", "model": "deepseek-chat"}`；
缺省走平台默认模型。

## 5. AI 中台直连接口（服务间）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/v1/models` | Provider 目录（含凭据配置状态，不含密钥） |
| POST | `/api/v1/chat` | RAG 问答（支持 provider/model 覆盖，响应含 usage） |
| 其余 | `/api/v1/**` | 五维分析接口不变 |

## 6. 错误码增量

| code | 含义 |
| --- | --- |
| 21001 | 积分余额不足 |
| 21002 | 订单不存在或状态不允许 |
| 21003 | AI 模型不存在或已停用 |
| 21004 | 支付渠道未配置/回调验签失败 |
