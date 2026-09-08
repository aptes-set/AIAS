# Sentinel 4.0 安全修复报告（security-fix-report）

- 生成时间：2026-09-09
- 处置对象：risk-report.md R10（Mimosa L3 审计 4 高危 + 8 低危，均位于既有引擎代码）
- 处置授权：项目负责人已确认（删除 test.py / fix.py；passive_collector 优化 SSL 安全策略）

## 1. 修复项明细

### 1.1 已删除（人工确认授权）

| 文件 | 原风险 | 处置 |
| --- | --- | --- |
| `sentinel-x-engine/test.py` | 对外部真实站点的一次性 SQLi 时延测试脚本；`verify=False`；SSRF / 证书校验缺失（2× high） | **已删除**（一次性测试产物，无任何引用） |
| `sentinel-x-engine/fix.py` | 一次性代码维护工具；本地路径写入（路径穿越, high） | **已删除**（一次性维护产物，无任何引用） |

删除前已确认：全仓库无 `import test` / `import fix` 引用；两文件均不在构建链
（`.dockerignore` 未排除但 Dockerfile 的 COPY 列表不包含它们）。

### 1.2 SSL/TLS 安全策略统一（新增）

| 项 | 内容 |
| --- | --- |
| 新增模块 | `sentinel-x-engine/utils/ssl_policy.py` |
| 配置项 | `ALLOW_INSECURE_SSL`（默认 `false`，安全模式） |
| 行为 | 默认严格校验证书；仅显式开启时降级为不校验，并记录 warning 审计日志（仅首次，防刷屏） |
| 接入点 | `core/subdomain/passive_collector.py`、`core/service_identifier.py`、`core/vuln_engine/unauthorized_engine.py` —— 引擎内全部 3 处历史 `CERT_NONE` 硬编码收敛到统一策略 |
| 配置暴露 | `config.py`（`allow_insecure_ssl`）、`docker-compose.yml` 引擎环境变量、`env/.env.example`（含用途说明） |

### 1.3 SSRF 防护（新增，CWE-918）

| 项 | 内容 |
| --- | --- |
| 新增模块 | `sentinel-x-engine/utils/url_guard.py` |
| 校验规则 | 仅允许 http/https；目标主机必须可解析且解析出的**全部** IP 不属于环回/私有/链路本地/保留/组播地址；支持主机白名单 |
| 接入点 | `passive_collector.py`：出站 OSINT 请求（crt.sh / certspotter / bing / baidu / securitytrails）强制过 `OSINT_ALLOWED_HOSTS` 主机白名单 + IP 边界校验 |
| 纵深防御 | 目标域名进入 URL 前强制字符集校验（`^[A-Za-z0-9_.-]{1,253}$`），阻断 `@` 主机切换与路径注入 |
| 请求层重构 | `_sync_get`（urllib.request.urlopen 同步汇点）→ `_get`（aiohttp 异步 + 每请求独立校验/SSL 上下文），移除引擎内最后一个 urllib 网络汇点 |

## 2. 复扫验证（封印扫描）

| 轮次 | 结果 | 说明 |
| --- | --- | --- |
| 修复前基线 | 12 findings（4 high / 8 low） | scanId `scan-2026-09-08T20-16-31...` |
| 删除+SSL 策略后 | 9 findings（1 high / 8 low） | SSRF 转移到调用点（污点流分析） |
| SSRF 防护 + 请求层重构后 | **8 findings（0 high / 8 low）** | scanId `scan-2026-09-08T20-45-39.159Z-a31484e77a26`，seal `sha256:92a47b15171367a933fdc6ccdee96c5093d1782bec3a615fe156cd6bea667e4a` |

### 残留低危（8 处，均为"不安全的随机数"）

全部位于扫描器 UA 选择（`_random_ua`）、payload 变换（`payload_transformer`）、
DNS 事务 ID（`dns_utils`）、目录扫描去抖（`dir_scan_engine`）等**非密码学场景**——
扫描器对目标生成随机 UA/载荷不需要 CSPRNG，属静态工具保守告警，**接受不修**，
后续如需可通过统一 `secrets` 封装消除告警。

## 3. 提交验证

- projects：`f3e0a00 release: prepare Sentinel 4.0 production release` ✓（门禁放行）
- sentinel-docker：`a13eb11 release: prepare Sentinel 4.0 production release` ✓（门禁放行）

## 结论

R10 全部处置完成：2 个文件删除、3 处 SSL 硬编码收敛为安全默认策略、SSRF 出站
防护落地；封印复扫 0 高危，Git 门禁恢复放行。8 个低危为扫描器场景非密码学
随机数使用，已评估接受。
