---
name: scopesentry
version: 1.0.0
entry: SKILL.md
permissions: [net:http, fs:read]
mcps: [scopesentry]
description: 通过 scopesentry MCP 查询资产与范围、按项目建扫描任务、解析扫描模板模块名与结果字段，把「哪些资产属于本项目」这件事变成可执行的查询。
license: Apache-2.0
---

# scopesentry · 资产范围与扫描任务编排

`scopesentry` 是「这个项目到底有哪些资产」的唯一真源。侦察之前先问它、扫描之前先建任务、
收结果之前先对字段——这三步是本 skill 的全部内容。

它解决的是**范围问题**，不是侦察问题：它告诉你 `TARGET` 在不在项目里、根域名下面有哪些子域、
上次扫描有没有覆盖到；它不告诉你这些资产开哪些端口、有哪些接口——那是 `recon` 与 `api-recon`。

判据只有一条：**下游拿着 `asset_id` 去扫描时，不需要再问「这个资产是不是我的」。**

本文所有地址与凭据都是占位符：服务地址写 `<主机>`，API Key 写 `ssk_<占位>`，项目名写 `<项目名>`，
根域名写 `<根域名>`，资产值写 `<资产值>`。执行前换成任务上下文里的真实值，任何情况下都不把真实
Key 或真实域名写进文件。

## 准备工作

### 服务与凭据

| 项 | 形态 | 从哪来 |
|---|---|---|
| 服务地址 | `http://<主机>:<端口>` | 部署方给出；本机部署常见 `127.0.0.1` |
| API Key | `ssk_<占位>` | 控制台「设置 → API Key」新建，只显示一次 |
| 项目标识 | `<项目名>` 或数字 id | 项目列表里查 |

API Key 的三种承载方式（按优先级）：

1. MCP 客户端配置里固定（推荐，见下节）。
2. 环境变量 `SCOPESENTRY_API_KEY`，由客户端展开。
3. 命令行 `curl -H 'Authorization: Bearer ssk_<占位>'`（仅用于连通性排查）。

**Key 不进文件、不进报告、不进 `notes.md`。** 需要说明用的是哪一把时，写 `ssk_<占位>#1`
这种序号形式。仓库有 `.gitleaks.toml`，把 Key 写进 skill 或测试注释会被扫出来。

### MCP 客户端配置

```json
{
  "mcpServers": {
    "scopesentry": {
      "command": "npx",
      "args": ["-y", "scopesentry-mcp"],
      "env": {
        "SCOPESENTRY_BASE_URL": "http://<主机>:<端口>",
        "SCOPESENTRY_API_KEY": "ssk_<占位>"
      }
    }
  }
}
```

配置后先用「工具一览」里的 `list_projects` 做一次连通性验证。返不回来通常是三件事：
地址带多余路径、Key 过期、客户端没重启。

### 连通性三步

```bash
# 1. 服务活着（不校验 Key）
curl -s -o /dev/null -w '%{http_code}\n' "http://<主机>:<端口>/healthz"

# 2. Key 有效（换任意一个读接口）
curl -s -H 'Authorization: Bearer ssk_<占位>' "http://<主机>:<端口>/api/projects?limit=1" | head -c 400

# 3. MCP 层可用：让客户端调 list_projects，能看到项目即可
```

三步里第 1 步过、第 2 步 401，是 Key 问题；第 2 步过、第 3 步失败，是客户端配置问题
（参数名写错、用了 `--stdio` 与 `--sse` 混搭）。分开排查，别一起改。

## 工具一览

MCP 暴露的工具按「读 / 写」两类，写入类只有建任务与建模板两个。

