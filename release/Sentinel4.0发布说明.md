# Sentinel-X 4.0.0 发布说明

- **发布版本**：Sentinel 4.0.0
- **发布日期**：2026-09-09
- **镜像标签**：`sentinel-x/backend:4.0`、`sentinel-x/engine:4.0`、`sentinel-x/ai-platform:4.0`、`sentinel-x/frontend:4.0`

## 版本亮点

1. **架构升级——双仓库分离**：源码仓库（`projects/`）与 Docker 部署仓库（`sentinel-docker/`）彻底分离，各自独立版本管理；部署资产（compose / 一键部署 / 回滚 / 健康检查 / 数据库初始化 / 监控 / Nginx）全部迁入部署仓库。
2. **一键部署**：`deploy.sh`（Ubuntu / Debian / CentOS / Rocky）/ `deploy.ps1`（Windows）九步自动部署——环境检测 → Docker 检测与自动安装 → 强随机凭据生成 → 源码获取 → 镜像构建 → 数据库初始化 → 服务启动 → 健康检查 → 输出访问地址；支持一键回滚（`rollback.sh`）与全栈健康检查（`health-check.sh`）。
3. **AI 中台默认随栈**：五维一体研判（开发者思维库 / 人工研判信号化 / 黑盒数据流追踪 / 心理学研判 / 自进化知识库）与 Qdrant 向量库纳入主编排；未配置 LLM Key 时自动降级规则引擎，功能不中断。
4. **安全加固**：全部凭据部署时随机生成、管理员首登强制改密、敏感项占位符机制（`ChangeMe_*`）、BCrypt 哈希安全写入、最小端口暴露面（数据库无宿主机端口）。
5. **工程化治理**：Git 仓库清理（垃圾目录 0 残留、.gitignore 固化）、结构/环境/健康三套自检脚本、发布检查报告体系（见 `release/reports/`）。

## 组件与依赖版本

| 组件 | 版本 |
| --- | --- |
| 后端 | Spring Boot 3.5.5 / Java 17 |
| 引擎 | Python 3.11（aio-pika / Redis / 沙箱插件运行时） |
| AI 中台 | FastAPI + Qdrant v1.12.4 |
| 前端 | Vue3 + Vite + TS（Node ≥ 20.19） |
| 基础设施 | MySQL 8.0 / Redis 7 / RabbitMQ 3 / Nginx 1.25 |
| 部署 | Docker 24+ / Compose v2.20+ |

## 文档索引

| 文档 | 位置 |
| --- | --- |
| 部署指南 | [部署指南.md](部署指南.md)（详见 `sentinel-docker/README.md`） |
| 3.0 → 4.0 升级指南 | [升级指南.md](升级指南.md)（完整变更清单见 `docs/upgrade/Sentinel_3.0_to_4.0_upgrade.md`） |
| 版本记录 | [版本记录.md](版本记录.md) / [../CHANGELOG.md](../CHANGELOG.md) |
| 发布检查报告 | [reports/release-check-report.md](reports/release-check-report.md) |
| 源码健康报告 | [reports/code-health-report.md](reports/code-health-report.md) |
| 部署模拟报告 | [reports/server-deploy-test.md](reports/server-deploy-test.md) |
| 安全检查报告 | [reports/security-report.md](reports/security-report.md) |
| **风险清单（需人工确认）** | [reports/risk-report.md](reports/risk-report.md) |

## 已知事项

发布前风险清单（R1–R9）与人工确认表见 `reports/risk-report.md`；
其中 R1（真机部署演练）与 R2（远程仓库推送/可达性）建议在正式对外发布前完成。
