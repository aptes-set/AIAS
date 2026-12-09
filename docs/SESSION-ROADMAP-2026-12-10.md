# 会话路线图 · P 系列收口剩余工作

> 按"一个会话能装多少"切分，不按工作日。
> 实测容量：会话 2 完成 18–20 个交付项（1A 8 项 + 1B 5 项 + path_roots + 3 组验证 + 施工单）。
> 基线：AIAS `a085db7` / 2026-12-10

---

## 容量口径

```text
一个会话 ≈ 5 个大任务（改代码 + 验收 + 报告）
         ≈ 20 个小任务（配置/数据/文档）
深度上限 ≈ 30–40 次工具调用，超过开始丢上下文
```

## 会话切分

| 会话 | 任务 | 交付物 | 出口标准 | 可砍 |
|---|---|---|---|---|
| **S3** | 熔断三修 + args_hint 取舍 + 多步登录 + 多会话架构 | `REPORT-*-BATCH-2A.md` | auth-lab 两步自动走完；alice/bob 两 session 隔离成立；GLOBAL 9/9 | 否 |
| **S4** | 越权判定器（`authz_compare.py`）+ UI 会话列表 + IDOR/占位符/限流三靶场 | `REPORT-*-BATCH-2B.md` | 安全版判 refuted、漏洞版判 confirmed，双向 3/3；UI 按 AI 判定长第二位；三靶场 `/health` 可探 | 否 |
| **S5** | 占位符解析 + 结论回注任务树 + ROE 两路径 + 探索偏置（DEV-03） | `REPORT-*-BATCH-3A.md` | 4 项验收全过；无提示时端点数从 2 提升到 ≥3 | 否 |
| **S6** | 业务逻辑（TDG）+ flag 探测 + 源码审计 + phar hunter + 命令注入 hunter | `REPORT-*-BATCH-3B.md` | 5 项验收全过 | phar/命令注入可砍 |
| **S7** | trivy-db + MCP 三层 + pivot POST + pivot 第二层（gopher 单次） | `REPORT-*-BATCH-4A.md` | 镜像扫描出真 CVE；gopher 单次成功且第二次连不上 | 否 |
| **S8** | 改名（网络/容器/MYSQL_USER/库名）+ 数据迁移（http_exchange / ai_session / crawl_*） | `REPORT-*-BATCH-4B.md` | 行数逐表对齐 + 回滚脚本 + GLOBAL 全绿 | **整会话可砍** |
| **S9** | L5 升级（15 阶段 × 4 关） | `SIGNOFF-*-L5.md` | ≥10 阶段到 L5 | 部分 |
| **S10** | L6 升级（盲测/破坏性/稳定性/成本/跨环境） | `SIGNOFF-*-L6.md` | ≥5 阶段到 L6 | 部分 |

## 最少必要路径

```text
只做 S3–S7：多步登录、越权、8 条能力缺口、trivy/MCP/pivot
→ 5 个会话，覆盖用户明确要求的全部功能项
```

## 每个会话的固定要求

```text
① 开工先确认基线：GLOBAL 9/9、主库 task=0、git log 与上游一致
② 只做本会话任务，不顺手扩面
③ 每完成一个 T 就 commit + 报告片段
④ 结束跑 GLOBAL，不绿不交接
⑤ 红线文件不许碰（models.py / compile_args.py / arg_hints.py / tool_router.py / spec.py，
   除非本会话任务明确要求）
⑥ 交接时写"下一会话起点"：当前 commit、遗留项、建议第一件事
```

## 已知限制（跨会话传递，不要在会话内"顺手修"）

```text
DEV-01 人工提示依赖：不喂提示时端点 2 个（S5 处理）
DEV-02 无提示不主动爬取（S5 处理，与 DEV-03 一起）
DEV-03 探索偏置：集中打入口不扩面（S5 处理）
N-30  path_roots 已收窄到 /etc/os-release
args_hint 事实：from_decision_frame = 0（S3 决策删或留）
```
