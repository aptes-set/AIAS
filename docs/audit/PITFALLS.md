# AIAS / Sentinel-X 踩坑记录

> 格式：现象 / 根因 / 修复 / 防回归 / 证据。按时间倒序。
> 用途：避免后续升级、部署、测试重复踩坑。

## 1. 前端 Docker npm 构建失败
- **现象**：`npm install`/`npm ci` 在 node:20/22 alpine/slim 内报 `npm error Exit handler never called`，或 `vue-tsc: not found`。
- **根因**：npm 在该网络/镜像组合下异常退出；依赖安装不完整。
- **修复**：部署改为 host `npm ci && npm run build` + `Dockerfile.runtime`；源码 Dockerfile 已改 `npm ci`，留待 CI 稳定环境验证。
- **防回归**：CI 固定 Node/npm 版本；构建后 `test -x node_modules/.bin/vue-tsc`；保留 runtime 镜像兜底。

## 2. AIAS 迁移后 preflight DB 全空
- **现象**：`db_tables/db_collation/db_admin` 全部 `[FAIL]`，但手工 mysql 查询正常。
- **根因**：`preflight.ps1` 的 `# 5. 数据库` 注释行与 `$mp = ...` 被写在同一行，`$mp` 从未执行；后续 `MYSQL_PWD` 为空。
- **修复**：preflight 用容器内 `$MYSQL_ROOT_PASSWORD` 执行 mysql；DB 名改 `aias`。
- **防回归**：preflight 必须 ALL GREEN；不要把变量赋值写在注释行。

## 3. PowerShell 输出重定向损坏 mysqldump
- **现象**：`docker exec ... mysqldump > dump.sql` 后再导入报 `ASCII '\0' appeared`。
- **根因**：Windows PowerShell 对 native stdout 做文本编码/换行转换，二进制 dump 被破坏。
- **修复**：用 `cmd /c "docker exec ... > dump.sql"`，或容器内 dump/import；导入加 `--binary-mode`。
- **防回归**：导入前检查文件头 `-- MySQL dump`，并校验 38 表。

## 4. Compose 改名后网络/卷不匹配
- **现象**：新 project `aias` 启动时网络被旧 project 占用；卷名变成 `aias_*` 后旧数据不可见。
- **根因**：compose project name 改变会改变默认卷前缀；网络是共享资源。
- **修复**：网络标记 `external: true`；卷显式 `name: aias_*`；先复制旧卷 `sentinel-x_*` 到新卷，再启新栈。
- **防回归**：升级前 dump + volume copy；旧卷/旧镜像保留；bootstrap 检查网络/卷。

## 5. 登录 500：JSON 被 PowerShell 破坏
- **现象**：`curl -d $body` 登录返回 500，日志 `JsonParseException: Unexpected character ('u')`。
- **根因**：PowerShell 变量/引号处理导致 JSON 丢双引号。
- **修复**：JSON 写入文件，`curl --data-binary @file`；需要验证码时从 Redis 取 `captcha:<id>`。
- **防回归**：API smoke 用文件 body 或 Python httpx，不拼 PowerShell 字符串。

## 6. 审批策略只返回合成 id
- **现象**：高风险工具返回 `pending_approval`，但 MySQL 没有审批行，批准后也无法续跑。
- **根因**：旧 `ApprovalPolicy` 只返回 `task:tool` 合成 id，不调用后端。
- **修复**：调用 `create_approval` 落库；payload 带 args + planHash；续跑注入 approved/once 上下文。
- **防回归**：`test_approval_policy_create.py`、`test_approval_resume.py`、MySQL 行验证。

## 7. 只读 ROE 被 POST 绕过
- **现象**：只读任务仍可 `http_request` POST/PUT/PATCH，`raw_http` 也可绕。
- **根因**：`ReadOnlyPolicy` 只看 ToolSpec 的 `side_effects`，HTTP 工具统一标 `read`。
- **修复**：只读时按实际 method 拦非 GET/HEAD/OPTIONS/TRACE；`raw_http` 整类拒绝。
- **防回归**：`test_read_only_policy.py` 覆盖 POST/PUT/PATCH/raw_http。

## 8. BudgetPolicy 每次调用重置
- **现象**：同一任务调用 3 次，`max_calls=2` 永远不触发。
- **根因**：预算计数存在每次新建的 InvocationContext 上。
- **修复**：按 `task_id` 用 ContextVar 共享计数；无 task_id 保持局部语义。
- **防回归**：`test_budget_policy_shares_counter_across_task_invocations`。