| 工具 | 类型 | 必填参数 | 作用 | 返回要点 |
|---|---|---|---|---|
| `list_projects` | 读 | 无（可选 `limit`、`offset`、`search`） | 列项目 | `id`、`name`、`asset_count`、`updated_at` |
| `get_project` | 读 | `project` | 项目详情 | 根域名清单、任务数、成员 |
| `list_assets` | 读 | `project`（可选 `type`、`page`、`page_size`） | 分页列资产 | `asset_id`、`type`、`value`、`status` |
| `search_assets` | 读 | `project`、`query`（可选 `type`、`root_domain`） | 按值/关键词搜 | 同上，带 `match` 片段 |
| `get_asset` | 读 | `asset_id` | 单资产详情 | 归属项目、`root_domain`、`first_seen`、`last_seen` |
| `list_root_domains` | 读 | `project` | 根域名清单 | `root_domain`、`asset_count` |
| `create_task` | 写 | `project`、`template`、`targets` | 建扫描任务 | `task_id`、`status=queued` |
| `get_task` | 读 | `task_id` | 任务状态 | `status`、`progress`、`started_at`、`finished_at` |
| `list_tasks` | 读 | `project`（可选 `status`、`limit`） | 任务列表 | 同上，批量 |
| `get_task_results` | 读 | `task_id`（可选 `severity`、`module`、`page`） | 任务结果 | `findings[]`、`module`、`severity` |
| `list_templates` | 读 | 无（可选 `search`） | 模板清单 | `template_id`、`name`、`modules[]` |
| `create_template` | 写 | `name`、`modules` | 建模板 | `template_id` |
| `cancel_task` | 写 | `task_id` | 取消任务 | `status=cancelled` |

读写分开的实践含义：**读接口可以随便重试，写接口必须幂等**。`create_task` 重试会建两个任务，
所以每次建任务前先用 `list_tasks` 查重（同项目 + 同模板 + 同 targets 且 5 分钟内的任务）。

## 常用工作流

### 工作流 1 · 按项目查资产

目的：拿到「本项目全部资产」的确定集合，作为侦察的输入。

```text
1. list_projects(search="<项目名>")        → 取 id
2. get_project(project=<项目名>)            → 看根域名与任务数
3. list_assets(project=<项目名>, page=1)    → 拿第一页，同时读 total
4. 分页取完（page_size 上限 100），落 assets.jsonl
5. 按 type 分组统计，进 notes.md
```

要点：

- `total` 与「取到的行数」必须相等。不相等说明中途有资产被删或分页参数被忽略——
  这类不一致会直接导致「范围少了 30 个资产但没人注意」。
- `type` 常见取值：`domain`、`subdomain`、`ip`、`port`、`service`、`url`、`app`、`cidr`。
- `status` 可能是 `active` / `inactive` / `out_of_scope`，**只把 `active` 进扫描目标**。

### 工作流 2 · 建任务并跟到结束

```text
1. list_templates(search="<模板关键词>")           → 选一个模板（记 modules）
2. list_tasks(project=<项目名>, status=queued)     → 查重
3. create_task(project=<项目名>, template=<模板名>, targets=[<资产值>...])
4. get_task(task_id)                               → 每 30s 轮询，最多 40 次
5. get_task_results(task_id, page=1)               → 分页取结果
6. 按 severity / module 汇总，落 findings.jsonl
```

要点：

- `targets` 一次不超过 50 条。超了拆任务，否则单任务时长会超过轮询预算。
- 轮询口径：前 2 分钟 10s 一次，之后 30s 一次，20 分钟未完成就 `cancel_task` 并记
  `task_timeout`。**不要无限等**。
- 任务状态机：`queued → running → (finished | failed | cancelled)`。`failed` 要读
  `get_task` 里的 `error` 字段，通常是目标不可达或模板参数错。

### 工作流 3 · 根域名两阶段

根域名下动辄几百个子域，一次性建任务既慢又吵。分两阶段：

```text
阶段 A（发现）：
  create_task(template="subdomain-enum", targets=[<根域名>])
  等结束 → get_task_results → 得到子域清单 → 与 list_assets 做并集

阶段 B（确认）：
  把阶段 A 新增的子域按 active 状态回写（由项目侧完成，本 skill 只报告差异）
  用 list_assets(type=subdomain, root_domain=<根域名>) 取确认后的集合
  create_task(template="http-probe", targets=[确认后的子域...50 条/批])
```

