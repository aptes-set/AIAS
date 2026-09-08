# Sentinel 4.0 安全检查报告（security-report）

- 生成时间：2026-09-09
- 扫描范围：projects 全部跟踪文件（596 个）+ sentinel-docker 全部跟踪文件（15 个）

## 1. 敏感信息模式扫描 —— 未发现真实凭据

扫描规则（大小写不敏感，覆盖 .py / .java / .js / .ts / .vue / .yml / .properties / .sh / .md）：

| 模式 | 命中 | 真实风险 |
| --- | --- | --- |
| password / passwd / pwd / secret / token / api[_-]key / private[_-]key 赋值 | 4 处 | 无：均为检测规则正则（`vuln_engine/info_leak_engine.py`）、映射字典（`dev_mindset.py` "secret"→"data_exposure"）、中文界面文案 |
| `AKIA[0-9A-Z]{16}`（AWS AccessKey） | 3 处 | 无：检测规则正则；`test_info_leak.py` 使用 AWS 官方文档示例键 AKIAIOSFODNN7EXAMPLE |
| `-----BEGIN ... PRIVATE KEY-----` | 3 处 | 无：检测规则正则；测试夹具中的截断样例（`MIIEpAIBAAKCAQEA...` 非真实密钥） |
| `ghp_*`（GitHub）/ `xox*`（Slack） | 0 | — |
| 硬编码 IP | 仅回环 / RFC1918 示例 / 文档示例 1.2.3.4 | 无 |

## 2. .env 体系检查 —— PASS

| 文件 | 是否入库 | 内容审查 |
| --- | --- | --- |
| `sentinel-docker/env/.env.example`（开发模板） | 是 | 全部敏感项为 `ChangeMe_*` 占位符，deploy 脚本自动填充强随机值 |
| `sentinel-docker/env/.env.production`（生产模板） | 是 | 逐项审查：敏感项全部为 `ChangeMe_GenerateWith_openssl_rand_*` / `ChangeMe_Run_openssl_rand_base64_64` 占位指令；`ADMIN_PASSWORD` 显式注释禁用固定弱密码；CORS 生产默认收紧 |
| `.env`（真实密钥） | **否**（.gitignore 排除，check-ignore 验证通过） | 不存在入库实例 |

凭据生成机制：`deploy.sh` 对仍为 `ChangeMe_` 前缀的 MYSQL/REDIS/RABBITMQ 项写入
`openssl rand -base64 32` 强随机值；`JWT_SECRET` 写入 64 字节随机值；管理员密码随机生成
且首登强制改密（`must_change_password=1` 硬拦截）；BCrypt 哈希优先落库。

## 3. 凭据注入链路 —— PASS（本轮加固 1 处）

- LLM API Key 仅经环境变量注入容器，不落镜像与源码；
- 本轮发现并修复：BCrypt 哈希含 `$` 字符，原样写入 `.env` 会被 shell source 与
  compose 插值**双重破坏**（实测 `$2b$10$abc...` 被解析为 `b0`）；deploy.sh / deploy.ps1
  已改为**单引号包裹**写入，实验验证两端均保留字面值。

## 4. 传输与端口暴露面

- MySQL / Redis / RabbitMQ / Qdrant 无宿主机端口映射，仅 `sentinel-net` 内网互通；
- backend 仅绑定 `127.0.0.1:8080`（Prometheus 抓取用）；
- 对外仅 80/443（Nginx，HTTP→HTTPS 跳转），TLS 证书缺失时自签名兜底并提示替换 CA 证书；
- 监控端口 9090/3000 仅绑定 127.0.0.1。

## 5. 遗留事项

- 发布前已按门禁要求完成**封印深度安全扫描**（deep，static-only）：
  scanId `scan-2026-09-08T20-16-31.156Z-71a26e5681d4`，
  seal `sha256:57edc72ef5cbfb49c6bf49993485bc5568e508c99611ba90c1d58ca07ba02b86`，
  共 12 findings（4 high / 8 low），全部位于既有引擎代码，**非本发布引入**；
  逐项评估与处置建议见 [risk-report.md](risk-report.md) R10；
- Mimosa L3 门禁按策略对含未处置高危的工作区强制拦截 git commit，
  本发布的文档/脚本变更因此处于**已暂存待提交**状态，待人工确认后落库；
- 本报告基于模式扫描与人工复核，不构成完整安全认证；
- `sentinel-x-engine/ai-platform/` 未跟踪遗留副本未逐行审计（不入库、不参与构建），
  建议人工确认后删除（见 risk-report.md R7）。

## 结论

**PASS**：未发现真实密钥、密码、Token、私钥入库；环境变量模板全部为占位符；
凭据注入链路经本轮修复后安全。
