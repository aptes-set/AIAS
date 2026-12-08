# P0 收口证据：空 volume 部署 / 404 契约 / engine-tools（2026-12-08）

- 范围：P0-1 空 volume 部署、P0-2 已删 API 404、P0-3 默认 compose 缺 engine-tools、P0-4 init.sql 破坏性
- 结论：**四条全部修复并实测通过；P 系列（P5）可以开工**
- 规则：[00-RULES.md](00-RULES.md)　缺陷台账：[00-DEFECTS.md](00-DEFECTS.md)

---

## 0. 改动清单（代码/编排）

```text
后端（AIAS/backend）
  common/GlobalExceptionHandler.java     + 404 / 405 显式分支（不再落到 50000 兜底）
  common/ErrorCode.java                  + API_NOT_FOUND=40400 / METHOD_NOT_ALLOWED=40500
  config/AdminAccountInitializer.java    新增：Flyway 之后自举 admin（替代 MySQL init 脚本）
  config/AdminPasswordInitializer.java   @Order(2)，保留旧占位密码重哈希
  src/test/.../NotFoundContractTest.java             5 个契约用例
  src/test/.../AdminAccountInitializerTest.java      6 个用例

部署（AIAS-docker）
  docker-compose.yml                     mysql 不再挂 init 脚本；engine-tools 进入默认栈（含 healthcheck）；
                                         backend 增加 ADMIN_PASSWORD_HASH；ai 增加 ENGINE_TOOLS_URL + depends_on
  docker-compose.engine-tools.yml        降级为空壳（services: {}），旧命令行写法继续可用
  mysql/init.sql                         删除（116KB 旧 dump，硬编码 USE aias + 全量 DROP TABLE）
  mysql/90-admin-user.sh                 删除（admin 改由 backend 自举）
  mysql/README.md                        新增：为什么这里故意没有 init.sql
  quickstart.ps1                         MYSQL_DATABASE sentinel_x → aias
  deploy.ps1 / deploy.sh                 去掉 6.5/9 apply-migrations；停止等待列表加 aias-engine-tools
  scripts/bootstrap.ps1                  只跑基础 compose；DB 检查改为 task 表 + flyway 历史 + admin；探活端口 18082

脚本（AIAS/scripts）
  verify-fresh-deploy.ps1                新增：空 volume 部署验收（临时 MySQL/Redis/RabbitMQ + 真 backend 镜像）
  apply-migrations.ps1                   删除（第二条迁移路径，会与 Flyway 打架）
  check-schema-parity.ps1                删除（依赖已不存在的 init.sql，被 verify-fresh-deploy.ps1 取代）
  check_project.py / check_structure.py  期望文件列表同步
```

---

## 1. P0-1 / P0-4：空 volume 部署

根因（实测复现）：旧 `init.sql` 在 MySQL 首次启动时建 21 张旧表并插入 admin，
Flyway 看到 `user_account` 已存在 → baseline 到 V21 → 执行 `V22__v8_p2_indexes.sql` →
`Table 'aias.task_event' doesn't exist`。同时 `init.sql` 第 15 行硬编码 `USE aias` 且全是
`DROP TABLE IF EXISTS`，对存量库误执行会重建 `user_account`。

修复后的唯一路径：

```text
空 volume → MySQL 只建库（charset/collation 由 compose 的 server 参数保证）
         → backend 启动，Flyway 应用 V1..V23（建表 + 索引）
         → AdminAccountInitializer 自举 admin（ADMIN_PASSWORD_HASH 优先/ADMIN_PASSWORD 次之/随机兜底）
```

验收命令与结果（2026-12-08 23:2x，真实执行）：

```powershell
cd D:\projects\AIAS
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\verify-fresh-deploy.ps1
```

```text
=== P0-1 空 volume 部署验收（image=aias/backend:7.0） ===
[PASS] 临时 MySQL（空 volume）就绪
[PASS] 临时 RabbitMQ 就绪
[PASS] 初始库是空的（Flyway 之前 0 张表） -> tables=0
[PASS] backend 空库启动并 healthy（Flyway migrate 成功） -> port=18099
[PASS] task_* 9 张表齐全（V18~V23 全部执行）
[PASS] flyway_schema_history 有成功记录 -> applied=7
[PASS] V22 复合索引 idx_task_state_updated 存在（旧缺陷的报错点）
[PASS] admin 由 AdminAccountInitializer 自举（must_change_password=1） -> rows=1
[PASS] admin 绑定 ADMIN 角色（user_role.role_id=1）
[PASS] 新装 admin 可登录（ADMIN_PASSWORD 生效） -> code=200
[PASS] 首登未改密时业务接口被拦（403，符合契约）
[PASS] PUT /api/user/password 改密成功 -> code=200
[PASS] 改密后可用新密码登录 -> code=200
[PASS] 已删 API 返回 HTTP 404（P0-2） -> http=404
[PASS] 已删 agent API 返回 HTTP 404（P0-2） -> http=404
[PASS] 任务 API 在新装库可用（200） -> http=200

=== P0-1 结果：16 passed / 0 failed ===
```