两阶段的价值：**阶段 A 产出的是候选，阶段 B 才用候选去扫描**。一阶段做完就直接扫，
会把大量泛解析域名当目标（对应 `recon` 的 FM-02）。

差异报告格式：

```text
root_domain=<根域名>
assets_before=128  enum_found=341  merged=402  new=274  removed=0
wildcard_suspect=37（同名 IP 数 > 20 的标签）
```

### 工作流 4 · 建模板

```text
1. list_templates(search="<同名>")        → 确认没有重名
2. create_template(name="<模板名>", modules=[...])
3. list_templates(search="<模板名>")      → 回读校验 modules 一致
```

模板只写**模块名**，不写具体参数。参数由任务在 `create_task` 时给。这样同一模板能被不同项目复用。

## 资产查询

### 4.1 `type` 取值与用法

| type | 含义 | 典型查询 |
|---|---|---|
| `domain` | 根域名 | `list_assets(type="domain")` 拿项目边界 |
| `subdomain` | 子域 | `search_assets(query="api")` 找接口面入口 |
| `ip` | IP | 按段过滤（`search_assets(query="10.0.")`） |
| `cidr` | 网段 | 大规模扫描的目标单位 |
| `port` | 端口 | `list_assets(type="port")` 看已发现端口 |
| `service` | 服务指纹 | 按 `value` 里的产品名搜 |
| `url` | 具体 URL | 按路径关键词搜（`/admin`、`/api`） |
| `app` | 移动应用 | 按包名/`bundle id` 搜 |

### 4.2 `search` 的语义

`search_assets(query=...)` 是**子串匹配**，不是正则，也不是模糊排序。三条口径：

1. 大小写不敏感；`api` 与 `API` 等价。
2. 不做词边界；搜 `app` 会命中 `apple`、`wrapper`。要精确就用 `list_assets` + 本地过滤。
3. 一次最多返回 100 条；结果里 `total` 才是真实数量，别用返回行数当总数。

```text
search_assets(project=<项目名>, query="admin", type="url") → 命中 staging 管理后台
```

### 4.3 `filter` 的组合

过滤是**与**关系，顺序不影响结果，但影响排查效率。建议顺序：

1. 先 `project`（必须，否则跨项目）。
2. 再 `type`（缩小维度）。
3. 再 `root_domain`（缩小归属）。
4. 最后才用 `query`（子串，最不精确）。

反过来的写法（先 `query` 后 `type`）在资产多时会把无关键扫一遍，响应慢且结果噪声大。

### 4.4 `sort` 与分页

| 参数 | 取值 | 说明 |
|---|---|---|
| `page` | 从 1 开始 | `0` 会被当成 `1` |
| `page_size` | 1～100 | 超过 100 按 100 处理，不报错 |
| `sort` | `value` / `last_seen` / `first_seen` / `type` | 默认 `last_seen` 倒序 |
| `order` | `asc` / `desc` | 默认 `desc` |

两个坑：

- **`sort` 与 `search` 同用时，排序作用在「命中集」上**，不是全量集。想「全量里最新的 100 条」，
  先不搜、直接分页取。
- **翻页期间资产可能在变**（新发现写入）。要一致视图就先取 `total`，再按 `first_seen` 升序翻，
  并在报告里记 `snapshot_at`。

## 扫描模板模块名

模板的 `modules` 是模块名数组。模块名区分大小写，写错会 `create_task` 直接失败（不是静默跳过）。

