# 安全策略

## 支持的版本

| 版本 | 状态 | 支持截止 |
|---|---|---|
| 5.0.x | 当前 | 持续 |
| 4.0.x | 维护 | 2027-01-01 |
| < 4.0 | 停止 | — |

## 漏洞披露流程

**请不要在 GitHub/Gitee Issues 公开披露安全漏洞。**

1. 发送邮件至 `security@example.com`（部署时替换为实际地址）
2. 邮件标题：`[SECURITY] 简要描述`
3. 内容包含：
   - 影响的版本
   - 复现步骤（最小化）
   - 影响评估（机密性/完整性/可用性）
   - 建议修复方案（可选）
4. 我们会在 **3 个工作日内** 确认收到
5. 修复窗口：**高危 7 天 / 中危 30 天 / 低危 90 天**
6. 修复后致谢披露者（匿名可选）

## 安全配置要求（生产部署）

| 变量 | 要求 |
|---|---|
| `JWT_SECRET` | ≥ 32 字节随机值，`openssl rand -base64 64` |
| `MYSQL_ROOT_PASSWORD` | 强随机，禁止 `root` / `123456` |
| `AI_CONFIG_ENCRYPT_KEY` | 32 字节 Base64，`openssl rand -base64 32`，**backend 与 ai-platform 必须一致** |
| `INTERNAL_API_TOKEN` | ≥ 32 字节随机，`openssl rand -hex 32` |
| `CORS_ALLOWED_ORIGINS` | 收敛为具体域名，禁止 `*` |
| `PAYMENT_CALLBACK_KEY` | 接入真实支付渠道时必须设置 |

`InsecureConfigWarner` 启动时自检，命中默认值会 ERROR 日志；设置 `security.enforce-strict-config=true` 可拒绝启动。

## 已知风险与缓解

| 风险 | 缓解 |
|---|---|
| Playwright 在 2 核 3.5G 环境内存不足 | 严格串行 `BROWSER_MAX_INSTANCES=1`，`mem_limit: 550m`，`shm_size: 256m` |
| 证据表增长过快 | `EVIDENCE_BODY_MAX_BYTES` 限制单条 body，定期清理 |
| AI 配置密钥丢失 | 密钥存环境变量，与数据分离；轮换用 `AiConfigKeyRotationRunner` |
| 五维假设质量下降 | 保留人工兜底：用户可提供提示词 |
| 验证码暂停超时 | 默认 5 分钟，超时自动 `failed`，前端提示 |

## 安全测试授权

本系统仅用于**授权渗透测试**。未授权使用属违法行为。使用前请确认：
- 有目标资产所有者的书面授权
- 测试范围、时间窗口、禁止操作已明确
- 有应急停止机制
