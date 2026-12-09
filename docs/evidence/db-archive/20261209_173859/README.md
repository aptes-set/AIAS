# C3 第 1 批 · 旧表归档证据包（legacy_finding_20261209 / finding）

- 导出时间：2026-12-09 17:38:59 ~ 17:41（本地 Asia/Shanghai）
- 数据库：`aias` @ `aias-mysql`（127.0.0.1:3307，MySQL 8.0.46）
- 分支 / 提交：`v8-clean` / `8d3dd66`
- 备份标签：`git tag pre-c3-20261209`
- 全库备份：`backups/aias_20261209_173914.sql.gz`（603,978 bytes，mysqldump 头校验通过）
- 本批结论：**两张表全部归档完成，但 DROP 未执行**——复核查出 6 处结构性引用
  （迁移守卫 + 门禁脚本），按本批硬规则「零引用才删」转入 V31 空迁移 + 解锁清单。
  详见本文第 4 节与 `MERGE-PLAN.md`。

---

## 1. 导出文件清单

| 文件 | 内容 | 大小 (bytes) |
|---|---|---|
| `legacy_finding_20261209.json` | 47 行，标准 JSON 数组，UTF-8 无 BOM | 94,372 |
| `legacy_finding_20261209.schema.sql` | `SHOW CREATE TABLE` 原样 + `DROP TABLE IF EXISTS` 前导 | 1,715 |
| `legacy_finding_20261209.data.sql` | `mysqldump --no-create-info --complete-insert`，可回灌 | 76,817 |
| `legacy_finding_20261209.csv.gz` | 47 行 + 表头，gzip/UTF-8，24 列 | 24,453 |
| `legacy_finding_20261209.rows.txt` | 行数 + JSON sha256 | 166 |
| `finding.json` | 0 行 → `[]` | 3 |
| `finding.schema.sql` | 空表 DDL（含 4 个 `ck_finding_*` CHECK 原文） | 1,129 |
| `finding.data.sql` | `mysqldump --no-create-info`（无 INSERT，只有会话收尾） | 1,387 |
| `finding.csv.gz` | 仅表头 | 71 |
| `finding.rows.txt` | 行数 + JSON sha256 | 148 |
| `export-summary.json` | 机器可读汇总（行数、sha256、data.sql 结果） | 881 |
| `refs-scan.txt` | 零引用扫描原始命中（Java / Python / SQL / DB 依赖） | 137,516 |

导出工具：`scripts/export-db-archive.py`（PyMySQL 直读，datetime→ISO、Decimal→float、bytes→base64，
写盘后立刻回读校验）。

## 2. 行数校验（JSON 数组长度 == 表行数）

```
$ python -c "import json,pymysql; ..."          # 独立于导出器的第二遍校验
legacy_finding_20261209  json_len=47 db_count=47 match=True bom=False bytes=94372
finding                  json_len=0 db_count=0 match=True bom=False bytes=3
VERIFY PASS
```

导出器自身输出（同一份数据，两条路径互相印证）：

```
[export] exporting legacy_finding_20261209
[export]   legacy_finding_20261209 rows=47 json=47 match=True data.sql=ok 76817 bytes
[export] exporting finding
[export]   finding rows=0 json=0 match=True data.sql=ok 1387 bytes
[export] all 2 table(s) exported and verified
```

基线复核（与 lead 给的基准逐项一致，`information_schema` 估算值会漂，
下面是被 `COUNT(*)` 钉死的实际行数）：

```
http_exchange 3425   http_exchange_archive 491   ai_session 17     auth_session 0
crawl_finding 632    crawl_page 448              crawl_task 46     vuln_evidence 1848
vulnerability 0      scan_task 1                 attack_state 267  attack_experience 1842
legacy_finding_20261209 47   finding 0   task_evidence 1   task 0   engagement 1
```

## 3. 零引用扫描（原始命中）

脚本：`scripts/scan-legacy-finding-refs.ps1`（可重跑，输出 `refs-scan.txt`）。
三遍扫描的规模与命中数：

```
java    : files=396 raw_legacy=0  raw_bare=126 strict=0
python  : files=595 raw_legacy=1  raw_bare=294 strict=0    # 唯一 legacy 命中是本证据包导出脚本的用法注释
sql     : files=45  raw_legacy=35 raw_bare_migration=44 strict=27
db      : dependent views/triggers/FK = 0
```

