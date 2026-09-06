# Sentinel-X 平台自身安全测试清单

> 对平台自身（frontend/backend/engine 及部署设施）的安全验证要点。授权范围内执行。

## 1. 认证与会话

- [ ] JWT 密钥强度：`JWT_SECRET` ≥ 32 字节随机值；弱密钥可伪造 token（用 jwt-cli 篡改 payload 验证签名拒绝）。
- [ ] Access token 过期生效：`JWT_ACCESS_EXPIRE` 到期后请求返回 401（curl + 时钟推进或缩短过期时间验证）。
- [ ] Refresh token 轮换与单设备绑定：旧 refresh token 使用一次后失效；踢旧设备后旧 access token 立即失效（撤销版本机制）。
- [ ] 登录防爆破：连续错 5 次触发锁定/限速（Redis 计数），用 Hydra/Burp Intruder 验证速率限制。
- [ ] 验证码不可绕过：不带 captchaId / 复用已用 captchaId 调用 `/api/auth/login` 应失败。
- [ ] 强制改密：`must_change_password=1` 用户登录后，访问业务接口不受阻但前端强制跳转；确认后端对敏感接口是否需要额外拦截（当前实现为前端引导，评估是否需后端硬约束）。

## 2. 越权（重点）

- [ ] 水平越权：用户 A 的 token 访问用户 B 的资产/漏洞/任务/报告/图谱接口（遍历 `/api/assets/{id}`、`/api/vulns/{id}`、`/api/vulns/{id}/evidence-graph`、`/api/vulns/{id}/business-logic-analysis`），应返回 30001/404 类错误。
- [ ] 垂直越权：普通用户 token 调用管理接口（`/api/admin/*` 对应的用户/角色/权限管理接口），应 403。
- [ ] 批量接口归属校验：`PUT /api/assets/batch-group` 提交他人资产 ID + 他人分组 ID，验证返回更新数为 0 或报错。
- [ ] 工具：Burp Suite Authz 插件 / Autorize，或自写脚本双账号对比响应。

## 3. 注入类

- [ ] SQL 注入：对列表接口的 keyword/level/status 参数注入（`' OR '1'='1`、`sleep(5)`），MyBatis-Plus QueryWrapper 参数绑定应天然防御；用 sqlmap 以登录态点验。
- [ ] 排序/分页参数注入：pageNum/pageSize 传非数字与超大值（10^9），后端 max-limit 500 拦截。
- [ ] 命令注入：确认后端不拼接用户输入执行系统命令（聚焦报告导出、导入功能）。

## 4. XSS 与文件

- [ ] 漏洞名称/描述/导入数据中的存储型 XSS：列表页与报告页是否转义（Element Plus 默认转义文本节点，重点核查报告 HTML 渲染路径与 iframe srcdoc）。
- [ ] 报告模板 CSS 注入：模板 cssStyle 含 `</style><script>` 的逃逸尝试——确认仅用于 sandbox iframe（无 allow-scripts）且导出 PDF 路径的 HTML 清洗（jsoup）策略。
- [ ] 导入接口（资产/漏洞批量导入）字段长度与内容校验、批量上限。

## 5. CSRF / SSRF / 头安全

- [ ] CSRF：JWT 走 Authorization 头（非 Cookie），天然免疫经典 CSRF；确认未引入 Cookie 会话。
- [ ] SSRF：扫描目标输入为内网地址/云元数据地址（169.254.169.254）时引擎的防护策略——按需补充目标黑名单（127.0.0.1、169.254.0.0/16、10.0.0.0/8 等）。
- [ ] 响应头：HTTPS 站点 HSTS / X-Frame-Options / nosniff / Referrer-Policy（nginx.conf 已配置，用 securityheaders.com 或 curl -I 验证）。
- [ ] CORS：`CORS_ALLOWED_ORIGINS` 为具体域名；`Origin: https://evil.com` 的预检请求被拒。

## 6. 引擎与沙箱

- [ ] 插件沙箱逃逸尝试：在测试插件中 `open('/etc/passwd')`（POSIX RLIMIT_AS + 子进程隔离）、申请 1GB 内存（psutil 监控终止）、死循环（超时 kill）、fork 炸弹（进程数限制评估）。
- [ ] MQ 消息伪造：无凭据向 `scan_result_queue` 发布伪造结果（RabbitMQ 密码策略 + vhost 权限最小化）。
- [ ] 扫描目标逃逸：任务 target 改写为引擎所在宿主机/内网服务的探测（与 SSRF 同源，需目标白名单/黑名单策略）。

## 7. Docker 与基础设施

- [ ] 镜像扫描：`docker scout cves` 或 `trivy image sentinel-x/backend:3.0`，高危 CVE 清零或留档豁免。
- [ ] 容器配置：backend/engine 非 root（`docker exec ... id -u` 验证）；数据库/Redis/MQ 无宿主机端口；Redis 已设 requirepass。
- [ ] 密钥管理：`.env` 不入 Git（`git check-ignore .env` 验证）；镜像内无硬编码凭据（trivy secret 扫描 / gitleaks）。
- [ ] TLS：自签名证书仅限测试；生产用 SSL Labs 评级 ≥ A。
- [ ] MySQL 最小权限：业务账号 `sentinel` 不应拥有 DROP DATABASE 等权限（可按需收紧）。

## 8. 审计与日志

- [ ] 敏感操作有 operation_log 记录（登录、改密、删除、批量操作）。
- [ ] 日志中不出现明文密码/token（grep 后端日志验证）。
- [ ] 登录失败日志含 IP 与用户名，便于溯源。
