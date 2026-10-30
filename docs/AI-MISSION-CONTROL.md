# AI Mission Control：6.0 能力统一编排

这不是“再加一个工具”，而是把 6.0 已有能力装进一个**目标感知的调度层**：
先判断任务类型/目标/约束/预算，再决定哪些能力启用、哪些按需、哪些跳过。
LLM 仍然决定具体工具调用，但不能因为 prompt 没提到就忽略某个能力。

## 1. 入口

`app/agents/mission.py::build_mission(hint, url, baseline)`，任务开始时执行一次：

1. `intent.planner.analyze_intent`：任务/目标/CTF 类别/目标/约束/预算；
2. `intent.ctf.playbook`：CTF 类别对应的 first_steps/techniques/flag 位置；
3. `strategy.build_strategy`：按信号命中 family（idor/jwt/upload/lfi/deser/business…）；
4. `mechanism_library.match`：机制 → tactic → branch_type；
5. `research.surface.build_surface`：真实 HTML 表单/链接/JS 接口/OpenAPI；
6. `cve_enrich` 指纹：Server/X-Powered-By/body 框架；
7. 生成 `mode`、`capabilities`、`budget`、`prompt`。

`mode`：

| mode | 条件 | 默认预算 |
|---|---|---|
| `ctf` | hint 含 flag/CTF，或意图判定 CTF | exploits 4 / branches 4 |
| `research` | 源码/审计/0day/patch/diff/反序列化 | exploits 4 / branches 4 |
| `pentest` | 其他授权测试 | exploits 3 / branches 3 |

## 2. 能力矩阵（6.0 全量）

| 6.0 能力 | 接线方式 | 自动执行 | 说明 |
|---|---|---|---|
| 基线侦察 | `ReconAgent.baseline` | ✅ | 真实 status/headers/body 注入 prompt |
| 意图/CTF | `intent.planner/ctf` | ✅ | Mission prompt 注入 Planner/Exploit |
| 专家策略 | `strategy.build_strategy` | ✅ | family 权重/关键词注入规划 |
| 机制库 | `mechanism_library.match` | ✅ | 机制→tactic→branch_type |
| 攻击面 | `research.surface` | ✅ | forms/links/JS/OpenAPI，写入报告 |
| JS 数据流 | `research.taint.analyze_js` | ✅（有 JS 时） | inline script，最多 3 段/512KB |
| 分支验证 | `VerificationOrchestrator` | ✅ | 确定性 planner 优先，LLM 兜底 |
| 反思/复盘 | `ReflectionAgent` | ✅ ctf/research（失败分支） | 失败模式→下一步动作 |
| 攻击树 | `attack_tree` | ✅ | 初始化/achieved 回写 |
| 攻击链 | `AttackChainAgent` | ✅（有 confirmed） | 链 + 缺口回喂 |
| CVE 富化 | `cve_enrich` | ✅（有指纹） | fingerprint→CVE→branch 提示 |
| 引擎扫描 | `nuclei/sqlmap` | ✅ 普通 Web（ctf 跳过保性能） | 结果写「工具与引擎」 |
| 浏览器 | `browser_capture` | 按需/可扩展 | 当前由工具层提供，未默认启动 |
| 研究流水线 | surface/taint + fuzz/oracle/chain | research 模式 | fuzz/oracle/chain 可按需接 |
| 证据/五维 | Finding + report | ✅ | 代码审计、攻击面、数据流、业务心理、证据链 |
| phar/命令 playbook | `phar_hunter/command_hunter` | ✅ ctf | 源码/表单模式触发 |

> 诚实边界：`browser_capture`、fuzz 批量变异、patchdiff/campaign 目前是“已注册能力”，
> 不是每个任务都执行；它们由 mode/证据按需触发。不会在报告里假装执行过。

## 3. 性能与调参（不是拍脑袋）

| 项 | 之前 | 现在 |
|---|---|---|
| 事件轮询 | backend 不转发 `since`，前端重复追加 | 透传 + `next_since`，33 事件只显示 33 |
| 引擎 | 每个任务 45s nuclei | 普通 Web 25s；CTF 跳过（playbook 优先） |
| flag 探针 | 24 次，重复请求首页 | 复用 baseline 首页，最多 24 |
| Planner | 3 条 intent 高度重复 | Jaccard>0.78 去重 |
| 目标下线 | 继续跑分支几分钟 | 基线 `Target not found`/502 快速失败 |
| 预算 | 固定 | `AI_MAX_EXPLOITS_*` / `AI_MAX_BRANCHES_*` |
| 上下文 | 全量 fact | Planner 12k 截断，代码审计只取真实响应 |

环境变量（compose 已透传）：

```env
AI_MAX_EXPLOITS_CTF=4
AI_MAX_EXPLOITS_RESEARCH=4
AI_MAX_EXPLOITS_PENTEST=3
AI_MAX_BRANCHES_CTF=4
AI_MAX_BRANCHES_DEFAULT=3
AI_ENGINE_TIMEOUT=25
AI_FLAG_MAX_PROBES=24
```

## 4. 报告新增

- **Mission Control**：模式、family、机制、攻击面、预算、已启用/未启用能力；
- **研究模式（surface / taint）**：端点、数据流、高危未消毒；
- **代码审计（静态）**：真实 sink/source；
- **五位一体分析**：攻击面/数据流/代码审计/业务与心理/证据链；
- **工具与引擎**：nuclei/sqlmap 调用与结果；
- **目标不可达**：状态码/响应，快速失败原因。

## 5. 认证会话与“全是 connect_error”修复

两个独立问题：

1. **`http://target/...` 占位符**：验证分支 LLM 常输出 `http://target/upload`，
   但 `resolve_target_url` 只处理裸 `target`，没有替换完整 URL 的 placeholder host。
   现在会把 `target/host/example` 这类 host 替换为真实任务 host，保留 path/query。
2. **认证面**：`/upload`、`/download` 未登录时返回登录页 200，分支看起来“执行成功”
   但什么也没验证。新增 `auth_bootstrap.py`：随机注册一次性账号 → 用
   `session_create(autoLogin)` 登录 → cookies 自动附加到后续 `http_request`。
   用户名不使用下划线（部分 Flask 登录实现会拒绝），并检查登录响应
   `{"code":403/405}`（HTTP 200 也可能是失败）。

实测 `0eeb...`：注册/登录成功，`cookiesCount=1`，后续 `/upload`、`/download`
不再返回登录页；不再出现 `No address associated with hostname`。

> 该靶场的 `/download` 仍对 `..` 做了阻断，flag 未取得；这属于目标逻辑，
> 不是连接失败。报告会如实写“目标可达、认证成功、未拿到 flag”。

## 6. 验证

- AI **1059 passed**（新增 Mission 5 例：CTF/源码/普通/指纹/research bridge）；
- backend 83、frontend 15、engine 188；
- 事件去重：33 事件 `got=33/total=33`；
- 过期目标：9 事件内 `completed` + 目标不可达报告，不再空转；
- CTF 实测（目标存活时）：phar 与命令注入均拿到 flag，值不写入文档。