> `sql` 一行的命中数包含**本证据包自己**的 `.schema.sql` / `.data.sql`（mysqldump 的
> `ALTER TABLE \`finding\` DISABLE KEYS` 之类）以及新写的 V31 注释里的表名。
> 归档前的干净口径是：`sql files=44 raw_legacy=23 strict=24`——差值全部来自本目录，
> 也是"误伤"为什么必须逐条判定而不是看计数。

### 3.1 真引用（决定 DROP 与否）

| # | 位置 | 形态 | 后果 |
|---|---|---|---|
| 1 | `scripts/e2e/check_legacy_finding.ps1:15` | `SHOW TABLES LIKE 'legacy_finding%'` 结果必须**恰好等于** `legacy_finding_20261209` | 删表 → `[FAIL] 旧表未改名` → 脚本 `exit 1`（DEL-03 红） |
| 2 | `scripts/e2e/check_legacy_finding.ps1:21-27` | 注释写明「占位表 finding 必须为空（V1 幂等守卫需要它存在）」，`SELECT COUNT(*) FROM finding` 必须得 `0` | 删表 → 1146 table doesn't exist → `$rows` 非 "0" → `[FAIL]` → `exit 1` |
| 3 | `backend/src/main/resources/db/migration/V1__baseline.sql:702` | `CREATE TABLE IF NOT EXISTS \`finding\`` | 不可变历史脚本，改一个字节即 checksum mismatch |
| 4 | `V1__baseline.sql:917 / 930 / 943 / 956` | 四个幂等守卫 `WHERE CONSTRAINT_SCHEMA='aias' AND TABLE_NAME='finding'`，命中即 `ALTER TABLE finding ADD CONSTRAINT ...` | 表被删后若 V1 被重放（history 行被删/repair），守卫会 ALTER 到不存在的表 |
| 5 | `V28__legacy_finding_rename.sql:79`（注释 `:70-:78`） | V28 主动重建空占位表，原文：「为什么不能彻底删掉 finding 这个名字 … 一旦 aias.finding 消失，空库/新 schema 迁移时守卫会误判」 | 删表 = 推翻已应用迁移里写明的设计决定 |
| 6 | `V28__legacy_finding_rename.sql:26 / 30` | 对 `finding` 做存在性判断与 `RENAME TABLE finding TO legacy_finding_20261209` | 已应用迁移的历史引用，重复执行安全（有守卫） |

第 3~6 条是**迁移层**引用：它们不会今天报错（V1 在创建 `finding` 之后才执行自己的守卫），
但它们让「删表」从「改数据」变成「改迁移契约」，需要 lead 明确授权，不属于 C3 第 1 批自动执行范围。

### 3.2 误伤（逐条判定，不是引用）

| 类目 | 例子 | 为什么不是引用 |
|---|---|---|
| 其它表 | `task_finding`、`crawl_finding`、`vuln_evidence` | `\bfinding\b` 的子串命中；新 runtime 用 `task_finding`，爬虫用 `crawl_finding` |
| 列名 | `finding_id`、`finding_ids`、`finding_type`、`finding_count` | 列名，不是表名 |
| 局部变量 / 类 | `TaskFindingRecord finding = ...`、`FakeFinding`、`models.Finding` | Java/Python 变量与 dataclass |
| HTTP 路由 | `/api/internal/v1/tasks/{taskId}/tree/finding`、`/api/internal/finding/*` | 走 `task_finding` 的接口路径；且 `/api/finding`、`/api/internal/finding` 已由 `check-no-legacy` + `verify_scan_restore.py:141` 断言 404 |
| 中文正文 | 「confirmed finding 必须有 evidence」「无证据 finding 不出现」 | 注释与文档措辞 |
| 本证据包自身 | `docs/evidence/db-archive/.../finding.schema.sql`、`scripts/export-db-archive.py:30` | 刚写出来的归档文件，天然含表名 |
| 历史手跑迁移 | `migration/V8__attack_engine.sql:259-299`（`TABLE_SCHEMA='sentinel_x'`） | 旧 schema 名的手工迁移，不在 Flyway `classpath:db/migration` 内，不参与 `aias` |

### 3.3 数据库侧依赖

```
$ SELECT ... FROM information_schema.VIEWS / TRIGGERS / KEY_COLUMN_USAGE ...
(空)   -- 没有任何 view / trigger / 外键 依赖 finding 或 legacy_finding_20261209
```

