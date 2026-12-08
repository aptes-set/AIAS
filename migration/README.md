> **历史目录（2026-12-08 起）**：schema 唯一来源已改为 backend Flyway
> （`backend/src/main/resources/db/migration`，V1..V23）。本目录的 V*.sql 与
> `scripts/apply-migrations.ps1` 构成第二条迁移路径，会与 Flyway 打架，脚本已删除；
> 这里的 SQL 只作历史参考，**不要再手工执行**。见 [../docs/00-DEFECTS.md](../docs/00-DEFECTS.md) P0-1。

# Sentinel-X 数据库迁移方案

本项目采用 **按序号编号的 SQL 迁移脚本**（未引入 Flyway 运行时依赖，避免对既有部署产生
额外组件要求；脚本规范对齐 Flyway 命名，未来如需切换 Flyway 可平移）。

## 版本规则

```
migration/
├── README.md                                  # 本说明
├── V1__baseline.sql                           # 基线说明（内容即根目录 init.sql，勿重复执行）
└── V<N>__<描述>.sql                           # 从 V2 开始的增量升级脚本
```

- `init.sql`（**部署仓** `D:\projects\sentinel-docker\mysql\init.sql`）：**全新部署**使用，由 MySQL 容器首次初始化时自动执行，
  等价于基线版本 V1 + 当前全部已发布的增量变更（保持"新装即最新"）。
- `V<N>__*.sql`：**存量环境升级**使用，每个脚本只执行一次，按编号从小到大依次应用。
- `scripts/apply-migrations.ps1`（仓库 `scripts/`）：**自动执行未应用的版本**，`deploy.ps1` 已在 6.5/9 步调用它。
  幂等、可反复运行；口令经 `MYSQL_PWD` 传入，不进命令行；`-DryRun` 只列不执行。

> ⚠️ **改 `migration/V*.sql` 后必须同步改 `sentinel-docker/mysql/init.sql`**，否则"新装"和"升级"两条路会分叉。
> 改完请跑一次空库演练（见 §升级步骤 6）。

## 已发布版本

| 版本 | 文件 | 内容 |
| --- | --- | --- |
| V1 | init.sql（基线） | 13 张表、角色/权限/报告模板默认数据 |
| V2 | V2__user_must_change_password_and_evidence_index.sql | `user_account` 增加 `must_change_password` 列；`vuln_evidence` 增加 `create_time` 索引 |
| V3–V5 | … | AI 规则模板 / 专家分析与知识贡献 / AI 证据与任务关联 |
| V6 | V6__ai_saas_billing.sql | **2026-10-30 重写**：原版转义引号 bug 导致脚本从未执行成功，改用 `CREATE TABLE IF NOT EXISTS`；结构取自 init.sql |
| V7 | V7__http_exchange_and_ai_session.sql | 请求留档 + AI 会话表 |
| V8 | V8__attack_engine.sql | 攻击引擎 5 表（target_profile / attack_state / finding / attack_experience / http_exchange_archive） |
| V9 | V9__p1_engagement_approval.sql | P1 地基：`engagement` / `approval_request` / `credential` / `predicate_registry`（20 谓词）/ `attack_catalog`（12 原语）；`scan_task.engagement_id`；放宽 `attack_state.node_type` 允许 `primitive` |
| V10 | V10__schema_drift_fix.sql | 修复新装/运行库结构漂移：`vulnerability.task_id`（+索引）、`expert_analysis.ai_reference/ai_diff`、`vuln_evidence.evidence_type` 默认值 |

> 种子（谓词/原语）由 `scripts/gen_catalog_seed.py` 从 `ai-platform/app/catalog/` 生成，
> **不要手改 V9 的种子段**；改代码后跑 `py -3.10 scripts\gen_catalog_seed.py --write`，
> 一致性由 `ai-platform/tests/test_catalog.py` 守护。

> V2 已通过升级演练验证：在 MySQL 8.4 容器中构造 V1 存量形态库后连续执行两遍，
> 第一遍补齐列与索引，第二遍全部自动跳过且无报错，业务数据（用户/角色/权限/模板）完好。

## 升级步骤（存量环境，推荐：一条命令）

```powershell
# 1) 备份（deploy.ps1 升级时会自动备份到 backups\db\，手工升级请自己做）
docker exec sentinel-mysql sh -c 'exec mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" --single-transaction --routines --triggers sentinel_x > /tmp/bk.sql'

# 2) 看一眼将要应用哪些版本（不执行）
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\apply-migrations.ps1 -DryRun

# 3) 正式应用
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\apply-migrations.ps1

# 4) 重启后端使实体变更生效
cd D:\projects\sentinel-docker; docker compose up -d backend
```

> `deploy.ps1` 的 **6.5/9** 步会自动执行第 2~3 步；新装环境因为 `init.sql` 已登记 V2–V9，
> 这一步只会打印"无待应用迁移"。

### 手工执行（不使用脚本时）

```bash
docker exec -i sentinel-mysql sh -c 'exec mysql -uroot -p"$MYSQL_ROOT_PASSWORD" sentinel_x' \
  < migration/V9__p1_engagement_approval.sql
```

## 升级演练（改完迁移必做）

```powershell
# 空库演练：用 init.sql 起一个临时 MySQL，验证"新装"路径
docker rm -f sx-init-test 2>$null
docker run -d --name sx-init-test -e MYSQL_ROOT_PASSWORD=test_root -e MYSQL_DATABASE=sentinel_x `
  -v D:\projects\sentinel-docker\mysql\init.sql:/docker-entrypoint-initdb.d/01-schema.sql:ro mysql:8.0
Start-Sleep -Seconds 40
docker exec sx-init-test mysql -uroot -ptest_root -N -e "select count(*) from information_schema.tables where table_schema='sentinel_x'" sentinel_x
# 期望：38（V9 之后）；出现 ERROR 即 init.sql 有问题
```

## 注意事项

- 增量脚本自 V2 起均设计为**幂等**：DDL 前先探测 INFORMATION_SCHEMA，已存在的
  列/索引自动跳过（PREPARE/EXECUTE 动态 SQL，MySQL 8.0/8.4 均支持），重复执行安全。
- 升级 V2 后 `admin` 账号会被标记为 `must_change_password=1`，下次登录强制改密
  （后端拦截器会对未改密用户硬拦截业务接口，仅放行改密/登出等白名单接口）。
- 编写新的迁移脚本时：只允许增量（新增表/列/索引/数据修补），不要修改历史脚本；
  同时同步更新根目录 `init.sql`，保证全新部署与升级后的结构一致。