## 9. kaptcha 2.3.2 CVE
- **现象**：OSV 报 CVE-2018-18531；旧实现 `java.util.Random` 可预测。
- **根因**：第三方 kaptcha 版本。
- **修复**：移除依赖，改 `CaptchaGenerator`（SecureRandom + Java2D PNG）。
- **防回归**：`CaptchaGeneratorTest`；`/api/captcha` smoke。

## 10. B09b solution 误判
- **现象**：B09b 9/10，NVD JSON 被当题解丢弃。
- **根因**：`BLOCKED_PATH_HINTS` 含裸 `solution`。
- **修复**：只拦 `/solution`、`solution/`；NVD 单源 + 重试。
- **防回归**：B09b 10/10 报告；`test_guard_no_solution`。

## 11. trivy DB / Java DB
- **现象**：`mirror.gcr.io` TLS、`ghcr.io` token 拒绝；jar 扫描缺 Java DB。
- **根因**：网络/仓库认证。
- **修复**：Docker Hub `aquasec/trivy-db:2` + `aquasec/trivy-java-db:1`；解压到 `artifacts/trivy-cache`；`--skip-db-update`。
- **防回归**：脚本校验 cache；记录 CRITICAL/MEDIUM。

## 12. trivy 报 spring-webmvc 2 CRITICAL
- **现象**：backend jar 扫描 2 个 CRITICAL，修复版本 Spring 7.0.9。
- **根因**：Spring Boot 3.5.16 / Spring 6.2.19 无补丁。
- **修复**：`feat/spring7` 分支迁移 Boot 4.1.2 + Spring 7.0.9；未合并前记录风险接受。
- **防回归**：迁移后 trivy jar 复扫；OSV spring-webmvc 0。

## 13. libbrotli1 OS HIGH
- **现象**：trivy rootfs 报 libbrotli1 CVE-2026-111497。
- **根因**：Ubuntu 22.04 基础镜像旧包。
- **修复**：下载 Ubuntu security `libbrotli1_1.0.9-2ubuntu0.1_amd64.deb`，从 `sentinel-x/backend:4.0-pre-brotli` 重建并 dpkg -i；确认版本。
- **防回归**：正式重建用 Ubuntu 官方包；trivy OS 0 HIGH。

## 14. cosign 下载
- **现象**：GitHub Release 直连 000/重置。
- **根因**：release host 被网络策略阻断。
- **修复**：GitHub API asset 302 → `release-assets.githubusercontent.com`，`curl -L` 下载成功。
- **防回归**：SHA256 `CBE953...C1F2A`；`cosign version`。

## 15. Gitee push 不需要 VPN
- **现象**：误以为所有网络操作都要 VPN。
- **根因**：把 GitHub 限制外推到 Gitee。
- **修复**：Gitee remote 直连 push 成功。
- **防回归**：区分 GitHub Release / Maven / npm / Gitee 的连通性。

## 16. 前端 Docker 离线化不是必须
- **现象**：为绕 npm 问题准备 Linux node_modules。
- **根因**：npm 构建不稳定。
- **修复**：改为 host build + runtime 镜像；源码 Dockerfile 在 CI 修；离线包只作为发布 artifact，不进源码。
- **防回归**：不要把平台相关 node_modules 提交到仓库。

## 17. 代理/镜像连通性
- **现象**：Tsinghua/Alibaba PyPI TLS EOF；npmmirror Playwright 失败。
- **根因**：VPN/代理与镜像 TLS。
- **修复**：PyPI 官方源、Playwright 官方 CDN；Docker Hub 走 daemon。
- **防回归**：Dockerfile build-arg 可覆盖；CI 固定镜像源。

## 18. 测试全量偶发 BrokenPipe
- **现象**：`test_closed_stdout_raises` 单独过、全量失败。
- **根因**：`McpClient._write` 未捕获 BrokenPipeError。
- **修复**：捕获 `(BrokenPipeError, OSError)` 转 `McpError`。
- **防回归**：全量 pytest 1400+；MCP 单测。

## 19. OpenAI SDK 未使用但引入 httpx2/httpcore2
- **现象**：OSV 报 `httpx2/httpcore2` 无上游修复；`requirements.txt` 保留 `openai`。
- **根因**：业务 Provider 用 httpx 直连兼容协议，没有 `import openai`；SDK 是冗余依赖。
- **修复**：删除 `openai>=1.40`，当前 AI 容器 uninstall `openai/httpx2/httpcore2`。
- **防回归**：依赖审计检查 import；重建镜像后 `pip show openai` 应为空。