| 模块名 | 作用 | 常见参数 | 输出要点 |
|---|---|---|---|
| `subdomain-enum` | 被动/主动子域枚举 | `depth`、`sources` | 子域清单 |
| `dns-resolve` | 解析与 CNAME 链 | `resolvers` | `ip`、`cname` |
| `port-scan` | 端口探测 | `ports`、`rate` | `port`、`service` |
| `http-probe` | HTTP 存活与指纹 | `follow_redirects`、`max_hosts` | 状态码、标题、指纹 |
| `url-crawl` | 爬取与 URL 收集 | `depth`、`max_urls` | URL 清单 |
| `tech-detect` | 技术栈识别 | `intensity` | 产品与版本 |
| `tls-info` | 证书与 TLS 配置 | 无 | SAN、issuer、协议 |
| `exposure-check` | 暴露面检查 | `paths` | 命中路径与状态码 |
| `cors-check` | CORS 配置 | 无 | `Access-Control-*` 原文 |
| `header-audit` | 安全响应头 | 无 | 缺失头清单 |
| `takeover-check` | 子域接管迹象 | `fingerprints` | 命中指纹 |

组合建议：

| 目的 | modules |
|---|---|
| 摸清资产 | `subdomain-enum` + `dns-resolve` + `http-probe` |
| 摸清服务 | `port-scan` + `tech-detect` + `tls-info` |
| 摸清接口 | `url-crawl` + `http-probe`（`max_hosts` 调小） |
| 只看配置 | `header-audit` + `cors-check` |

模块名写错的表现：`create_task` 返回 400 + `unknown module: xxx`。它**不会**部分成功，
所以看到 400 就整条命令重来，不要「删掉报错那个接着跑」——那会让模板与你以为的不一致。

## 故障排查

| 现象 | 最可能原因 | 处置 |
|---|---|---|
| 401 | Key 过期或未生效 | 重新签发；确认请求头是 `Bearer ssk_<占位>` |
| 403 | Key 无该项目权限 | 换项目或让管理员授权 |
| 404 + `project not found` | 用的是显示名而接口要 id | 先 `list_projects` 拿 id |
| 422 + 字段名 | 参数拼错（`pageSize` vs `page_size`） | 按工具一览的参数名逐个核 |
| 返回 `total` 大于实际行数 | 分页没取完 / 期间数据变化 | 循环取到空页，并记 `snapshot_at` |
| `create_task` 400 `unknown module` | 模块名拼错 | 按「扫描模板模块名」表逐个核，区分大小写 |
| 任务长期 `queued` | 目标不可达 / worker 满 | `get_task` 看 `error`；20 分钟未动则 `cancel_task` |
| 任务 `failed` 但无 `error` | 结果写入失败 | 用 `get_task_results` 复核；空结果也记一次 |
| 结果缺 `module` 字段 | 模板里模块被删过 | 回 `list_templates` 核对 `modules` |
| MCP 工具调用超时 | 客户端 `timeout` 太短 | 读类工具调 30s，写类调 60s |

排查顺序固定：**服务活着 → Key 有效 → 项目对 → 参数名对 → 数据在**。跳步排查会把
「参数名写错」误判成「服务挂了」。

## 失败模式

### FM-SS1 · 把候选资产当确认资产直接扫

- 现象：`create_task` 的 `targets` 里有 200 条子域，其中 130 条是泛解析，任务跑了两小时只出 3 条结果。
- 根因：跳过「根域名两阶段」的阶段 B，把 `subdomain-enum` 的原始产出直接当扫描目标。
- 止损：阶段 A 的产出只进候选池；用 `list_assets(type=subdomain, root_domain=<根域名>)` 取确认后的集合；
  泛解析对照（随机标签）结果写进 `notes.md` 后再决定目标集。

### FM-SS2 · 用显示名当项目 id

- 现象：`list_assets(project="<项目名>")` 报 404，但控制台里明明能看到这个项目。
- 根因：改名后显示名与 id 不一致；接口只认 id。
- 止损：先 `list_projects` 取 `id`，把 id 与显示名的映射写进 `notes.md`，后续统一用 id。

### FM-SS3 · 分页没取完就下结论

- 现象：报告写「本项目有 100 个资产」，实际 `total=412`。
- 根因：只取了第一页（`page_size=100`），没读 `total`，也没循环到空页。
- 止损：取完所有页并断言「累计行数 == total」；不等就重取一次，仍不等则在报告里写明差异与可能原因。

