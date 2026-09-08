# Sentinel 4.0 源码健康检查报告（code-health-report）

- 生成时间：2026-09-09
- 扫描范围：projects 全部源码（ai-platform / sentinel-x-engine / sentinel-x / sentinel-x-frontend / scripts），排除 `.git`

## 1. 依赖完整性 —— PASS

| 模块 | 依赖清单 | 状态 |
| --- | --- | --- |
| ai-platform（Python） | `requirements.txt`（fastapi / uvicorn / openai / qdrant-client / redis / httpx / pyyaml / rank-bm25 / esprima / prometheus-client）+ `requirements-dev.txt` | 存在，无 pyproject.toml（本项目以 requirements 管理即可） |
| sentinel-x-engine（Python） | `requirements.txt`（aiohttp / aio-pika / redis / paramiko / pymysql / psutil / scapy 等；playwright 为可选注释项，代码自动降级） | 存在 |
| sentinel-x-frontend（Node） | `package.json` + `package-lock.json`（锁定文件齐全，JSON 格式校验通过） | 存在 |
| sentinel-x（Java） | `pom.xml`（Spring Boot 3.5.5 parent，XML 解析通过） | 存在 |

结论：三类技术栈依赖清单齐全、格式有效，可支撑 Linux 服务器全新构建。

## 2. TODO / FIXME 扫描 —— PASS（无未决项）

源码文件（*.py / *.java / *.js / *.ts / *.vue）命中 10 处，逐一复核**全部为误报**：

| 位置 | 性质 |
| --- | --- |
| ai-platform/app/services/psychology.py:53,56 | 引擎检测规则中的正则（用于识别被扫描代码里的 TODO），非待办 |
| ai-platform/tests/test_psychology.py:91,111,122 | 测试样例字符串（模拟人工研判输入） |
| ai-platform/app/services/data_anonymizer.py:31、sentinel-x/.../Anonymizer.java:13、sentinel-x-engine/config.py:69、core/dataflow_capture.py:136、plugins/api_route_plugin.py:142 | 注释中的占位示例（`xxx`），非待办 |

## 3. 调试打印 —— PASS

- Java `System.out.print`：0 处；前端 `console.log`：0 处；
- Python `print(`：仅 `sentinel-x-engine/core/plugin_worker.py` 4 处 —— 该文件以 stdout JSON 作为与父进程的通信协议，**属功能实现而非调试输出**，予以保留（其余命中为 `_run_fingerprint` 函数名的子串误匹配）。

## 4. 硬编码 IP —— PASS

源码中出现的外部地址仅限：`127.0.0.1`（回环）、`0.0.0.0`（绑定地址）、
`192.168.x / 10.0.0.0`（RFC1918 示例网段，文档与测试用）、`1.2.3.4`（文档示例 IP）。
**无任何真实生产/公网 IP 硬编码**；容器间统一使用服务名（mysql / redis / rabbitmq）。

## 5. 硬编码密码 / Token —— PASS

模式扫描（password / passwd / pwd / secret / token / api[_-]key / private[_-]key）命中项全部为：
检测规则正则、中文界面文案（"弱口令检测"）、映射字典（"secret" → "data_exposure"）。
**未发现任何真实凭据**。详细证据见 [security-report.md](security-report.md)。

## 结论

源码健康度良好，未发现阻塞发布的问题项。
