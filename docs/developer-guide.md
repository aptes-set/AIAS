# Sentinel-X 开发者指南

> 面向参与平台开发的工程师：架构总览、数据库模型、API 概览与插件开发。

## 1. 总体架构

```
浏览器 ──HTTPS── Nginx(frontend) ──/api 反代── Spring Boot(backend)
                                                    │ JDBC / Lettuce / AMQP
                                                    ▼
                                      MySQL(业务) · Redis(缓存/幂等) · RabbitMQ(任务总线)
                                                    │ scan_task_queue
                                                    ▼
                                      Python 引擎(engine, asyncio + aio-pika)
                                                    │ scan_result_queue / 进度消息
                                                    ▼
                                      backend 消费结果入库，按需自动生成报告
```

- 仓库布局：`sentinel-x`（后端）、`sentinel-x-frontend`（前端）、`sentinel-x-engine`（引擎）、
  `migration/`（数据库增量）、`mysql-init/`（首次建库钩子）、`deploy.sh|ps1`（一键部署）。
- 服务间唯一协作总线是 RabbitMQ；引擎不直连 MySQL（Redis 用于幂等/心跳）。

## 2. 后端（Spring Boot 3 / Java 17）

```
com.sentinel.sentinel_x
├── controller/   REST 层（/api/assets、/api/scan-tasks、/api/vulns、/api/auth、/api/user ...）
├── service/      业务层（含 EvidenceGraphService 证据图谱、ScanTaskServiceImpl 任务编排）
├── mapper/       MyBatis-Plus Mapper（13 张表一一对应）
├── entity/       实体（驼峰自动映射下划线，逻辑删除字段 deleted）
├── mq/           ScanTaskProducer（scan_task_queue，持久化+发送确认）
│                 ScanTaskConsumer（scan_result_queue，手动 ack，并发 3）
├── config/       SecurityConfig(JWT+CORS)、MybatisPlusConfig(分页 max-limit 500)、
│                 RedisConfig、PasswordConfig(BCrypt)、KaptchaConfig
├── filter/       JwtAuthenticationFilter（黑名单/撤销版本/权限装载）
├── annotation/   @RequirePermission（AOP 校验）、@AuditLog
└── utils/        JwtUtils、JsAnalysisParser 等
```

关键约定：

- 统一响应 `Result<T>{code,message,data}`，200 成功；业务异常抛 `BusinessException`，
  由 `GlobalExceptionHandler` 统一转换。
- 数据权限：业务查询一律带 `user_id = 当前用户`；跨用户访问返回 30001。
- 任务链路：`ScanTaskServiceImpl.createTask` 事务提交后经 `ScanTaskProducer.sendTask`
  发送 `{taskId, target, scanType, options}`；结果消息驱动状态机
  （WAITING → RUNNING → FINISHED/PARTIAL/FAILED/STOPPED）。

## 3. 数据库模型（13 张表）

| 表 | 说明 | 关键点 |
| --- | --- | --- |
| user_account | 用户 | `username` 唯一索引；`must_change_password` 强制改密标志；逻辑删除 |
| role / permission | 角色与权限 | `role_code`/`perm_code` 唯一 |
| user_role / role_permission | RBAC 关联 | (user_id,role_id)/(role_id,permission_id) 唯一 |
| asset / asset_group | 资产与分组 | asset.user_id + group_id 索引 |
| scan_task | 扫描任务 | status/progress/options(JSON)/result_json(LONGTEXT) |
| vulnerability / vuln_evidence | 漏洞与证据 | vuln_evidence 按 vuln_id + create_time 索引；evidence_type 支持 JS_ANALYSIS |
| scan_report / report_template | 报告与模板 | report_template.is_default 标记默认模板 |
| operation_log | 审计日志 | 按 user_id + create_time 索引 |

建表基线：根目录 `init.sql`（新装自动执行）；存量升级：`migration/V*.sql` 按序执行，
规则见 `migration/README.md`。修改表结构时需同时更新 init.sql 并新增迁移脚本。

## 4. API 概览

