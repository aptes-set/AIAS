# 数据库迁移（Flyway）· 升级须知

> 本文回答一个问题：**这次升级要不要动数据库、要不要我先做一步？**
> 口径：schema 唯一来源是 backend Flyway（`backend/src/main/resources/db/migration/`），
> 没有第二条迁移路径（`mysql/init.sql` 已在 P0-4 删除，见 `docs/00-DEFECTS.md`）。

---

## 1. 当前基线

| 项 | 值 |
|---|---|
| 迁移文件 | `V1` + `V19`…`V38` 共 **22 个**（`V2`–`V18` 从未存在，不是缺文件） |
| 最新版本 | **38**（`V38__b1_company_finding_retests.sql`） |
| 校验 | `validate-on-migrate: true`、`baseline-on-migrate: false`、`clean-disabled: true` |
| 迁移器 | `backend/.../config/FlywayConfig.java`（Spring Boot 4 不再自动装配 Flyway，这里是显式 bean） |

`V38` 新增（B1 的 MySQL 侧）：

```text
companies / company_scope（含 ck_company_scope_payload、ck_company_scope_kind、
             uq_sv2_domain / uq_sv2_net / uq_sv2_value）
finding_retests（部分唯一索引用生成列 active_slot 等价，MySQL 没有 PG 的 WHERE 索引）
traffic_evidence_snapshots / finding_traffic_bindings
asset.company_id / asset.company_source（ALTER 加列，information_schema 探测 + PREPARE 保证幂等）
```

---

## 2. **V1 checksum 变更**（本次唯一的破坏性变更）

`V1__baseline.sql` 里有 **14 处幂等守卫把库名写死成 `'aias'`**：

```sql
-- 改前（12 处）
WHERE CONSTRAINT_SCHEMA='aias' AND TABLE_NAME='attack_experience' ...
-- 改前（2 处）
WHERE TABLE_SCHEMA='aias'    AND TABLE_NAME='http_exchange' AND COLUMN_NAME='body_truncated'
```

2026-12-14 全部改成 `DATABASE()`（当前 schema）。原因是这两个写死值会让**任何不叫 `aias`
的库**迁移失败，而且在 MySQL ≥ 8.0.16 上必然失败：

| 现象 | 根因 |
|---|---|
| `Duplicate check constraint name 'ck_exp_result'`（Error 3822） | MySQL 8.0.16 起才强制「同一 schema 内 CHECK 约束名唯一」；守卫查的是 `aias`，在别的库里永远查不到 → 重复 ADD |
| `Unknown column 'source' in 'check constraint ck_exch_source expression'`（Error 1054） | `TABLE_SCHEMA='aias'` 更隐蔽：**只要 `aias` 库里已经有那两列**，守卫就判定「已存在」并跳过 `ADD COLUMN`，随后引用 `source` 的 CHECK 直接炸 |

**代价**：`V1` 的 checksum 变了。Flyway 在 `validate-on-migrate: true` 下会把
「文件改了但库里记录的是旧 checksum」当成校验失败，启动直接拒。

### 2.1 已有部署（库里已有 `flyway_schema_history`）

**必须先 repair，再启动**：

```bash
# 1) 确认当前状态（会显示 V1 checksum mismatch）
cd backend
mvn -Dflyway.url=jdbc:mysql://HOST:PORT/DB -Dflyway.user=USER -Dflyway.password=PASS flyway:info

# 2) 让 Flyway 用**当前文件**的 checksum 覆盖历史表里的旧值（不动任何业务数据）
mvn -Dflyway.url=... -Dflyway.user=... -Dflyway.password=... flyway:repair

# 3) 正常启动 backend（Spring 里的 FlywayConfig 会继续迁到 V38）
```

> `flyway:repair` 只重写 `flyway_schema_history` 里的 checksum / 删除失败记录，
> **不重放、不改表、不动数据**。这一步是可重入的，跑多遍没有副作用。
>
> 如果 pom 里没有 flyway-maven-plugin（本仓当前就没有，只有 `flyway-core` 依赖），
> 等价做法是用任意 Flyway CLI/镜像跑一次 `repair`，或直接
> `DELETE FROM flyway_schema_history WHERE version='1'; ALTER TABLE ... ` —— 后者不推荐，
> 手工改历史表容易把 `installed_rank` 弄乱，得不偿失。

### 2.2 空库部署（新 volume / 新 schema）

**无影响**，不需要任何额外动作：

```bash
# V1..V38 一次迁完（22 个迁移），落在 v38
# 证据：B1MysqlFlywayIT（真实 MySQL 8.0.46）
Successfully applied 22 migrations to schema `...`, now at version v38
```

### 2.3 只跑测试库（`aias_test`）

测试库由测试上下文自动建（`createDatabaseIfNotExist=true`）。**只要它曾经用旧 V1 迁过，
就必须先 drop 或 repair**，否则你会看到：

```text
Validate failed: Migrations have failed validation
```

这是环境态问题，不是代码回归。最省事的做法：

```sql
DROP DATABASE IF EXISTS aias_test;   -- 下次跑测试重新建库 + 迁移
```

---

## 3. 连接参数（本机 / CI 用环境变量，不改文件）

`application.yml` 与 `src/test/resources/application.properties` 都改成
**环境变量优先、原值兜底**，所以换机器不用改文件：

| 变量 | 默认（生产 yml / 测试 properties） | 说明 |
|---|---|---|
| `MYSQL_HOST` | `localhost` / `127.0.0.1` | |
| `MYSQL_PORT` | `3306` / `3307` | compose 把 MySQL 映射到宿主机 `3307` |
| `MYSQL_DATABASE` | `sentinel_x` | 业务库名（本机验证库是 `aias`） |
| `MYSQL_TEST_DATABASE` | `aias_test` | 仅测试 properties 用 |
| `MYSQL_USERNAME` / `MYSQL_PASSWORD` | `root` / `root`（测试 `local_root_123`） | 本地验证：`root` / `aiasroot` |

本机验收命令（已跑过，见下节）：

```powershell
$env:MYSQL_HOST='127.0.0.1'; $env:MYSQL_PORT='3307'
$env:MYSQL_USERNAME='root';  $env:MYSQL_PASSWORD='aiasroot'
$env:MYSQL_DATABASE='aias'
cd backend; mvn -o test                      # 324 tests 全绿
mvn -o test -Dtest=B1MysqlFlywayIT           # 空库 → v38 → 再跑 0 个
```

---

## 4. 验收证据（2026-12-14，MySQL 8.0.46 @ 127.0.0.1:3307）

```text
$ mvn -o test -Dtest=B1MysqlFlywayIT
Successfully applied 22 migrations to schema `aias_b1_flyway`, now at version v38
Schema `aias_b1_flyway` is up to date. No migration necessary.      # 幂等

$ mysql -e "SELECT MAX(version), COUNT(*) FROM aias.flyway_schema_history WHERE success=1"
38      22

$ mysql -e "SHOW TABLES IN aias LIKE 'compan%'"
companies
company_scope
```

门禁 `FLYWAY_BASELINE` 把本文与代码绑在一起（文档缺段、V1 又写回库名、V38 丢对象，都会红）：
它断言 V1 里没有 `CONSTRAINT_SCHEMA='aias'` / `TABLE_SCHEMA='aias'` 残留、`DATABASE()` 至少
14 处、V38 的关键对象齐、以及**本文包含 `flyway repair` / `checksum` / `空库` 三处说明**。
