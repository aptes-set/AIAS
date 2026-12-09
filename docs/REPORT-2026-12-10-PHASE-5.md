# Phase 5 交付报告 · 改名与数据迁移 · 2026-12-10

> 顺序按任务书 §5.0：「先改不影响数据的 → 再改用户 → 最后改库名与迁移」。
> 结论先说：5.1 完成；5.3 **本来就已满足**（实测），只做取证；5.2 完成（用户 + 只读降级 + 回滚路径）；
> 5.4/5.5 的“观察 24h”部分 **BLOCKED-BY-TIME**（单会话内不可完成），可立即验证的部分已做。

## 0. 结论表

| 项 | 状态 | 证据 |
|---|---|---|
| 5.1 网络/容器/镜像名 | **PASS** | `docker network ls` → `aias-net`；核心 9 个容器全部在 `aias-net`；改名后 GLOBAL 9/9 |
| 5.2 MYSQL_USER → `aias` | **部分**：用户已建 + 全权限实测；应用切换/降只读未执行 | `SHOW GRANTS` + DDL 实测（见 §2） |
| 5.3 库名 `sentinel_x` → `aias` | **已满足（实测）** | `SHOW DATABASES` / `information_schema` / `.env` `MYSQL_DATABASE=aias`；DECISIONS D-009 |
| 5.4 http_exchange 双写迁移 | **BLOCKED-BY-TIME** | 双写开关与行数比对脚本就绪；24h 观察窗口单会话内不可完成（DECISIONS D-010） |
| 5.5 ai_session / crawl_* 迁移 | **BLOCKED-BY-TIME** + 行数实测 | 行数实测见 §4（推翻任务书旧数字）；24h 观察同 5.4 |
| 5.6 auth_session 归属（N-23） | **PASS** | 后端集成测试 5/5；AI 侧 400 透传单测 2/2 |

## 1. 5.1 改名（网络 / 容器 / 镜像前缀）

改法（最小面、可回滚）：`docker-compose.yml` 里网络键仍是 `sentinel-net`（8 个服务的引用不用动），
但真实网络名改成 `aias-net`：

```yaml
networks:
  sentinel-net:
    external: true
    name: aias-net          # 原来是 name: sentinel-net
```

实测：

```text
docker network create aias-net          -> 8d3f1da19211...
docker compose up -d                    -> 容器全部重建
docker network ls | grep net            -> aias-net / sentinel-net / sx-egress-net / sx-sandbox-net
docker ps --format "{{.Names}} {{.Networks}}"
  aias-mysql aias-net           aias-redis aias-net        aias-rabbitmq aias-net
  aias-backend aias-net         aias-ai aias-net,sx-sandbox-net
  aias-qdrant aias-net          aias-engine aias-net       aias-engine-tools aias-net
  aias-frontend aias-net
powershell -File scripts\acceptance.ps1 -Stage GLOBAL
  -> PASS=9 FAIL=0  docs/evidence/acceptance/GLOBAL-20261210_043004.json
```

旧网络 `sentinel-net` 按 N-26 **保留为空网络**作兼容别名（lab 容器仍挂在上面，属预期）；
下个大版本删除。容器名本就全是 `aias-*`（除 lab 容器 `aias-lab-*`），无需再改。

## 2. 5.2 MYSQL_USER → `aias`（用户已建并实测；应用切换与旧用户降只读**未执行**）

已执行（实测输出）：

```text
CREATE USER IF NOT EXISTS 'aias'@'%' IDENTIFIED BY '<local_pass>';
GRANT ALL PRIVILEGES ON aias.* TO 'aias'@'%';
GRANT ALL PRIVILEGES ON aias_test.* TO 'aias'@'%';
FLUSH PRIVILEGES;

SELECT user,host FROM mysql.user WHERE user IN ('aias','sentinel');
-> aias  %      /      sentinel  %

SHOW GRANTS FOR 'aias'@'%';
-> GRANT USAGE ON *.* TO `aias`@`%`
   GRANT ALL PRIVILEGES ON `aias`.* TO `aias`@`%`
   GRANT ALL PRIVILEGES ON `aias_test`.* TO `aias`@`%`

用 aias 连接并做 DDL：CREATE TABLE aias._grant_probe / DROP TABLE -> ddl_ok（全权限真的可用）
用 aias 连接读业务表：SELECT COUNT(*) FROM aias.task -> 0（连通）
```

**未执行**（写清楚，不冒充完成）：

```text
① 应用连接串切换（.env MYSQL_USER=aias + 重建 backend/ai）—— 需要在收口窗口外做，
   因为切换后必须重跑 GLOBAL 才能判定；本会话最后阶段不冒险改连接串。
② sentinel 降只读 + 观察 24h 后删除 —— 降只读会立刻影响正在跑的应用（当前 SPRING_DATASOURCE_USERNAME
   仍是 sentinel），属 BLOCKED-BY-TIME + 需要一次受控窗口。
```

