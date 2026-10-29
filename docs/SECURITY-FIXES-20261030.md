# 安全修复记录（2026-10-30 审计后）

来源：全仓只读审计（P0 4 / P1 10 / P2 16）。本文件记录**已修**与**未修**，避免"修了但没人知道"。

## P0（已修）

| # | 问题 | 修复 |
|---|---|---|
| 1 | `mysql/init.sql` 硬编码 admin BCrypt 哈希 + `must_change_password=0`；`90-admin-user.sh` 的 `ON DUPLICATE KEY UPDATE` 只更新 username，随机密码永远不生效 | 删除 init.sql 中的 admin 种子行；90 脚本改为 `password=VALUES(password), status=1, deleted=0, must_change_password=1`；`user_role` 种子改为按 `username='admin'` 查询真实 id；新增 `reset-admin-password.ps1/.sh`。已用全新 MySQL 容器验证：占位写入 → backend 重哈希 → 登录 200 |
| 2 | `InternalTokenFilter` token 为空时 fail-open；内部接口 permitAll，配合 crawler SSRF | 过滤器改 **fail-closed**（503 `INTERNAL_TOKEN_NOT_CONFIGURED`） |
| 3 | `application.yml` 内置 JWT 默认密钥 | 移除默认值，改为 `${JWT_SECRET}`（未配置则无法签发 token） |
| 4 | `.env.example` 空值 + deploy 只替换 `ChangeMe_` → 空 DB/Redis/JWT 密钥 | 示例改为 `ChangeMe_*`；deploy.ps1/sh 同时替换空值与 `ChangeMe_` |

## P1（已修）

| # | 问题 | 修复 |
|---|---|---|
| 5 | 改密后不强制下线 | `UserCenterController` 改密后调用 `forceLogoutById` |
| 6 | 撤销 TTL 30min < access token 24h | TTL 改为 86400s，与 token 对齐 |
| 7 | `AdminUserController.list` 返回 BCrypt 哈希 | 返回前 `setPassword(null)` |
| 8 | `90-admin-user.sh` 拼接不转义、打印初始密码 | 单引号转义；移除明文日志 |
| 9 | `fix.sql` 把 admin 密码置空导致永久锁死 | 删除该语句，改为指向重置脚本；注释改 UTF-8 |
| 10 | `migration/V8` 用 `utf8mb4_0900_ai_ci`，与 init 全库 `unicode_ci` 冲突 | 5 处统一为 `utf8mb4_unicode_ci` |
| 11 | 注册 / AI 默认配置多步写库无事务 | 加 `@Transactional(rollbackFor = Exception.class)` |

## 仍未修（P1/P2，建议下一轮）

1. **ai-platform 直连无鉴权 + execute_code 沙箱无网络隔离**（唯一可升级为容器 RCE 的链路）。
   需要：内部 token 校验中间件、`sandbox` 加 `network=none`/只读 rootfs/非 root。
2. `CrawlerSyncService` 请求线程内 90s 轮询（线程耗尽）。
3. 登录失败计数只提示不阻断；密码策略 min=6。
4. 前端 token 在 localStorage、无 CSP；报告 HTML 走 sandbox iframe（已缓解）。
5. `tool_server` 绑 0.0.0.0、非常量时间比较、trivy 任意 fs target。
6. `.env` 同目录明文 SQL 备份；`deploy.sh` `source .env` 可执行 `$()`。
7. backend 存量单测 14 个失败（`AiProxyControllerTest` 13 + `contextLoads` 1），
   在未改动代码的 HEAD 上同样失败，属测试夹具问题，不是本次改动引入。

## 验证

- 全新 MySQL：32 表、`utf8mb4_unicode_ci`、admin 占位 + `must_change_password=1`、`user_role` 正常。
- 生产栈：`reset-admin-password.ps1` 后 backend 日志出现「已完成 BCrypt 重哈希」，DB 中为 `$2a$10$` 60 字符。
- API 登录：`POST /api/auth/login` 返回 200 + access/refresh token。