### FM-SS4 · `create_task` 重试建出重复任务

- 现象：同一批目标同时跑了 3 个任务，结果三份且互相覆盖。
- 根因：超时重试 + 写接口非幂等。
- 止损：建任务前 `list_tasks(project, status=queued)` 查重（同模板 + 同 targets + 5 分钟内）；
  重试前先 `get_task` 确认上一次到底有没有建成。

### FM-SS5 · 模块名拼错导致模板与预期不符

- 现象：模板里有 5 个模块，实际只跑 4 个；结果里少了 `tls-info` 的字段。
- 根因：`create_template` 时某个模块名大小写写错，被当成「另一个模块」或被静默忽略。
- 止损：建完模板立刻 `list_templates(search=...)` 回读 `modules`，与预期逐字比对；
  `create_task` 前再核一次。

### FM-SS6 · Key 进文件

- 现象：`notes.md` 里出现 `ssk_` 开头的字符串，被 `.gitleaks.toml` 扫出来。
- 根因：排查 401 时把 curl 命令原样粘进笔记。
- 止损：笔记里一律写 `ssk_<占位>`；已写入的立即替换并从历史里清理；报告里只写序号。

### FM-SS7 · 任务无限轮询

- 现象：脚本卡在 `get_task` 循环里 40 分钟，后续阶段全部没跑。
- 根因：没有轮询上限，也没有「卡住」判据。
- 止损：轮询 ≤40 次或 20 分钟；`queued` 超过 5 分钟不动就 `cancel_task` 并记 `task_timeout`。

## 判据与停止条件

### 判据

| # | 判据 | 终态 | 可观测信号 |
|---|---|---|---|
| SS-01 | 项目边界确定 | 成立 | `get_project` 返回根域名清单，且与 `list_root_domains` 一致 |
| SS-02 | 资产集合完整 | 成立 | 累计行数 == `total`，且 `snapshot_at` 已记 |
| SS-03 | 目标集只含 active | 成立 | 所有 `targets` 的 `status=active`，`out_of_scope` 已剔除 |
| SS-04 | 模板模块与预期一致 | 成立 | `list_templates` 回读的 `modules` 与预期逐字相等 |
| SS-05 | 任务唯一 | 成立 | 同项目/模板/targets 5 分钟内只有 1 个任务 |
| SS-06 | 任务终态明确 | 成立 | `status ∈ {finished, failed, cancelled}`，`failed` 有 `error` |
| SS-07 | 结果字段可解析 | 成立 | 每条 finding 有 `module` 与 `severity` |
| SS-08 | 候选与确认分离 | 成立 | 报告里候选池与目标集是两个清单，各自带来源 |

判据之间是**与**关系。SS-02 与 SS-03 同时成立，目标集才算可用；只成立 SS-02 就把
`out_of_scope` 的资产拿去扫，等于越界。

### 停止条件

1. **收敛**：连续两次 `list_assets` 的 `total` 不变 → 资产集合视为稳定，停止翻页。
2. **预算**：任务目标累计 >500 条或总时长 >45 分钟 → 停，拆任务，写 `blocked(budget)`。
3. **卡住**：任务 `queued` 5 分钟不动或 `running` 但 `progress` 20 分钟不变 → `cancel_task`。
4. **不一致**：累计行数与 `total` 差 >5% → 停，不基于该集合建任务。
5. **越界信号**：`targets` 里出现 `out_of_scope` 状态资产 → 立即停，剔除后重建。
6. **凭据可疑**：出现 401/403 → 停，先解决权限，不带病继续（403 会让任务「成功但空」）。

## 工具选择表

