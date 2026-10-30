# CP-10 实战准备清单（无靶机口径）

日期：2026-10-30
定位：CP-10 的「真实资产验收」必须等授权靶机；本文件记录**不依赖靶机**的准备工作与已验证结果，以及 CP-11 实战前的检查项。

## 1. 已完成且已验证

| 项 | 结果 | 证据 |
|---|---|---|
| 部署 Preflight | **28 项 ALL GREEN** | `scripts/preflight.ps1` |
| 备份 → 恢复演练 | 32 表、user/finding/scan_task 行数一致、中文与 `utf8mb4_unicode_ci` 正常 | 本文件 §3 |
| 真实资产授权提示 | `assetType=real` 未填 `authorizationRef` 时**提示但不拦截**（平台无核验手段，建议填写用于审计） | `test_authorization_ref.py` 2 例 + API 实测 |
| 报告闭环 | 攻击链/修复建议/证据引用；仅 Finding 任务也能出报告 | CP-9 报告实测 |
| 队列可视化 | MQ 深度/消费者/失败任务 | `cp9-queue.png` |
| 全量回归 | ai **940**（含 authRef 3 例）、backend **83**、前端 15、engine 188 | 见 §4 |

## 2. Preflight 覆盖项（`scripts/preflight.ps1`）

1. Docker 引擎 + compose/.env 存在；
2. 7 个密钥非空且非 `ChangeMe_`（DB×2 / Redis / MQ / JWT / 内部 token / AI 加密密钥）；
3. 8 个容器 healthy/running；
4. backend `/actuator/health`、frontend HTTPS、ai `/health` 均 200；
5. DB 表数 ≥32、collation=`utf8mb4_unicode_ci`、admin 存在且启用；
6. 4 个业务镜像存在；
7. D 盘剩余 ≥10GB。

## 3. 备份/恢复演练（实测）

```powershell
# 1) 导出（容器内，utf8mb4）
docker exec -e MYSQL_PWD=$mp sentinel-mysql sh -c `
  'mysqldump -uroot --single-transaction --routines --triggers --default-character-set=utf8mb4 sentinel_x > /tmp/drill.sql'
# 2) 建临时库并恢复
CREATE DATABASE sentinel_x_drill CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
mysql --default-character-set=utf8mb4 -uroot sentinel_x_drill < /tmp/drill.sql
# 3) 对比
src_tables=32  drill_tables=32
src_users=1    drill_users=1
src_findings=15 drill_findings=15
src_tasks=24   drill_tasks=24
role 中文正常；collation=utf8mb4_unicode_ci
```

结论：备份可用，恢复后字符集/中文/行数均正确。

## 4. 回归基线（本轮实测）

| 套件 | 结果 |
|---|---|
| ai-platform | 937 + 3（authRef）= **940 passed** |
| backend | **83 passed** |
| engine | **188 passed** |
| frontend vitest | **15 passed** |
| 浏览器 e2e | 6 步全 ok |

## 5. 真实资产授权流程（CP-10/CP-11）

> 平台没有核验授权凭证的手段，因此**只提示、不拦截**；是否合规由使用者与流程保证。

1. 选 `assetType=real` 时，前端提示「建议填写授权编号」，未填写只弹提示、不阻断启动；
2. backend `startOrchestrator` 与 ai `pentest/start` 在缺失时打 WARN 日志（不返回错误）；
3. 填写后 `authorization_ref` 随任务落库，报告/审计可追溯；
4. 报告页可导出 HTML/PDF，作为交付证据。

**约定**：未拿到书面授权不要填 `real`；也不要用 `sandbox` 绕过授权扫真实目标。

## 6. CP-11 实战前 Runbook

### 6.1 每日开测前

```powershell
powershell -File D:\projects\sentinel\scripts\preflight.ps1   # 必须 ALL GREEN
docker compose ps                                              # 8 容器 healthy
```

### 6.2 事故处理

| 现象 | 处置 |
|---|---|
| 扫描卡住 / 队列堆积 | 看 `/queue` 页面；`docker logs sentinel-engine --tail 200`；必要时 `docker restart sentinel-engine` |
| backend 5xx | `docker logs sentinel-backend --tail 300`；先回滚（见 6.3） |
| AI 调用失败 | 检查 BYOK key 与 `/api/v1/cve/stats`；`docker logs sentinel-ai --tail 200` |
| 数据库异常 | 停止写入 → 用最近备份恢复（`rollback.sh`）→ 校验 32 表/行数 |
| 误扫非授权目标 | 立即停止任务 → 保留日志 → 走授权/合规流程 |

### 6.3 回滚

- 应用：`bash rollback.sh`（镜像 tag + DB 快照）；
- 配置：`backups/last-deploy.env` 恢复 `.env` 后 `docker compose up -d`；
- 数据库：`gunzip -c <backup>.sql.gz | docker exec -i sentinel-mysql mysql --default-character-set=utf8mb4 ...`。

### 6.4 性能/稳定性（有靶机后补）

- 并发：5/10/20 任务并行，观察队列深度、引擎 CPU、失败率；
- 长跑：continuous 模式 ≥2h，检查 checkpoint/幂等键、内存增长；
- 大报告：≥100 findings 的 HTML/PDF 生成耗时与大小；
- 记录基线到本文件 §7（待补）。

## 7. 待授权靶机后补测（CP-10 收口项）

1. 真实 Web 目标：IDOR/JWT/OAuth/GraphQL/上传/LFI/反序列化/业务状态；
2. 真实网络目标：RDP/SMB/WinRM/MSSQL 弱口令与协议探测；
3. 真实 K8s 集群（非 kind）：API Server 匿名/RBAC、kubelet、etcd；
4. 性能基线（§6.4）；
5. 验收报告 + 证据链 + 回滚记录。
