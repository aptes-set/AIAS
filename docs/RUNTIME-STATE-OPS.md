# 单机运行时状态运维契约（2026-12-15）

## 1. 部署契约（硬边界）

当前正式契约是：

> **单 `ai-platform` 实例 + 单 worker 进程 + 持久 data 目录**。

`ai-platform` 进程内同时承载 API 与 `RuntimeWorker`（`RUNTIME_WORKER_ENABLED` 只启动
一个工作循环）；下面四个 SQLite 库和四个任务 JSON store 默认位于同一个 `data/`
目录。它们按本地文件语义设计，**不支持多副本同时写**，也不支持把同一个 SQLite 文件
放到普通 NFS/SMB 上并发写。

### compose 挂载核对

部署仓库 `D:\projects\AIAS-docker\docker-compose.yml` 的 `ai-platform` 服务（256 行起）
只有一份，且没有额外的 worker 容器。它把宿主机构建目录下的 data 直接 bind mount 到
容器 `/app/data`：

```yaml
# D:\projects\AIAS-docker\docker-compose.yml
ai-platform:
  image: aias/ai-platform:9.0
  container_name: aias-ai
  environment:
    RUNTIME_WORKER_ENABLED: ${RUNTIME_WORKER_ENABLED:-1}
    BACKEND_URL: ${BACKEND_URL:-http://backend:8080}
  volumes:
    - ${SOURCE_DIR:-../AIAS}/ai-platform/data:/app/data
```

因此运维备份对象是宿主机的 `${SOURCE_DIR}/ai-platform/data`（默认
`D:\projects\AIAS\ai-platform\data`）。这里的挂载是 **单个容器的读写 bind mount**，
不是多副本共享存储；不使用 `deploy.replicas`，不挂载第二个 ai-platform。当前
`docker-compose.yml` 没有为这些 runtime store 单独声明命名 volume，若切换到命名
volume，必须把它作为同一份单实例持久卷迁移，迁移期间只允许一个写者。

## 2. store、环境变量与默认路径

| store | 格式 | 环境变量（优先级从左到右） | 默认路径（相对 `ai-platform/`） | 表 / 结构 |
|---|---|---|---|---|
| 资产图快照 | SQLite | `AIAS_ASSET_LEDGER_DB` | `data/asset_ledger.sqlite3` | `asset_graph_snapshot` |
| 探索图快照 | SQLite | `AIAS_EXPLORATION_DB` | `data/exploration_graphs.sqlite3` | `exploration_graph_snapshots` |
| 攻击矩阵账本 | SQLite | `AIAS_MATRIX_RUNTIME_DB` | `data/matrix_runtime.sqlite3` | `matrix_ledgers` |
| 验证记录（本地缓存） | SQLite | `AIAS_VERIFICATION_DB`、`VERIFICATION_DB_PATH` | `data/verifications.sqlite3` | `verification_records` |
| 任务目标 | JSON | `AIAS_TASK_GOALS_PATH` | `data/task_goals.json` | `tasks.<id>.goals[]` |
| 任务资产绑定 | JSON | `AIAS_TASK_ASSET_BINDINGS_PATH` | `data/task_asset_bindings.json` | `tasks.<id>[]` |
| 任务约束 | JSON | `AIAS_TASK_CONSTRAINTS_PATH` | `data/task_constraints.json` | `tasks.<id>.constraints[]` |
| 任务范围覆盖 | JSON | `AIAS_TASK_SCOPE_PATH` | `data/task_scope.json` | `tasks.<id>.rows[]` |

路径解析以代码为准（`app.runtime.state_ops.STORE_SPECS` 与各 store 的
`default_path` / `_default_path`）。health/backup 工具复用同一组 env 名；这样不会出现
“文档说 A、进程实际写 B”的漂移。backend 的 `task_finding_verification` 仍是独立验证
记录的跨进程事实表；本地 verification SQLite 只是离线缓存/排障窗口，不再是唯一事实。

## 3. 健康检查

命令（只读，不改任何文件）：

```powershell
cd D:\projects\AIAS
python scripts\runtime_state_health.py
# 自定义目录 / 显式 store 路径：
python scripts\runtime_state_health.py --data-dir D:\path\to\data
python scripts\runtime_state_health.py --asset-db ... --exploration-db ... `
  --matrix-db ... --verification-db ... --goals-path ... --task-assets-path ...