代码层（Java 396 文件、Python 590 文件、Mapper XML 0 个、frontend 0 处）**确实 0 引用**；
`@TableName("finding")` 与 `FindingMapper` / `FindingService` / `FindingController` 已随 D1 删除。
拦截点全在迁移与门禁脚本，见 3.1。

## 4. DROP 决定与 V31 状态

- 已写入 `backend/src/main/resources/db/migration/V31__drop_archived_legacy_findings.sql`，
  内容是**只有注释的空迁移（0 条语句）**，里面写清了：为什么这批不删、引用清单、
  真正 DROP 的语句（注释状态，留给 V32）、以及回滚步骤。
- 语法验证（不影响 `aias`）：把 V31 灌进临时库 `aias_v31_parse` → `parse exit=0`，
  库内对象数 `0`，非注释语句 `0` 条，随后 `DROP DATABASE aias_v31_parse`。
- **未执行 `docker restart aias-backend`**，原因有两条，都可复核：
  1. 前提未满足：表不该删，空迁移没有执行价值；
  2. 即使重启也**不会**加载 V31 —— 后端容器没有源码挂载，迁移随 `app.jar` 打包：
     `docker inspect aias-backend` 的 `Mounts` 为空，`/app/app.jar` 里
     `BOOT-INF/classes/db/migration/` 只有 15 个脚本（V1、V18~V30），没有 V31。
     要真正让 Flyway 跑到 V31，必须重建镜像并重建容器
     （`scripts/build-images-offline.ps1` 或 `docker compose build backend && docker compose up -d backend`），
     单 `restart` 无效。这一点与 lead 给的执行假设不一致，请按新结论安排。

### 解锁清单（两条都满足后另起 V32）

1. 改 `scripts/e2e/check_legacy_finding.ps1` 的 DEL-03 断言：
   - 第 2 段：`SHOW TABLES LIKE 'legacy_finding%'` 结果**必须为空**；
   - 第 3 段：删掉「占位表 finding 必须为空」，改成断言 `information_schema` 里 `finding` 不存在。
2. 决策 `finding`：永远留作空占位表（0 成本，推荐）或连 V1 守卫边界一起删
   （删后建议做一次 `flyway repair`/history 复核，避免手工重放 V1 时 1146）。

然后 V32：`DROP TABLE IF EXISTS \`legacy_finding_20261209\`;`（必要时再加 `finding`）。

## 5. 回灌方法（一条命令）

```powershell
# 先 schema 后 data，两条都在同一个目录里；都幂等（schema 带 DROP TABLE IF EXISTS）
docker exec -i aias-mysql sh -c 'exec mysql -uroot -p"$MYSQL_ROOT_PASSWORD" aias' `
  < docs/evidence/db-archive/20261209_173859/legacy_finding_20261209.schema.sql
docker exec -i aias-mysql sh -c 'exec mysql -uroot -p"$MYSQL_ROOT_PASSWORD" aias' `
  < docs/evidence/db-archive/20261209_173859/legacy_finding_20261209.data.sql
```

`finding` 同理（只有 schema 有内容）。不想用 SQL 转储时，`*.json` 是标准数组，
按 `.schema.sql` 的列类型逐条 INSERT 即可；`*.csv.gz` 用于人工比对。

校验回灌结果：

```sql
SELECT COUNT(*) FROM legacy_finding_20261209;   -- 期望 47
SELECT COUNT(*) FROM finding;                   -- 期望 0
```

## 6. 本批没做的部分

| 项 | 状态 | 原因 |
|---|---|---|
| DROP `legacy_finding_20261209` | 未执行 | 被 `check_legacy_finding.ps1:15` 的 DEL-03 断言卡住（见 3.1 #1） |
| DROP `finding` | 未执行 | V1 四个幂等守卫 + V28 设计决定 + DEL-03 第 3 段（见 3.1 #2~#5） |
| V31 跑到 `flyway_schema_history` | 未执行 | 空迁移无数据意义；且 `app.jar` 未重建，restart 不加载新脚本 |
| 其余 4 张表的数据改动 | 未做（按要求） | 只出方案：`MERGE-PLAN.md` |
| `attack_state` / `attack_experience` | 未碰 | 依赖 P10 删 `app/agents`，顺序在后 |
| `scan_task` 那 1 行演示数据 | 未碰 | 硬规则：不许删 |