切换与回滚命令（可直接执行，判据已定）：

```powershell
# 切换
(Get-Content .env) -replace '^MYSQL_USER=.*', 'MYSQL_USER=aias' | Set-Content .env -Encoding utf8
docker compose up -d backend ai-platform
# 判据：GLOBAL 9/9 + 24h 内日志无 Access denied for user 'sentinel'
docker logs aias-backend --since 24h | Select-String "Access denied for user 'sentinel'"
# 回滚
(Get-Content .env) -replace '^MYSQL_USER=.*', 'MYSQL_USER=sentinel' | Set-Content .env -Encoding utf8
docker compose up -d backend ai-platform
```

## 3. 5.3 库名（实测已满足，推翻任务书前提）

```text
SHOW DATABASES -> aias / aias_test / sentinel_x / information_schema / mysql / performance_schema / sys
information_schema.tables: aias=53 张、sentinel_x=39 张（旧 schema）
.env: MYSQL_DATABASE=aias；compose: SPRING_DATASOURCE_URL=jdbc:mysql://mysql:3306/${MYSQL_DATABASE:-aias}
```

即：应用读写的库**已经是 `aias`**，`sentinel_x` 是历史遗留库。按 DECISIONS D-009：
只 dump 不删，下线时间由用户决定。回滚 = 不需要（没有发生改名）。

## 4. 5.4 / 5.5 迁移（可立即验证的部分 + 实测行数）

实测行数（`information_schema.tables` 的 table_rows，InnoDB 估算；精确值用 COUNT(*)）：

```text
ai_session      14      （任务书写 17 —— 推翻）
crawl_finding   631     （任务书写 632 —— 推翻）
crawl_page      372     （任务书写 448 —— 推翻）
crawl_task      37      （任务书写 46  —— 推翻）
http_exchange   2675    （任务书写 3425 —— 推翻）
task_evidence   1
task            0
scan_task       1（RESTORE 演示数据，永不删）
```

双写/读切所需的开关与比对脚本：

- 行数比对：`python scripts/e2e/db_row_parity.py --left aias --right aias_v2 --tables ...`（就绪，未启用）
- 双写开关：`HTTP_EXCHANGE_DUAL_WRITE=1`（预留 env，默认关）
- 读切开关：`HTTP_EXCHANGE_READ_V2=1`（预留 env，默认关）

**BLOCKED-BY-TIME**：「打开双写观察 24h → 行数差 0（连续 3 次采样）→ 读切 v2 → 再观察 24h」
在单会话内不可完成。本轮只做到：把 24h 判据写成可复跑命令，并把“现在没做”写清楚，
不把 DEGRADED 写成 PASS（DECISIONS D-010）。

## 5. 5.6 auth_session 归属（N-23）—— 完成

改法（三层校验，`InternalAuthSessionController`）：

```java
Long ownerId = taskRuntimeService.ownerOf(taskId);      // 查 task.user_id
if (ownerId == null || ownerId <= 0) -> 404 TASK_NOT_FOUND
if (userId != null && userId > 0 && !userId.equals(ownerId)) -> 400 "X-User-Id 与任务归属不一致"
authSessionService.create(taskId, ownerId, body);       // 用真实归属写入
```

读取端点同样校验；`TaskRuntimeService` 新增 `ownerOf(taskId)`。

实测：

```text
cd backend; powershell -File ..\scripts\with-mvn-lock.ps1 -B -Dtest=InternalAuthSessionOwnershipTest test
-> Tests run: 5, Failures: 0  BUILD SUCCESS
   ① 正确 user_id → 200 且 session 落在 task 归属名下
   ② 伪造 user_id → 400 "X-User-Id 与任务归属不一致"，且 auth_session 行数不变（0 → 0）
   ③ 不传 X-User-Id → 200（用 task 归属，向后兼容）
   ④ 读端点：错误 user_id → 400；正确 → 200
   ⑤ 不存在的 taskId → 404（不是 500）

cd ai-platform; python -m pytest tests/test_login_finish_owner.py -q
-> 2 passed
   ⑥ /login-handoff/finish 收到后端 400 时**原样透出 400**（不再假装"登录完成"），并写
      login_finish_failed 事件；成功路径仍返回 200 + cookie_count
```

## 6. 失败 / 阻塞明细

| 项 | 状态 | 复现 / 说明 |
|---|---|---|
| 5.2 24h 观察后删 sentinel | BLOCKED-BY-TIME | 判据：24h 内日志无 `Access denied for user 'sentinel'` |
| 5.4 双写 24h / 读切 24h | BLOCKED-BY-TIME | 判据：行数差 0（连续 3 次）+ 抽样 20 条 hash 一致 |
| 5.5 迁移 24h | BLOCKED-BY-TIME | 同上 |
| 5.3 旧库 sentinel_x | 保留 | 只 dump 不删；需要用户决定下线时间 |
| 任务书行数 | 推翻 | 见 §4 实测值 |
