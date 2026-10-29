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

## P1 第二轮（已修，2026-10-30 晚）

| # | 问题 | 修复 |
|---|---|---|
| 12 | ai-platform 直连无鉴权 | 新增 `app/internal_auth.py` 中间件：`AI_REQUIRE_INTERNAL_TOKEN=1` 时校验 `X-Internal-Token`（常量时间比较），`/health` 等豁免，未配置 fail-closed 503；compose 默认开启；backend 的 AiServiceClient / AgentProxyService 全部转发该头 |
| 13 | execute_code 沙箱无网络隔离 | rlimit（CPU/内存/文件/进程）+ setsid + 检测 `unshare -n`（可用则隔离，不可用则结果标 `network_isolated=false`）；`SANDBOX_STRICT=1` 时无隔离直接拒绝；HTTP(S)_PROXY 指向黑洞 |
| 14 | Crawler 请求线程 90s 轮询 | 降到 15s（避免线程耗尽） |
| 15 | 登录失败只提示不阻断 | 登录前检查 `login:fail:*`，>=5 次直接拒绝（5 分钟窗口） |
| 16 | 前端 token 存 localStorage / 无 CSP | 全部改为 sessionStorage（`view_mode` 偏好保留 localStorage）；nginx 增加 CSP + Permissions-Policy（镜像内与部署仓 `nginx/nginx.conf` 双份） |
| 17 | tool_server 非常量时间比较 / 任意 fs 扫描 | `hmac.compare_digest`；trivy fs/config 限制在 `TRIVY_FS_ALLOWLIST`（默认 /app,/tmp） |
| 18 | backend 14 个存量单测失败 | 测试夹具补默认 AI 配置、补齐 postForJson 3 参 mock；新增 `src/test/resources/application.properties` 提供测试密钥；**83/83 通过** |

## 仍未修（P1/P2，建议下一轮）

1. **沙箱仍未做容器级强隔离**：当前是进程内 rlimit + 可选 netns；没有 gVisor/Firecracker，
   若要防"被扫页面 prompt injection → 容器 RCE"，应把 execute_code 换成独立容器执行器。
2. ~~Crawler 90s 轮询~~（已降到 15s；彻底方案是改异步任务）。
3. ~~登录失败不阻断~~（已加 5 次锁定）；密码策略仍 min=6，建议提高。
4. ~~token localStorage / 无 CSP~~（已改 sessionStorage + CSP）；报告 HTML 仍走 sandbox iframe（保留）。
5. `tool_server` 仍绑 0.0.0.0（容器网络必需，端口未对外发布）；~~常量时间比较 / 任意 fs~~ 已修。
6. `.env` 同目录明文 SQL 备份；`deploy.sh` `source .env` 可执行 `$()`。
7. ~~backend 14 个存量单测失败~~ 已修：83/83 通过。

## 验证

- 全新 MySQL：32 表、`utf8mb4_unicode_ci`、admin 占位 + `must_change_password=1`、`user_role` 正常。
- 生产栈：`reset-admin-password.ps1` 后 backend 日志出现「已完成 BCrypt 重哈希」，DB 中为 `$2a$10$` 60 字符。
- API 登录：`POST /api/auth/login` 返回 200 + access/refresh token。