```

JSON 输出包含每个 store 的 `path`、`writable`、`exists`、`integrity`（SQLite
`PRAGMA integrity_check`）、`schema.user_version/tables/columns/rows`、JSON
`version/task_count/row_count`；顶层 `ok` 仅在全部 store 健康时为 `true`，退出码为
0；任一缺失、不可写、数据库损坏、schema 表缺失或 JSON 无法解析时退出码非 0。

同一组函数也挂在 `GET /api/v1/runtime/state/health` 与
`POST /api/v1/runtime/state/backup`（请求体 `{"output_dir": "..."}`），供已鉴权的
运维调用；它们不进入 AI 决策循环。

## 4. 备份与恢复（演练必须恢复到临时目录）

```powershell
# 热备份：SQLite 在线 backup API，JSON 原样复制；生成 manifest + sha256
python scripts\runtime_state_backup.py backup `
  --output D:\backups\aias-state-20261215

# 先验证备份完整性
python scripts\runtime_state_backup.py verify --backup-dir D:\backups\aias-state-20261215

# 恢复到临时目录并自动跑 health_check（不会覆盖原库）
python scripts\runtime_state_backup.py restore `
  --backup-dir D:\backups\aias-state-20261215 `
  --target D:\temp\aias-state-restore-20261215
```

备份目录包含：

- 四个 SQLite 的在线 backup 副本（`sqlite3.Connection.backup`，不是直接复制正在写的
  WAL 文件）；
- 四个 JSON store 的字节副本；
- `manifest.json`：每个条目的源路径、备份文件名、`sha256`、大小、SQLite integrity 与
  行数；
- `manifest.sha256`：manifest 文件本身的 sha256。

`restore` 在任何复制前先验证 manifest 边车哈希和每个文件的 sha256，只写
`--target`，并核对恢复后 SQLite integrity 与关键表行数。生产恢复流程仍应由运维在
停机窗口把验证过的副本移回持久卷；工具不会自行替换线上 data 目录。缺失 store 会在
manifest 中标记 `skipped`，备份命令返回非 0，避免把“不完整备份”误当完整。

## 5. 容量与单实例告警

至少建立以下告警（宿主机/容器监控均可读取）：

| 告警 | 阈值建议 | 处理 |
|---|---|---|
| data 卷使用率 | >70% warning，>85% critical | 清理历史 artifacts，扩容持久卷，先备份再迁移 |
| SQLite 写延迟 / busy | 连续 1 分钟 P95 >500ms 或出现 `database is locked` | 降低 worker 并发，检查是否出现第二个写者/网络盘 |
| health 非 0 | 每次 health cron 失败 | 停 worker，保留损坏文件，按备份恢复流程处理 |
| 备份过期 | 最近成功备份 >24h | 立即补备份并检查定时任务 |
| matrix inflight 卡住 | 超过 `AIAS_MATRIX_CLAIM_TTL`（默认 300s） | 查看 housekeeping/requeue 日志；持续阻塞按故障处理 |
| 实例/worker 数 | 任何时刻 >1 个 ai-platform worker | 立即停止额外写者；先迁移账本再扩副本 |

## 6. 何时必须迁移到 backend 每任务账本 / outbox

任一条件成立即停止继续使用本机 SQLite 作为权威，启动迁移：

1. 需要 2 个及以上 ai-platform 副本、2 个及以上 worker 进程，或 HA 自动切换；
2. 需要多主机共享 data、跨可用区恢复，或要求写放大/延迟不随单机磁盘线性上升；
3. 资产/探索/矩阵出现持续高写入（写放大、锁等待、长事务）；
4. 需要按任务审计、跨进程重放、租约/心跳与崩溃恢复强一致。

迁移路径（后续工作，不在本轮伪造为已实现）：

- backend 新增每任务账本表（asset/exploration/matrix/verification），写接口带
  `op_id` 幂等键和乐观锁/CAS；runtime 改为 outbox → flush，本地 SQLite 仅做缓存；
- worker 的矩阵 cell 认领改为 backend 租约/心跳，删除前先双写校验、再切读；
- verification record 继续以 backend `task_finding_verification` 为权威，本地记录只保留
  排障缓存；
- 完成 at-least-once + 幂等重放与多副本集成测试后，才能把部署契约改为多副本。

在这之前，文档与运行时代码不得声称 SQLite 支持多副本；单机持久卷是明确的部署边界。