| 模块 | 端点示例 | 说明 |
| --- | --- | --- |
| 认证 | `POST /api/auth/register|login|refresh|logout` | 登录返回 accessToken/refreshToken/username/mustChangePassword |
| 用户中心 | `GET /api/user/profile`、`PUT /api/user/password`、`GET /api/user/permissions` | 改密成功清除 must_change_password |
| 资产 | `GET/POST/PUT /api/assets`、`DELETE /api/assets/{id}`、`DELETE /api/assets/batch`、`PUT /api/assets/batch-group` | 批量分组校验分组与资产归属 |
| 分组 | `GET/POST/PUT /api/asset-groups`、`DELETE /api/asset-groups/{id}` | |
| 任务 | `POST/GET /api/scan-tasks`、`GET /{id}`、`POST /{id}/stop`、`DELETE /{id}` | 创建即入队 |
| 漏洞 | `GET/POST/PUT /api/vulns`、`PUT /api/vulns/status`、`DELETE /{id}`、`DELETE /batch` | |
| 证据 | `GET /api/vulns/{id}/evidence`、`/evidence-graph?limit=&page=&pageSize=`、`/business-logic-analysis` | 图谱默认上限 200 节点（`evidence.graph.max-nodes` 可配） |
| 报告 | `/api/reports`、`/api/reports/generate/{taskId}`、`/api/report-templates`（含 `PUT /{id}/default`） | |
| 运维 | `GET /actuator/health`、`/actuator/prometheus` | 供容器健康检查与 Prometheus |

## 5. 前端（Vue3 + Vite + TS 脚手架 / JS 业务代码）

- 请求统一走 `src/utils/request.js`（baseURL `/api`，401 自动刷新 token 单飞）；
  各视图内直接调用，未抽象独立 api 层。
- 状态：Pinia `store/user.js` 持久化用户与权限（TTL 1 分钟自动同步，`refreshPermissions()` 供手动刷新）。
- 路由守卫：登录校验 → 强制改密重定向 → 权限页 `refreshPermissionsIfNeeded` 后校验。
- 证据图谱：`views/Vulnerability.vue` 内 Canvas 2D 渲染（布局/绘制函数均为纯函数，便于替换 G6/Cytoscape）。
- 构建：`npm run build`（vue-tsc 类型检查 + vite 构建）；测试：`npm test`（vitest，见 `tests/`）。

## 6. 引擎（Python 3.11）

- 插件协议：继承 `core.base_plugin.BasePlugin`，声明 `plugin_name`（必须与任务 `scanType`
  精确匹配）/`plugin_type`/`plugin_version`，实现 `async run(target, options)` 返回
  `BaseVulnEngine.build_result(...)` 结构；放入 `plugins/` 目录即被自动发现。
- 沙箱：默认子进程执行（`core/plugin_sandbox.py` + `core/plugin_worker.py`），
  POSIX 用 resource 限制地址空间/CPU，Windows 由父进程 psutil 轮询 RSS
  （`SANDBOX_MAX_MEMORY_MB`，默认 512MB，超限 kill）；连续失败 3 次熔断 30 分钟。
- options 约定：`_` 前缀键为引擎内部键（`_task_id`/`_stop_event`/`_progress_callback`），
  不透传给插件；业务键如 `timeout`、`cookie`、`token`、`enable_vertical_check` 自由扩展。
- 任务进度：插件内 `options["_progress_callback"](stage, progress, payload)` 上报，
  经 scheduler 发回 `scan_result_queue`（type=progress）。

### 新增一个扫描插件（步骤）

1. `plugins/my_scan_plugin.py`：
   ```python
   from core.base_plugin import BasePlugin

   class MyScanPlugin(BasePlugin):
       plugin_name = "my_scan"        # 任务 scanType
       plugin_type = "vuln"
       plugin_version = "1.0.0"
       plugin_description = "示例插件"

       async def run(self, target, options=None):
           # ... 扫描逻辑 ...
           return {"detail": "未发现问题"}   # 或 build_result 结构
   ```
2. 后端 `ScanTask.vue` 的任务类型下拉与 `ScanTaskServiceImpl.VULN_SCAN_TYPES`
   按需加入 `my_scan`（决定是否自动入库漏洞）。
3. 为插件编写防误报测试（参考 `test_xss_false_positive.py`）。

## 7. 开发环境与测试

- 后端：JDK 17 + Maven；本地需 MySQL/Redis/RabbitMQ（或 `docker compose up -d mysql redis rabbitmq`）。
  编译 `mvn compile`，单元测试 `mvn test`（见 `run-tests.md`）。
- 前端：Node ≥ 20.19（Vite 8 要求）；`npm run dev` 走 Vite 代理到 `localhost:8080`。
- 引擎：`pip install -r requirements.txt && python main.py`，默认连本机 MQ/Redis。
- 全部测试入口与命令汇总见根目录 `run-tests.md`。