| 场景 | 首选 | 备选 | 为什么 | 何时不要用 |
|---|---|---|---|---|
| 找项目 | `list_projects(search=...)` | `get_project` | 一次拿到 id 与资产数 | 用显示名当 id |
| 拿项目边界 | `get_project` | `list_root_domains` | 根域名与任务数一起看 | 只看资产数不看根域名 |
| 列资产 | `list_assets(type=...)` | `search_assets` | 分页稳定、`total` 准确 | 用返回行数当总数 |
| 精确找某个资产 | `search_assets(query=...)` | `list_assets` + 本地过滤 | 命中快 | 把子串匹配当正则 |
| 单资产归属核验 | `get_asset(asset_id)` | `search_assets` | 有 `first_seen`/`last_seen` | 用搜索结果的多行猜 |
| 选模板 | `list_templates(search=...)` | `get_project` 里的任务历史 | 一次看 `modules` | 凭记忆写模块名 |
| 建任务 | `create_task` | 无 | 唯一写入入口 | 重试前不查重 |
| 看进度 | `get_task(task_id)` | `list_tasks` | 单任务细节全 | 无上限轮询 |
| 取结果 | `get_task_results(task_id)` | 无 | 结构化、可过滤 | 用 `get_task` 里的计数当结果 |
| 建模板 | `create_template` | 改现成模板的副本 | 可复用、可回读校验 | 建完不回读 `modules` |
| 取消任务 | `cancel_task(task_id)` | 等它自己超时 | 释放 worker | 把取消当「重试」用 |

三条硬约束：

1. **先读后写**：任何写操作前先用读接口确认状态（项目 id、模板名、有无重复任务）。
2. **目标集只来自 `list_assets` 的 `active` 行**，候选池不进 `targets`。
3. 工具返回只是 `signal`：`finished` 不等于「扫到了东西」，结果要按 `module` 与 `severity` 逐条读。

## 与其它环节的衔接

| 下游 | 交出什么 | 必填字段 | 拒收条件 |
|---|---|---|---|
| `recon` | `assets.jsonl`（active 子集）+ `snapshot_at` | `asset_id`、`type`、`value`、`root_domain` | 累计行数与 `total` 不符 |
| `api-recon` | `targets` 清单 + 模板 `modules` | `value`、`status=active` | 含 `out_of_scope` 或候选池资产 |
| `verify` | `findings.jsonl` + `task_id` | `module`、`severity`、`asset_id` | 缺 `module`（无法归因到模板模块） |
| 报告 | 差异报告（before/found/merged/new/removed） | 五个计数 + `snapshot_at` | 只有「新增若干」这种模糊描述 |

交接三条铁律：

1. 交出的是**清单**不是句子。「子域很多」无法执行，「`441.jsonl` 里 274 条新增」才能执行。
2. 每个清单带 `snapshot_at`：资产会变，不标时间点的清单无法复核。
3. 凭据永不随交接物传递；下游自己按「准备工作」配置。

## 通用说明

- **读写分离**：读接口可重试；写接口（`create_task` / `create_template` / `cancel_task`）必先查重。
- **时间口径**：所有时间戳用任务时区的 ISO 8601（`+08:00`）；`snapshot_at` 与 `last_seen` 常被混淆，报告里写清是哪一个。
- **数量口径**：`total` 是服务端计数，行数是本地计数，两者不等时必须解释原因，不许「取小的那个」。
- **状态口径**：只有 `active` 进扫描；`inactive` 留观察；`out_of_scope` 永不进 `targets`。
- **失败即证据**：401/403/404/422 各自对应一类问题（凭据/权限/标识/参数），记下来比「重试到成功」有价值。

## 自检清单

- [ ] 项目 id 已确认（不是显示名），并写进 `notes.md`。
- [ ] `list_assets` 取到累计行数 == `total`，`snapshot_at` 已记。
- [ ] `targets` 全部 `status=active`，无 `out_of_scope`。
- [ ] 模板 `modules` 已回读逐字核对。
- [ ] 建任务前查过重，同条件下 5 分钟内只有一个任务。
- [ ] 任务终态明确；`failed` 的 `error` 已读。
- [ ] 结果按 `module` / `severity` 汇总，每条有 `asset_id`。
- [ ] 报告里没有 `ssk_` 开头的真实 Key，也没有真实域名（一律占位符）。
