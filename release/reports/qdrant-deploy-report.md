# Sentinel 4.0 Qdrant 部署报告（qdrant-deploy-report）

- 时间：2026-09-09
- 结论：**Qdrant 已正式纳入系统**（编排/持久化/初始化/读写协议/降级链完备）

## 1. 编排与持久化（已验证）

| 项 | 状态 |
| --- | --- |
| `docker-compose.yml` 服务 `qdrant`（镜像 qdrant/qdrant:v1.12.4） | 已存在并验证（`docker compose config` PASS） |
| 端口 | 6333/6334 仅 `sentinel-net` 内网互通（调试映射 `127.0.0.1:6333:6333` 注释备用） |
| 数据卷 | `qdrant_data` 具名卷，重建容器不丢数据 |
| 健康策略 | 镜像不含 curl，未配 healthcheck；AI 中台启动时重试等待 + 降级进程内索引 |

## 2. 集合初始化（新增）

`ai-platform/scripts/init_vector_db.py`（幂等）创建四个业务集合：

| 集合 | 用途 |
| --- | --- |
| `sentinel_vulnerability` | 漏洞知识向量（相似漏洞检索） |
| `sentinel_cve` | CVE 情报向量 |
| `sentinel_scan_history` | 扫描历史向量（历史相似任务对比） |
| `sentinel_code_pattern` | 代码模式向量（JS/后端片段模式库） |

维度 `VECTOR_DIM`（默认 384，与 kb 本地 hash embedding 对齐），Cosine 距离；
知识库集合（`sentinel_x_knowledge` 及五维子域）由 kb 模块自管，互不影响。

## 3. 读写协议（新增 `ai-platform/app/vector/`）

| 模块 | 职责 |
| --- | --- |
| `models.py` | `VectorPoint`（业务幂等键 point_id → UUID 派生）/ `VectorSearchHit` |
| `qdrant_client.py` | 共享客户端工厂（探活失败返回 None，调用方决定降级） |
| `collection_manager.py` | 集合 ensure_all / stats（幂等） |
| `vector_store.py` | save（幂等 upsert）/ query（相似检索+载荷过滤）/ update_payload / delete |

## 4. 降级与可靠性

- QDRANT_URL 未配置或不可达：知识检索回退 BM25，业务向量操作显式报错（不静默丢数据）；
- AI 中台启动对 Qdrant 重试等待（app/main.py lifespan，既有机制确认有效）；
- 备份：`qdrant_data` 卷快照或 Qdrant snapshots API。

## 5. 部署演练待办

- [ ] 全栈启动后执行 `python scripts/init_vector_db.py`，确认 4 集合 created
- [ ] 写入/查询冒烟（漏洞详情向量落库 → 相似漏洞检索 top5）
- [ ] 压测中观察 qdrant 容器 CPU/RAM（`scripts/load_test.py` 已含采样）
