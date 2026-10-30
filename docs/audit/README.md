# 审计与升级文档索引（2026-10-30）

本次对 Sentinel-X 6.0 做了全量审计、修复、能力扩展与部署收口。
下面是按“结论 → 过程 → 踩坑 → 新能力 → 部署”的顺序组织的文档。

| 文档 | 内容 |
|---|---|
| [FULL-AUDIT-20261030.md](FULL-AUDIT-20261030.md) | 审计范围/方法、P0/P1/P2 结论、修复状态、未修复清单、验证结果 |
| [FIX-LOG-20261030.md](FIX-LOG-20261030.md) | 每项修复的根因、前后代码、测试与残余风险 |
| [PITFALLS-20261030.md](PITFALLS-20261030.md) | 本次真实踩坑：沙箱、BOM/GBK、路由顺序、Docker、ReDoS 等 |
| [../ZERO-DAY-RESEARCH.md](../ZERO-DAY-RESEARCH.md) | 0day 研究引擎：六段闭环、算法、API、实测、限制与路线 |
| [../INTENT-ENGINE.md](../INTENT-ENGINE.md) | 自然语言 + CTF 意图理解：分类、玩法库、计划、API |
| [../UX-20261030.md](../UX-20261030.md) | 登录持久化、AI 模型配置、自然语言指令、报告/证据/五维展示 |
| [../AI-MISSION-CONTROL.md](../AI-MISSION-CONTROL.md) | 6.0 全量能力统一编排：意图/策略/机制/攻击面/验证/反思/研究/引擎/预算/性能 |
| [../ONE-CLICK-DEPLOY.md](../ONE-CLICK-DEPLOY.md) | 一条命令部署、离线增量镜像、生产加固与排错 |

## 关键数字

| 项 | 审计前 | 审计后 |
|---|---|---|
| AI 测试 | 939 | **1061** |
| engine | 188 | 188 |
| backend | 83 | 83 |
| 前端 | 15 | 15 |
| 前端首屏主包 | 2.39 MB | **943 KB**（ECharts 独立 chunk） |
| 已修复 P0 | — | **1 技术 + 1 产品口径**（会话隔离；目标校验改为仅告警）+ 沙箱 fail-closed |
| 已修复 P1 | — | **18 + 5 类残余收口** |
| 新增测试 | — | **122** |

## 界面验收（容器内 Playwright，真实登录链路）

研究台首页：

![漏洞研究台](screenshots/research.png)

自然语言意图理解（CTF Web 题 → 分类/目标/预算/四阶段计划）：

![意图理解](screenshots/intent.png)

静态污点分析（source→sink、CWE-89、未消毒标记）：

![静态污点](screenshots/taint.png)

> 截图由 `reports/audit/shot_research.py` 生成：API 登录 → 注入 sessionStorage →
> Chromium `--host-resolver-rules=MAP localhost sentinel-frontend` → 页面操作。
> 控制台错误 0。

## 原始审计证据

四份子报告保留在 `reports/audit/`（未提交 Git，避免体积与过程噪音）：

- `sub-ai-runtime.md`（1 P0 / 5 P1 / 17 P2）
- `sub-ai-security.md`（2 P0 / 3 P1 / 7 P2）
- `sub-backend.md`（1 P0 / 4 P1 / 14 P2）
- `sub-frontend.md`（0 P0 / 11 P1 / 21 P2）
- `static-audit-*.md/json`（自动扫描，作为线索非判决）

## 一句话结论

**测试全绿不代表没有 P0**：会话隔离的 P0 在既有 83 个后端用例覆盖不到的地方；
目标归属按产品要求不拦截、只告警（谁都可以给 URL 直接测）。修复后所有套件仍绿，
并新增 122 例把“未知漏洞发现”与“自然语言/CTF 理解”变成可回归的能力。

## 第二轮收口（同日）

在首轮“残余风险”基础上继续关闭：
- 沙箱默认 **fail-closed**（无 netns 拒绝执行；单租户靶场显式 `SANDBOX_ALLOW_UNISOLATED=1`）；
- 工具结果统一 **不可信数据封装**（注入/越狱检测 + 阻断/复核）；
- 出站 **egress 策略**：元数据地址永久阻断、私网/回环需任务目标或显式开关、重定向逐跳复检；
- `raw_http` 与 `http_engine` 接入同一策略；Crawler 增加 `OutboundGuard` 并禁用自动重定向；
- MQ 增加 `sentinel.dlx → scan_result_dlq`，重投仍失败转 DLQ 后 ack；
- Monitor 接口加 `system:user:manage`；`AgentProxyService` HttpClient 单例化；
- N+1 修复：recentAiAnalysis 批量查 vulnIds、证据图谱数据库分页、批量删除 2 次往返。

仍然保留的非阻塞项见 `FULL-AUDIT-20261030.md` §5（JWT refresh 原子性/登录锁定/XFF、
前端分页与轮询、死代码清理）。
