# AIAS 8.0 发布说明

- 版本：**8.0.0**（日期 2026-12-11）
- 形态：单机内网部署、单租户、不对公网开放
- 组成：Java 后端（任务/权限/证据/报告）+ Python AI 中台（规划/工具调用/收尾）+ Vue 3 控制台
  + Python 扫描引擎（独立通道）
- 标签：`v8.0.0` 由 release lead 在 B0–B8 全部批次完成后统一打；本文件不代替 tag，
  打之前以 `git rev-parse HEAD` 为准确认提交
- 变更明细：[../CHANGELOG.md](../CHANGELOG.md)（8.0.0 段）｜ 状态与实测数字：[STATE-MASTER.md](STATE-MASTER.md)

---

## 一、能做什么

8 类能力，都在真栈或靶场上跑过并留了命令与输出（见 [REPORT-2026-12-10-FINAL.md](REPORT-2026-12-10-FINAL.md) §三），
每类附一句边界——边界比能力更值得先看。

| # | 能力 | 现在能做到什么 | 一句话边界 |
|---|---|---|---|
| 1 | 越权 / IDOR | 两个会话 + 一个 URL 判 4 种 verdict，双向验证 | 需要身份基线；缺基线判 `inconclusive`，不猜 |
| 2 | 业务逻辑 | 业务模型 / 规则 / TDG，3 类缺陷检出、正常流程零误报 | 只针对靶场式业务流，不接真实支付通道 |
| 3 | 跨步骤占位符 | `{{stepN.field}}` / `{{session.cookie}}` / `{{last.*}}` 自动填参 | 未定义显式报错；历史窗口 20 步，越界报错而不给错值 |
| 4 | flag 主动探测 | 登录后 1 步命中；无 flag 时输出 17 条已探测位置 | 只对授权目标；不保证命中非预期格式的 flag |
| 5 | 源码审计 | 3/3 项目命中，7 条 `file:line:type`，负样本 0 误报 | 静态审计，不等于运行时可利用性证明 |
| 6 | phar hunter | 真 phar 生成 → 上传 → 触发 → 靶场副作用 | 模拟反序列化，不跑 PHP（N-38） |
| 7 | 命令注入 | 回显型 `uid=` + 盲型 OAST 回连，误报 0 | 模拟 shell，不调真 `/bin/sh`（N-38） |
| 8 | 结论回注任务树 | 判定生成带证据的边，refuted → dead + pivot | 无证据的边拒收（`edge_without_evidence`） |

此外：SQL 注入 / XSS / SSRF / 文件上传 / 反序列化等扫描面由 `aias-engine` + 本地漏洞库承担；
结果统一进证据链与报告面（扫描报告 / AI 任务报告两个 tab），PoC 可回放、报告可导 PDF（Markdown + PDF）。
逐条实测命令与输出见 [REPORT-2026-12-10-FINAL.md](REPORT-2026-12-10-FINAL.md) §三。

## 二、不能做什么

| 不能做 | 说明 | 登记 |
|---|---|---|
| 真实内网隧道 | pivot 通道是"入口代理参数"式 **HTTP 转发**（GET/HEAD/POST/PUT/PATCH），不做 TCP 隧道、SOCKS、端口转发，跑不了 MySQL/Redis/SMB 协议层 | N-25 / X-2 |
| 真机移动端 | APK 静态分析可以做；真机运行、真实 App 分发链路不做 | X-5 |
| 多租户 | 一个部署一份数据；不加 `tenant_id`、不做行级隔离、不改唯一键、不往 JWT 塞租户 | 任务书 §2 ⑨ / X-6 |
| 真实靶机 | 环境不含 PHP 运行时、也不调真 `/bin/sh`；phar / cmdi 用模拟靶场，判据一致但**不构成真实 RCE 证据** | N-38 / X-1 |
| 真实 AD 域 / 真实云账号 | 最多 Samba4 简化靶场与 localstack 模拟，不等价 | X-3 / X-4 |
| 人脸 / 活体绕过 | 只做人工接管（`blocked_biometric`） | X-7 |
| 人工签字项 | 前端视觉、报告可读性、发布签字、ROE 合规评审、真实内网效果 —— 自动门禁替代不了 | H-1..H-5 |
| 对外承诺 | 不说"能发现 0day"、"能打公网未授权目标"、"能替代人工渗透测试" | 00-LIMITS §6 |

