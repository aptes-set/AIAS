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
| [../ONE-CLICK-DEPLOY.md](../ONE-CLICK-DEPLOY.md) | 一条命令部署、离线增量镜像、生产加固与排错 |

## 关键数字

| 项 | 审计前 | 审计后 |
|---|---|---|
| AI 测试 | 939 | **1026** |
| engine | 188 | 188 |
| backend | 83 | 83 |
| 前端 | 15 | 15 |
| 前端首屏主包 | 2.39 MB | **943 KB**（ECharts 独立 chunk） |
| 已修复 P0 | — | **2**（跨用户会话、任意目标渗透） |
| 已修复 P1 | — | **18** |
| 新增测试 | — | **87** |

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

**测试全绿不代表没有 P0**：本次两个 P0 都在既有 83 个后端用例覆盖不到的地方
（会话隔离、目标归属）。修复后所有套件仍绿，并新增 87 例把“未知漏洞发现”
与“自然语言/CTF 理解”变成可回归的能力，而不是文档里的愿景。