Flyway 日志（同一容器）：

```text
Migrating schema `aias` to version "1 - baseline"
Migrating schema `aias` to version "18 - v8 task runtime"
... 19 / 20 / 21 / 22 / 23 ...
Successfully applied 7 migrations to schema `aias`, now at version v23
```

存量环境不受影响（主栈重启后）：

```text
Flyway: Schema `aias` is up to date. No migration necessary.
AdminAccountInitializer: admin 账号已存在（id=3），跳过自举创建。
```

---

## 2. P0-2：已删 API 的 404 契约

修复前（实栈复现）：带合法 token 请求 `/api/ai/orchestrator/start` → HTTP **200** +
`{"code":50000,"message":"服务器内部错误"}`；后端日志里的真实异常是
`org.springframework.web.servlet.resource.NoResourceFoundException`，被
`@ExceptionHandler(Exception.class)` 兜成 50000。

修复后（实栈，2026-12-08 23:2x）：

```text
/api/ai/orchestrator/start                -> HTTP 404 {"code":40400,"message":"接口不存在：/api/ai/orchestrator/start","details":{"path":...}}
/api/ai/pentest/start                     -> HTTP 404 {"code":40400,...}
/api/v1/agent/users/1/pentest/start       -> HTTP 404 {"code":40400,...}
/api/v1/definitely-missing                -> HTTP 404 {"code":40400,...}
/api/v1/tasks?page=1&size=1               -> HTTP 200 {"code":200,...}
未带 token 请求上面任一路径               -> HTTP 401（Security 先拦，符合预期）
```

契约细节：

```text
- 路径不存在：HTTP 404 + code 40400 + details.path + trace_id
- 路径存在方法不支持：HTTP 405 + code 40500 + Allow 头 + trace_id
- 业务异常仍保留 HTTP 200 + 业务 code（前端/旧客户端兼容，未改动语义）
```

单测：`NotFoundContractTest` 5/5（orchestrator / pentest / agent / 未知路径 / 405）。

---

## 3. P0-3：engine-tools 进默认栈

```text
docker compose config --services
  backend / engine / engine-tools / frontend / mysql / qdrant / rabbitmq / redis / sandbox-runner / ai-platform

docker compose ps
  aias-engine-tools   Up (healthy)   aias/engine:7.0

docker exec aias-ai python -c "... urlopen('http://engine-tools:8081/internal/tool/health')"
  {"status":"ok","tools":{"nuclei":"/usr/local/bin/nuclei","sqlmap":"/usr/bin/sqlmap",
   "nikto":"/usr/bin/nikto","nmap":"/usr/bin/nmap","trivy":"/usr/local/bin/trivy",
   "kube-bench":"/usr/local/bin/kube-bench",...}}
```

engine-tools 现在带 healthcheck（`GET /internal/tool/health`，该端点免 token），
`deploy.ps1` / `deploy.sh` / `bootstrap.ps1` 的等待列表都已加入，`preflight.ps1`
原本就期望 `aias-engine-tools` 存在，现在一致。

---

## 4. 回归（本轮）

```text
check-no-legacy.ps1        通过（仅保留 00-RULES 已知的 3 处 P10 待清理项）
后端全量测试              见 §5（222 → 233）
真实栈 E2E                见 §5（verify_stack.py）
主库残留                   task=0
删除的路由/文件             /api/ai/orchestrator|pentest/** 仍为 0 处映射；无 app.agents 新引用
```

---

## 5. 复跑清单

```powershell
cd D:\projects\AIAS
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\check-no-legacy.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\with-mvn-lock.ps1 -B test
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\verify-fresh-deploy.ps1
python scripts\e2e\verify_stack.py

cd ..\AIAS-docker
docker compose config --services          # 必须含 engine-tools
docker compose up -d                      # 默认即带 engine-tools
```

注意：`verify-fresh-deploy.ps1` 会临时起 4 个容器（`aias-fresh-*`）和 1 个数据卷，
全部通过会自动清理；失败会保留现场便于排查，重跑前它自己会先清。
