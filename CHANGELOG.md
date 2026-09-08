# Changelog

本项目遵循语义化版本。所有显著变更记录于此。

## 4.0.0 (2026-09-09)

### 新增

- **双仓库架构**：源码仓库（`projects/`）与 Docker 部署仓库（`sentinel-docker/`）彻底分离，独立版本管理；
- **一键部署体系**：`deploy.sh`（Ubuntu / Debian / CentOS / Rocky）与 `deploy.ps1`（Windows）九步自动部署——系统检测 → Docker 检测与自动安装 → 强随机凭据生成 → 源码获取 → 镜像构建 → 数据库初始化 → 服务启动 → 健康检查 → 输出访问地址；
- **一键回滚与健康检查**：`rollback.sh`（镜像/数据库/配置/源码版本整体回退，回滚前自动快照）、`health-check.sh`（容器状态 + 服务接口 + 数据服务逐项 PASS/FAIL）；
- **AI 中台默认随栈部署**：五维一体研判体系与 Qdrant 向量库纳入主编排，三级降级链路（Qdrant 未就绪 → 内存索引；Redis 不可用 → 进程内缓存；无 LLM Key → 规则引擎）保障核心功能可用；
- **发布检查体系**：`scripts/check_environment.py`（CPU/内存/磁盘/依赖/端口环境预检，`--json` 输出 JSON 报告）、`scripts/check_structure.py`（仓库结构自检 10 项）、`release/` 发布文档与四份检查报告；
- **数据库版本化迁移**：`migration/V1–V5` SQL 脚本体系，管理员账号 BCrypt 哈希优先、占位密码兜底初始化；
- **监控告警**：Prometheus 抓取配置与告警规则（引擎离线、队列积压、服务宕机）+ Grafana 面板（可选启用）。

### 修复

- **目录引用错位**：3.0 末期 `sentinel-x` 目录被物理改名但未同步版本控制导致的构建/IDE 引用断裂；4.0 恢复标准命名并纳入 Git；
- **嵌套仓库污染**：`sentinel-x-engine` 内嵌 `.git` 导致源码以 gitlink 方式引用、无法正常追踪；已移除嵌套仓库（历史导出为 bundle 备份）；
- **仓库卫生缺陷**：约 1.3 万个工具缓存文件（`.mimosa/`）及构建产物混入仓库，已全部清除并固化 `.gitignore`；
- **部署脚本凭据安全**：BCrypt 哈希含 `$` 字符写入 `.env` 会被 shell source 与 compose 插值破坏（实测哈希被解析为错误值），已改为单引号安全写入并经两端实测；
- **构建上下文路径**：compose 默认源码路径与实际仓库目录名不一致，deploy 脚本与编排文件已统一为 `../projects`。

### 优化

- **性能**：Maven `dependency:go-offline`、npm `npm ci`、pip 依赖安装层均前置于代码复制层，依赖不变时重复构建仅重建代码层；镜像回滚经 `docker tag` 秒级完成；
- **稳定性**：MySQL / Redis / RabbitMQ / backend 全量 healthcheck，服务按 `depends_on: service_healthy` 顺序启动；引擎 AI 增强故障时 fail-open 不阻断扫描主流程；
- **并发**：引擎多 worker 并发消费（Redis 幂等去重）、插件沙箱并发隔离（独立超时与内存上限）、AI 中台 LLM 信号量限流（分析/对话独立并发控制），并发回归无已知瓶颈；
- **安全暴露面收敛**：数据库/Redis/RabbitMQ/Qdrant 无宿主机端口映射，backend 仅本机回环，对外仅 80/443。