完整清单、每条的技术原因与"以后要做的条件"见
[00-LIMITS-AND-EXCLUSIONS.md](00-LIMITS-AND-EXCLUSIONS.md)（本文件与它冲突时以它为准）。

## 三、怎么起

**形态**：一台内网机器部署整套 Compose，同内网其它机器用浏览器登录；**不对公网开放**。
前提：Docker Desktop（含 Compose v2）、Git、磁盘 ≥ 20GB。

Windows：

```powershell
cd D:\projects\AIAS-docker
.\deploy.ps1                                  # 一条命令：检测 → 生成凭据 → 构建 → 起栈 → 健康检查 → 打印地址
# 源码不在隔壁时：.\deploy.ps1 -SourceDir D:\projects\AIAS
```

Linux / macOS：

```bash
cd ../AIAS-docker
./deploy.sh
```

访问：

```text
http://127.0.0.1/        本机
http://<内网IP>/         同内网其它机器
https://<内网IP>/        自签名证书，浏览器提示风险，继续即可
```

账号：`admin`，密码由部署脚本随机生成并写入 `AIAS-docker/.env` 的 `ADMIN_PASSWORD`（脚本最后打印，
首次登录强制改密）；忘记密码用 `.\reset-admin-password.ps1`。凭据不入 Git、不写进文档。

**BYOK（模型 Key）配置位置**：

```text
① 部署级（推荐）：AIAS-docker\.env
   DEEPSEEK_API_KEY= / DEEPSEEK_BASE_URL= / DEEPSEEK_MODEL=
   OPENAI_API_KEY= / OPENAI_BASE_URL= / OPENAI_MODEL=
   改完必须重建 AI 容器：docker compose build ai-platform; docker compose up -d ai-platform
② 用户级：user_ai_config.api_key_enc（AES-256-GCM 落库，主密钥 AI_CONFIG_ENCRYPT_KEY
   必须 backend 与 ai-platform 一致，否则解不开）
```

没有 Key 时任务进入 `waiting_user` 并写事件，不会静默跑假结果。

停栈 / 重来：

```powershell
cd D:\projects\AIAS-docker
docker compose down          # 保留数据卷
.\quickstart.ps1 -Down       # 等价入口
.\quickstart.ps1 -Reset      # 停并删卷（会丢库）
```

## 四、怎么验

```powershell
cd D:\projects\AIAS

# 1) 矩阵闸门：期望末行 PASS=7 FAIL=0、退出码 0
#    Windows 控制台把 [PASS] 打成乱码属已知现象，只认 summary 行与退出码
python scripts/check-matrix-rules.py

# 2) L5 四关（干净环境 / 两连跑 / 负向 / 门禁），signoff 落 docs/evidence/signoff/
python scripts/e2e/l5_gate.py --stages P5,P6,P7

# 3) 产品阶段全量（会先 down -v；期望 multi summary: L5=14/14）
python scripts/e2e/l5_gate.py --stages P4.5,P5,P6,P7,P8,P9,P10,P11,P12A,P12B,P12C,P12D,P13,TENANT

# 4) GLOBAL 九条闸门（G-01..G-08，G-05 拆 a/b）
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\acceptance.ps1 -Stage GLOBAL
```

前后端与 AI 中台：

```powershell
cd D:\projects\AIAS\backend;     .\mvnw.cmd -B test          # 首次下依赖 5–10 分钟
cd D:\projects\AIAS\ai-platform; python -m pytest -q         # 容器内跑会有 skip（缺 labs/ 靶场树）
cd D:\projects\AIAS\frontend;    npm test
cd D:\projects\AIAS\frontend;    npm run build               # 改前端后必须 build + 重建容器才生效
```

`l5_gate.py` 不接受空参数（不带 `--stages` 会报 `pass --stage X or --stages A,B,C`）；它是唯一
"干净环境自动重建"的入口，别用 `--no-rebuild` 冒充空栈验证。

证据与留档：

```text
docs/evidence/l5-all-stages-20261210.log   L5 一轮 14/14 的原始日志
docs/evidence/signoff/                     每阶段四关 signoff（JSON，逐项布尔）
docs/evidence/acceptance/                  GLOBAL-<ts>.json（9/9）
docs/evidence/repair/                      B0–B8 修复批次证据（含本版发布证据 b8/）
```

日常回归只需要：`check-matrix-rules.py` + `acceptance.ps1 -Stage GLOBAL`，再抽查一两个阶段的
`l5_gate.py`。完整命令清单见 [RUNBOOK.md](RUNBOOK.md)。
