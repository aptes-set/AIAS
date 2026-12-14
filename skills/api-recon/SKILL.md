---
name: api-recon
version: 1.0.0
entry: SKILL.md
permissions: [fs:read, fs:write, net:http, exec]
description: 接口面侦察与权限面还原。静态 bundle 提取与运行时网络采集两层互证，产出端点表、鉴权三道门结论、角色×端点权限树与可直接复用的 JSONL 交接包。
license: Apache-2.0
mcps: []
---

# api-recon · 接口面侦察与权限面还原

`recon` 把「有哪些资产」摊开，`auth` 把「怎么进去」解决，`input` 把「进去之后打什么」解决。
`api-recon` 夹在三者之间，只做一件事：**把接口面变成一张可执行的表**——每一行是一个端点，
每一格是一个「角色 × 端点」的鉴权终态，每一列都能追到原始请求或原始 bundle 行。

判据只有一条：下游拿到 `endpoints.jsonl` + `perm_tree.json`，能不能不问任何问题就发出请求、
并预判这次请求应该拿到 `200` 还是 `403`。答不上来就是没做完。

本文所有命令里的 `TARGET`、`BASE_URL`、`OUTDIR`、`COOKIE`、`ROLE`、`BUNDLE_DIR`、`WORDLIST`、
`THREADS`、`RATE`、`LIMIT` 都是占位符，执行前换成任务上下文里的真实值。`OUTDIR` 一律落在
`artifacts/api-recon/<task_id>/` 下，脚本默认写这个目录，报告里的证据路径按它拼。

## 边界与禁止

### 允许

- 静态面：下载并解析 JS bundle、sourcemap、`manifest.json`、`asset-manifest.json`、路由懒加载分片、
  webpack chunk 图、`sw.js` 里的 precache 清单。
- 运行时面：用无头浏览器打开页面、跟随可见导航、触发懒加载与首屏 XHR，**只录 outbound 请求**。
- 鉴权面：用已授权的身份（`COOKIE` / `Bearer`）跑同一批端点，做角色间差异对比。
- 权限面：把「角色 → 可见菜单 → 可触发接口 → 状态码」还原成树，标出每个节点的判定依据。
- 产出面：端点表、路由表、鉴权矩阵、权限树、报告与证据索引，全部落到 `OUTDIR`。

### 禁止

- 不做利用：不在本 skill 里投 SQLi / XSS / 命令注入 / 反序列化 payload，那是 `input` 的活。
  这里只做「存在性 + 可达性 + 鉴权态」三件事，参数位只登记不判定。
- 不做破坏性请求：`DELETE` / `PUT` / `PATCH` 只在**已授权角色 + 有回滚手段 + 明确语义**时发一次，
  且必须记 `mutating=true` 与回滚方式；批量删除、批量导入、清库类端点一律只读探测。
- 不做越界：CDN 边缘域、云厂商托管域、第三方 SaaS 后台、支付通道回调域不进端点表，记 `out_of_scope`。
- 不做无证据推断：没抓到响应就不写 `status_code`；没见过 `Set-Cookie` 就不写 `auth_hint=cookie`。
- 不把候选当结论：静态正则命中的路径默认 `confidence=hint`，必须有一次运行时或 `HEAD/GET` 复验才升 `confirmed`。
- 不把整个 bundle 读进上下文：>100KB 的文件一律走脚本 / `grep | head`，见「工具与输出约束」。
- 不跨任务复用凭据：`COOKIE` 只属于当前 task，报告里出现凭据原文即视为泄露，必须打码成 `COOKIE#<sha8>`。

### 越界的三种典型形态

| 形态 | 现象 | 处置 |
|---|---|---|
| 形态越界 | 把「登录页的 JS」当「登录后的接口面」 | 静态只覆盖匿名可下载资源；登录后走运行时 + `COOKIE` |
| 语义越界 | 把 `/api/orders/export` 当普通 GET 批量打 | 命中 `export/download/report/batch` 关键词先读语义再决定是否发 |
| 范围越界 | 端点表里混进 `*.cloudfront.net`、`*.aliyuncs.com` | `out_of_scope` 规则表命中即打标不请求 |

## 两层模型与运行模式

`api-recon` 的核心是**两层互证**：静态层告诉你「代码里写了哪些接口」，运行时层告诉你
「浏览器到底发了哪些请求」。两层的差集本身就是结论——静态有、运行时没有，是被开关关掉的死代码；
运行时出现、静态没有，是运行时拼接的动态路由。

| 层 | 输入 | 方法 | 产出 | 强项 | 盲区 |
|---|---|---|---|---|---|
| 静态层 | bundle / sourcemap / 分片 | 正则 + AST 片段 + 字符串常量 | `endpoints.static.jsonl` | 零请求、可复跑、覆盖懒加载分片 | 拼接型 URL、服务端模板渲染的路径 |
| 运行时层 | 真实页面 + 会话 | 无头浏览器网络事件 | `endpoints.runtime.jsonl` | 拿到真实 method/body/状态码/跳转链 | 需要能跑浏览器；只覆盖走到过的路径 |

### 运行模式

```bash
# 只静态：最快，适合 bundle 大、目标慢、预算紧
python scripts/harvest_static.py --input BUNDLE_DIR --out "$OUTDIR/endpoints.static.jsonl" --mode static

# 只运行时：适合 SPA 与拼接型路由
node scripts/runtime_harvest.js --base-url BASE_URL --outdir "$OUTDIR" --depth L2

# 两层互证：默认，跑完做差集
python scripts/harvest_static.py --input BUNDLE_DIR --out "$OUTDIR/endpoints.static.jsonl"
node scripts/runtime_harvest.js --base-url BASE_URL --outdir "$OUTDIR" --depth L2 --coverage both
```

### `depth` 与 `coverage` 是两个正交维度

`depth` 决定**走多深**（顺着页面往里点几层），`coverage` 决定**铺多宽**（同一层里换多少种入口去试）。
把它们混成一个参数，就会出现「点了很深但只走了一条路」的假覆盖。

| 维度 | 取值 | 含义 | 典型预算 |
|---|---|---|---|
| `depth` | `L1` | 只打开首页与首屏，录首屏 XHR | 1 次导航，≤10s |
| `depth` | `L2` | 跟随首屏可见导航（菜单/标签/分页第一页） | ≤20 次导航 |
| `depth` | `L3` | 触发表单、展开详情、切角色视图等交互 | ≤60 次交互，需 `--interactive` 显式开启 |
| `coverage` | `depth` | 沿一条主路径深入，广度最小 | 默认，适合快速定性 |
| `coverage` | `coverage` | 每个一级导航各走一条，广度优先 | 端点召回优先 |
| `coverage` | `both` | 主路径深 + 一级导航全铺 | 完整还原权限树时用 |

`--mode` 与 `depth/coverage` 的组合速查：

| 场景 | mode | depth | coverage | 说明 |
|---|---|---|---|---|
| 抢时间出初稿 | `static` | — | — | 只出候选，标 `hint` |
| SPA 首屏接口 | `runtime` | `L1` | `depth` | 最小成本拿到登录前接口面 |
| 还原后台菜单树 | `runtime` | `L2` | `coverage` | 菜单即权限的可视化投影 |
| 出权限矩阵 | `both` | `L3` | `both` | 配合多角色 `COOKIE` 各跑一遍 |
| 回归复跑 | `both` | `L2` | `depth` | 与上一版 `checksum` 比对差集 |

## 完成定义

一次 `api-recon` 收尾，下列 8 条同时成立才算完成。少一条就在 `report.md` 的 `gaps` 段里写明缺哪条、缺在哪一步。

1. **端点表闭合**：每条候选 `confidence` 非空，`confirmed` 的必须有 `status_code` + `content_type` + `src`。
2. **路径归一**：`path_template` 里的自增 id / uuid / 日期已归一，同构端点合并并带 `sample_paths`（≤5）。
3. **鉴权三道门各有结论**：匿名门、弱凭据门、认证门，每门至少一条端点或一条「该门不存在」的负证据。
4. **权限树无孤儿**：`perm_tree.json` 里每个角色节点要么有可触发端点，要么标 `menu_only=true`。
5. **矩阵每格有终态**：`(ROLE, endpoint)` 的每一格是 `allow / deny / untested` 之一，`untested` 必须写原因。
6. **报告可复现**：`report.md` 里每条结论后面跟 `src`（`OUTDIR` 相对路径 + 行号），能 30 秒内打开原文。
7. **体积合规**：`OUTDIR/bundles/` 里 >100KB 的文件没有一行原文进过上下文；报告只引 ≤20 行片段。
8. **交接包完整**：`endpoints.jsonl`、`routes.jsonl`、`perm_tree.json`、`auth_gates.json`、`scope.txt`、`notes.md` 齐全。

## 脚本与门禁

`scripts/` 下六个文件是这条 skill 的机械部分。全部用占位符入参，不写死任何域名；除输出目录外只读。

| 脚本 | 作用 | 关键入参 | 产出 |
|---|---|---|---|
| `harvest_static.py` | 扫目录里的 js/html/map，抽端点候选 | `--input BUNDLE_DIR --out FILE --mode static` | `endpoints.static.jsonl` |
| `extract_route_map.py` | 从 bundle 里抽路由表与懒加载分片名 | `--input BUNDLE_DIR --out OUTDIR` | `routes.jsonl`、`chunks.json` |
| `spider_mpa.py` | 传统多页站的同源 BFS 爬取（仅 GET） | `--base-url BASE_URL --outdir OUTDIR --depth N` | `urls.jsonl`、`forms.json` |
| `runtime_harvest.js` | Playwright 会话采集网络事件 | `--base-url BASE_URL --outdir OUTDIR --depth L2` | `endpoints.runtime.jsonl`、`har.har` |
| `preload.js` | 注入页面的 fetch/XHR/WS 钩子 | 由 `runtime_harvest.js` 自动注入 | 补抓未进 network 的调用 |
| `build_perm_tree.py` | 角色×端点矩阵 → 权限树 | `--endpoints F --matrix M --out OUTDIR` | `perm_tree.json`、`perm_matrix.csv` |

### 门禁（Gate）

六个门禁是「产物合格」的机器判据，`scripts/` 每个脚本退出码非 0 时对应门禁即红：

| 门禁 | 判据 | 红了的处置 |
|---|---|---|
| `G1 候选来源` | 每条 `confirmed` 端点有 `src` 且能打开 | 回填 `src`，或降级为 `hint` |
| `G2 体积` | `bundles/` 里任何文件未整段进入上下文 | 删掉上下文里的整段引用，改引行号 |
| `G3 归一` | `path_template` 中数字段已归一，同构合并率 > 0 | 跑归一化规则表，重生成 |
| `G4 三门` | `auth_gates.json` 三门各非空 | 补跑对应角色的运行时采集 |
| `G5 矩阵` | `perm_matrix.csv` 无空格（无 `untested` 未写原因） | 补测或写原因 |
| `G6 交接` | 交接包六件齐全且 `checksum` 已算 | 重跑 `--mode both` 收尾 |

`checksum` = 对 `endpoints.jsonl` 按 `method + host + path_template` 排序后逐行 sha256 再汇总，
用于跨轮次比对「这一版到底新增了什么」。

## 工具与输出约束

这一节是硬约束，不是建议。上下文预算是整条链里最贵的资源，一次误用就让后面的判据全部降级成猜测。

### 大文件禁入上下文

- **>100KB 的 bundle 不进上下文**：一次进 200KB 的压缩 JS，等于把预算烧在一堆变量名上，
  而且模型会开始「看到」并不存在的路径。正确路径是：脚本先抽候选 → 只把候选行（≤20 行）贴进来。
- **>2MB 的 HAR 不进上下文**：`har.har` 只做三件事——用脚本抽 URL 列表、算 `checksum`、留作证据。
- **分片读取**：确实要看 bundle 某段，用 `sed -n '1200,1260p'` 或 `grep -n -A3` 定位到行再读，
  单次不超过 60 行。
- **二进制不进上下文**：`.png`、`.woff2`、`.wasm` 只记路径与大小；`.wasm` 需要时另开任务用专用工具看。

判断口径：**上下文里出现的东西必须是判据的输入**。出现一个变量名、一段 polyfill、一张图标 base64，
都属于噪声，宁可回到脚本里加一条正则。

### grep 必带 head

```bash
# 对：先定位再读
grep -nE '"/(api|v[0-9])/[A-Za-z0-9_./{}$:-]+"' "$BUNDLE_DIR"/app.js | head -n 40

# 错：一条命令刷出 3000 行，预算当场清零
grep -E '"/api' "$BUNDLE_DIR"/app.js
```

硬规则三条：

1. 任何 `grep` / `rg` 都必须跟 `| head -n LIMIT`（`LIMIT` ≤ 60），或先 `grep -c` 看命中量再决定。
2. 需要全量结果时写文件（`> "$OUTDIR/x.txt"`），文件行数用 `wc -l` 报，不把内容倒进上下文。
3. `head` 之后要判「是头部还是采样」：如果命中集中在文件前 40 行，说明正则太宽，收紧再跑。

### 输出目录与格式

```text
OUTDIR/
  scope.txt               # 一行一个 in-scope 主机/域名
  budget.json             # max_requests / max_seconds / max_navs
  bundles/                # 静态资源落盘（>100KB 的只看脚本结果）
  endpoints.static.jsonl  # 静态层候选
  endpoints.runtime.jsonl # 运行时层观测
  endpoints.jsonl         # 合并去重后的唯一端点表
  routes.jsonl            # 路由表（path / component / chunk / lazy）
  chunks.json             # 懒加载分片图
  auth_gates.json         # 三道门结论
  perm_matrix.csv         # 角色×端点矩阵（allow/deny/untested）
  perm_tree.json          # 权限树
  har.har                 # 运行时原始记录（不进上下文）
  report.md               # 结论文档
  notes.md                # 口径、漏点、未解冲突
```

JSONL 一行一对象，字段固定，不许多加 `extra` / `metadata` / `raw` 这类口袋字段：
字段一多，下游就会开始读「恰好存在的那个字段」，而不是契约字段。

## 执行路线图

| 阶段 | 目的 | 主要动作 | 出口判据 | 预算占比 |
|---|---|---|---|---|
| Phase 0 | 分类 | 判形态（SPA/MPA/GraphQL/gRPC/BFF/网关）并选链 | `notes.md` 写下形态与理由 | 5% |
| Phase 1 | 静态 | 落 bundle、查 sourcemap、抽端点与路由 | `endpoints.static.jsonl` 非空或写明「无静态面」 | 20% |
| Phase 2 | 鉴权三门 | 匿名 / 弱凭据 / 认证各跑一轮 | `auth_gates.json` 三门各有结论 | 15% |
| Phase 3 | 运行时 | L1→L2→L3 逐步加深，多角色各跑一遍 | `endpoints.runtime.jsonl` 与 HAR 一致 | 30% |
| Phase 4 | 权限树 | 矩阵 → 树，标出孤儿与 `deny` 依据 | `perm_tree.json` 无孤儿 | 15% |
| Phase 5 | 合并报告 | 差集、归一、去重、写 `report.md` | 完成定义 8 条全绿 | 15% |

阶段之间是硬串行：Phase 3 的输入是 Phase 1 的 `routes.jsonl`（知道该点哪些入口），
Phase 4 的输入是 Phase 2 的三门结论（知道该拿哪几个角色去比）。跳阶段等于用猜测代替证据。

## Phase 0 · 分类

分类决定「走哪条链」，判错的代价是整轮预算打在错的地方。

| 形态 | 识别信号 | 主链 | 关键坑 |
|---|---|---|---|
| SPA（Vue/React/Angular） | 首页 HTML 只有一个 `<div id="root">`；`app.<hash>.js` | 静态抽路由 → 运行时 L2 | 路由懒加载，静态只看主 bundle 会漏一半 |
| MPA（服务端渲染） | 每个 URL 返回完整 HTML，含 `<form>` | `spider_mpa.py` → 表单清单 | 会无限翻页，必须设 `--depth` 与 `--max-urls` |
| Next/Nuxt 混合 | `__NEXT_DATA__` / `__NUXT__` 内联 JSON | 抽内联 JSON 的 `props` → 运行时补 | 数据预取在 `_next/data` 分片里，别只看主 bundle |
| GraphQL | 所有请求打同一路径，body 里 `query`/`operationName` | 运行时抓 body → 抽 operation 名 | 路径只有一个，端点表的维度是 operation 不是 URL |
| gRPC-Web / Connect | `content-type: application/grpc-web+proto` | 抓 proto 描述符与 `method` 头 | 二进制 body，别试图解码，只记 method 名 |
| BFF / 网关 | 前端只打 `/bff/*`，真实服务在网关后 | 只到 BFF 层为止 | 网关后的服务不在 scope，不要顺着猜 |
| 移动端 H5 套壳 | UA 带 `MicroMessenger` / 自有 App UA，接口带签名 | 抓签名参数名（不破） | 签名算法另案，本 skill 只登记 `sign` 参数位 |

分类结论写进 `notes.md`，格式固定一行：

```text
form=SPA(react) evidence=#root+app.8f3a.js routes=lazy(4 chunks) chain=static->runtime-L2
```

## Phase 1 · 静态

### 步骤 1.1 · 落 bundle

```bash
mkdir -p "$OUTDIR/bundles"
# 从首页 HTML 抽脚本引用（不要一次抓整站）
curl -s -H 'User-Agent: MOZILLA_BASELINE' "BASE_URL/" \
  | grep -oE 'src="[^"]+\.js[^"]*"' | head -n 40 | cut -d'"' -f2 > "$OUTDIR/js.list"

while read -r path; do
  name=$(printf '%s' "$path" | tr '/?&=' '____')
  curl -s -H 'User-Agent: MOZILLA_BASELINE' "${BASE_URL%/}$path" -o "$OUTDIR/bundles/$name"
  size=$(wc -c < "$OUTDIR/bundles/$name")
  printf '%s\t%s\n' "$size" "$path" >> "$OUTDIR/bundles.size.tsv"
done < "$OUTDIR/js.list"
```

`bundles.size.tsv` 先看体积：>100KB 的条目只交给脚本，不读原文；<20KB 的可以直接 `grep | head`。

### 步骤 1.2 · 查 sourcemap

```bash
grep -n 'sourceMappingURL' "$OUTDIR"/bundles/*.js | head -n 20
```

有 sourcemap 就先拿 `sources` 列表——**能拿到原始路由表就不要在压缩代码里猜**：

```bash
curl -s "${BASE_URL%/}/static/js/app.8f3a.js.map" -o "$OUTDIR/bundles/app.js.map"
python - <<'PY' > "$OUTDIR/sourcemap.sources.txt"
import json, pathlib
data = json.loads(pathlib.Path("OUTDIR_PLACEHOLDER/bundles/app.js.map").read_text("utf-8"))
for name in data.get("sources", []):
    print(name)
PY
wc -l "$OUTDIR/sourcemap.sources.txt"
```

`sources` 里带 `src/views/`、`src/router/`、`src/api/` 的条目就是高价值目标，优先抽这些文件对应的
`sourcesContent`（若存在），再跑端点正则。

### 步骤 1.3 · 抽端点候选

```bash
python scripts/harvest_static.py \
  --input "$OUTDIR/bundles" \
  --out "$OUTDIR/endpoints.static.jsonl" \
  --max-file-bytes 5242880 \
  --limit-per-file 400
wc -l "$OUTDIR/endpoints.static.jsonl"
```

脚本只做三件事：按正则抽候选、按前缀白名单过滤、写 JSONL 并打 `confidence=hint`。
它**不判定可达性**，也不猜 method——没有 method 的候选写 `method=null`，由 Phase 3 补。

### 步骤 1.4 · 抽路由表与分片

```bash
python scripts/extract_route_map.py --input "$OUTDIR/bundles" --out "$OUTDIR"
head -n 20 "$OUTDIR/routes.jsonl"
```

`routes.jsonl` 一行一条路由：`{"path":"/orders/:id","component":"OrderDetail","chunk":"orders.[hash].js","lazy":true}`。
`lazy=true` 的条目必须在 Phase 3 里被真实触发过一次，否则标 `unvisited=true` 并写进 `notes.md` 的漏点段。

### 步骤 1.5 · 静态层出口

静态层的出口不是「抽到多少条」，而是**给出该点哪些入口**：

```bash
# 一级导航：菜单文案 + 链接
grep -oE 'href="/[A-Za-z0-9_/-]*"' "$OUTDIR"/bundles/*.js | head -n 30 | sort -u
# 路由常量：path: '/x'
grep -nE "path\s*:\s*'/[^']+'" "$OUTDIR"/bundles/*.js | head -n 40
```

这两条输出直接决定 Phase 3 的 `--nav` 清单（≤20 条）。清单写 `$OUTDIR/nav.txt`，一行一个路径。

## Phase 2 · 鉴权三道门

鉴权不是「有没有登录」，而是三道门各自能过到哪一层。三门跑完，端点表才有「谁看得见」这一维。

| 门 | 凭据 | 目的 | 通过判据 | 失败判据 |
|---|---|---|---|---|
| 门 1 匿名 | 无 | 建立登录前可观测面 | 首页/公开接口 `200` | 全站 302 到登录页，记 `gated_all` |
| 门 2 弱凭据 | 任意假 token / 空 `Authorization` / 过期 `COOKIE` | 分辨「未认证」与「已认证但无权」 | 返回结构化 `401` 且带业务错误码 | 返回 `500`（实现缺陷，单独记 finding） |
| 门 3 认证 | 授权 `COOKIE` / `Bearer` | 真正看到登录后接口面 | 同一路径状态码从 `401` 变 `200` | 仍是 `401/403`，记 `role_mismatch` |

### 步骤 2.1 · 门 1 匿名基线

```bash
for p in $(cat "$OUTDIR/nav.txt"); do
  code=$(curl -s -o /dev/null -w '%{http_code}' -H 'User-Agent: MOZILLA_BASELINE' "${BASE_URL%/}$p")
  printf '%s\t%s\n' "$code" "$p"
done | tee "$OUTDIR/gate1.tsv" | head -n 20
```

### 步骤 2.2 · 门 2 弱凭据

只发 `Authorization: Bearer INVALID_TOKEN_PLACEHOLDER` 与一条空 `COOKIE`，**每主机 ≤5 次**：

```bash
curl -s -o /dev/null -w '%{http_code}\n' \
  -H 'Authorization: Bearer INVALID_TOKEN_PLACEHOLDER' \
  "${BASE_URL%/}/api/v1/users/me"
```

判读：`401` + `{"code":-1001,"msg":"token expired"}` 说明认证链路正常；`500` + 堆栈说明鉴权中间件
把空 token 当对象解引用——这是 `verify` 要的负证据，记 `auth_impl_flaw`。

### 步骤 2.3 · 门 3 认证

```bash
export COOKIE='SESSION_PLACEHOLDER'
curl -s -c /tmp/cookies.txt -b "$COOKIE" -o /dev/null -w '%{http_code}\n' "${BASE_URL%/}/api/v1/users/me"
```

门 3 的产物是 `auth_gates.json`：

```json
{"gates":[{"gate":"anonymous","evidence":"gate1.tsv#L3","result":"pass"},
          {"gate":"weak","evidence":"gate2.tsv#L1","result":"pass","note":"401+code-1001"},
          {"gate":"authed","evidence":"gate3.tsv#L1","result":"pass","role":"ROLE"}],
 "gated_all":false, "role_mismatch":[]}
```

三门结论必须**分角色**：有 `ROLE` 个身份就写 `ROLE` 份，权限树要靠这个维度做差。

## Phase 3 · 运行时 L1/L2/L3

运行时是唯一能拿到真实 method/body/状态码的一层。三个阶段递进，每一步都要有「为什么还要往下走」的理由。

### L1 · 首屏

```bash
node scripts/runtime_harvest.js \
  --base-url BASE_URL --outdir "$OUTDIR" \
  --depth L1 --coverage depth \
  --cookie "$COOKIE" --nav "$OUTDIR/nav.txt"
```

L1 只打开首页、等 `networkidle`（上限 15s）、录所有 XHR/fetch/WS。
产出的 `endpoints.runtime.jsonl` 已经带真实 `method`、`status_code`、`content_type`、`req_bytes`、`res_bytes`。

### L2 · 跟随导航

```bash
node scripts/runtime_harvest.js \
  --base-url BASE_URL --outdir "$OUTDIR" \
  --depth L2 --coverage coverage --max-navs 20 --rate 800
```

L2 的判停口径：连续 3 个导航页没有产生新的 `(method, path_template)` 组合即收敛，
不必把导航清单跑完——清单里 80% 的页面是同一套模板。

### L3 · 交互触发

```bash
node scripts/runtime_harvest.js \
  --base-url BASE_URL --outdir "$OUTDIR" \
  --depth L3 --coverage both --interactive --max-actions 60 --rate 500
```

L3 只做**幂等交互**：展开详情、切标签、翻第一页、打开筛选面板。`--interactive` 是显式开关，
关掉时脚本对任何 `button` 只做「可见性登记」不点击——这是为了防止误触「提交/删除/发布」。

### 多角色采集

```bash
for role in ROLE_A ROLE_B; do
  cookie_var="COOKIE_${role}"
  node scripts/runtime_harvest.js --base-url BASE_URL \
    --outdir "$OUTDIR/roles/$role" --depth L2 --coverage coverage \
    --cookie "${!cookie_var}" --no-static-share
done
```

每个角色一个子目录，产出同结构。角色间差集就是权限树的原始材料：

```bash
comm -13 <(sort "$OUTDIR/roles/ROLE_A/paths.txt") <(sort "$OUTDIR/roles/ROLE_B/paths.txt") \
  > "$OUTDIR/role_delta.txt"
head -n 20 "$OUTDIR/role_delta.txt"
```

### `preload.js` 的作用

有的前端把请求包在自己的 SDK 里（`request(...)` 走 `fetch` 但被 polyfill 改写），network 事件里只看到
一个 `POST /bff`。`preload.js` 在 `document_start` 注入，包一层 `window.fetch`、`XMLHttpRequest.prototype.open/send`、
`WebSocket` 构造器，把**调用点的栈顶文件名 + 参数名**一起塞进 `window.__APIAS_CALLS__`，
由 `runtime_harvest.js` 在退出前一把取走。

```bash
node scripts/runtime_harvest.js --base-url BASE_URL --outdir "$OUTDIR" \
  --preload scripts/preload.js --depth L2
```

`preload.js` 只写内存、不发请求、不改响应体，退出前把 `__APIAS_CALLS__` 序列化成一个文件，
所以它对目标的行为影响是「零网络副作用」。

## Phase 4 · 权限树还原

权限树 = 「角色 → 菜单 → 可触发端点 → 状态码」。它不是从接口文档抄的，是从矩阵反推的。

### 步骤 4.1 · 矩阵

```bash
python scripts/build_perm_tree.py \
  --endpoints "$OUTDIR/endpoints.jsonl" \
  --matrix "$OUTDIR/perm_matrix.csv" \
  --out "$OUTDIR"
```

`perm_matrix.csv` 三列起：`role,endpoint_id,verdict`，`verdict ∈ {allow, deny, untested}`。
`untested` 必须跟一个 `why` 列（`no_credential` / `not_reached` / `out_of_scope`），空 `why` 的门禁 `G5` 会红。

### 步骤 4.2 · 判定口径

| 观测 | verdict | 说明 |
|---|---|---|
| `200/204` 且响应体是业务数据 | `allow` | 允许，记 `evidence` |
| `403` + 业务错误码（如 `-1002`） | `deny` | 拒绝是**正面结论**，说明端点存在且受控 |
| `302` 到登录页 | `deny(unauth)` | 未认证重定向，与 `403` 分开记 |
| `404` | 不进树 | 端点在这条路径上不存在，回静态层重核 |
| `500` | `untested(server_error)` | 实现缺陷，单独记 finding，不写 allow/deny |

### 步骤 4.3 · 树的形状

```text
ROLE_A
  ├─ menu:订单管理        endpoint:GET /api/orders        allow
  │   ├─ menu:订单详情    endpoint:GET /api/orders/{id}   allow
  │   └─ menu:导出        endpoint:GET /api/orders/export deny(403)
  └─ menu:系统设置        endpoint:GET /api/settings      deny(302)
```

三条硬规则：

1. **孤儿节点**（有菜单无端点）标 `menu_only=true`，并写「菜单是前端硬编码还是按权限下发的」这一判断依据。
2. **端点无父菜单**（有端点无菜单）挂到 `unmapped` 下，这类端点往往是隐藏接口，价值最高。
3. **deny 节点保留**：权限树的价值一半在「谁能做什么」，另一半在「谁被挡住了什么」——`deny` 是 `input`
   做越权的起点。

## Phase 5 · 合并与报告

### 步骤 5.1 · 两层的差集

```bash
python - <<'PY'
import json, pathlib
def load(p):
    return {(o["method"] or "?", o["path_template"]) for o in
            map(json.loads, pathlib.Path(p).read_text("utf-8").splitlines()) if o}
static = load("OUTDIR_PLACEHOLDER/endpoints.static.jsonl")
runtime = load("OUTDIR_PLACEHOLDER/endpoints.runtime.jsonl")
print("static_only", len(static - runtime))
print("runtime_only", len(runtime - static))
PY
```

- `static_only`：被 feature flag 关掉的死代码，或需要特定角色才加载的分片。标 `dormant=true`。
- `runtime_only`：动态拼接路由。标 `dynamic=true`，并在 `src` 里指向 `preload.js` 的调用点记录。

### 步骤 5.2 · 归一化与合并

归一规则表（顺序即优先级）：

| 段形态 | 归一为 | 例 |
|---|---|---|
| 纯数字 | `{id}` | `/orders/1001` → `/orders/{id}` |
| uuid v4 | `{uuid}` | `/files/8f3a-...` → `/files/{uuid}` |
| `YYYY-MM-DD` / 时间戳 | `{date}` / `{ts}` | `/report/2026-12-14` → `/report/{date}` |
| base64url ≥16 字符 | `{blob}` | 只在确认是 id 时归一，否则保留 |
| 已有 `:id` 风格 | `{id}` | `/orders/:id` → `/orders/{id}` |

合并后同 `(method, host, path_template)` 只留一行，`sample_paths` 保留 ≤5 条真实样例并记 `truncated`。

### 步骤 5.3 · 报告

```text
# api-recon 报告 · TASK_ID
## 1 范围与预算      scope.txt / budget.json 摘要
## 2 形态判定        form=... evidence=...
## 3 端点面          confirmed N / hint M / dormant K / dynamic J
## 4 鉴权三门        每门结果 + evidence
## 5 权限树          ROLE 数 / 节点数 / 孤儿数 / deny 数
## 6 差集与漏点      unvisited 路由、untested 格子及原因
## 7 证据索引        OUTDIR 相对路径 + 行号
## 8 交接            下游读哪几个文件
```

报告里每条结论必须带 `src`，格式 `endpoints.jsonl#L42`。没有 `src` 的句子一律删掉——
它要么是推断，要么是幻觉，两者都不该进报告。

## 失败模式

### FM-AR1 · 把 bundle 整段读进上下文，靠「眼睛找接口」

- 现象：上下文里躺着 180KB 压缩 JS，报告的端点表 40 条里有 12 条在 bundle 里根本搜不到。
- 根因：绕过脚本抽取，直接肉眼扫压缩代码；变量名混淆后模型会自动「补全」看起来合理的路径。
- 止损：清掉上下文里的整段引用，改用 `harvest_static.py` 出候选；报告里每条端点必须能 `grep -n` 命中原文行。

### FM-AR2 · 静态候选直接当 confirmed

- 现象：`endpoints.jsonl` 里 300 条全 `confirmed`，实际可达率不到三成，`verify` 全量误报。
- 根因：正则命中注释、mock 常量、教程示例、`/api/example/demo`，没有做可达性复验。
- 止损：静态命中一律 `confidence=hint`；只有运行时抓到，或 `GET/HEAD` 拿到 `200/401/403` 才升 `confirmed`。

### FM-AR3 · 只跑静态，漏掉拼接型路由

- 现象：静态 12 条，浏览器点开一次发出 60 条 XHR，其中一半路径在 bundle 里搜不到。
- 根因：`base + '/' + mod + '/' + act` 这类运行时拼接，正则静态看不到。
- 止损：补 L2 运行时采集；拼接型端点标 `dynamic=true` 并把 `preload.js` 的调用点栈作为 `src`。

### FM-AR4 · 软 404 把「端点存在」判成「端点可用」

- 现象：`/api/v1/orders` 与 `/api/v1/zzz` 都返回 `200` + `{"code":0,"data":[]}`。
- 根因：网关对未知 API 统一返回空数据集，`status_code` 不足以判存在性。
- 止损：建 API 软 404 基线（3 条随机路径的 `content_length` + 响应体哈希）；命中条目必须与基线有
  `length` 差异或 `data` 非空，否则判 `soft404` 不进端点表。

### FM-AR5 · GraphQL 按 URL 建表，端点表只有 1 行

- 现象：`endpoints.jsonl` 只有一个 `POST /graphql`，下游完全不知道有哪些 operation。
- 根因：端点维度选错——GraphQL 的维度是 `operationName`，不是 path。
- 止损：把 `operationName` + 变量名清单作为端点表的一列（`op` 字段）；`path_template` 写 `/graphql#QueryName`。

### FM-AR6 · 弱凭据门打成「认证绕过」

- 现象：用 `Authorization: Bearer INVALID` 拿到 `200`，报告里写「未授权访问」。
- 根因：网关对非法 token 降级成匿名身份；`200` 返回的是公开数据，不是越权数据。
- 止损：门 2 的判据是「响应体是否含身份相关字段（`userId`/`tenantId`/`roles`）」；含则升级为 finding
  并交 `auth` 复核，不含则只记 `anonymous_equivalent`。

### FM-AR7 · 运行时把「跳转链」丢了

- 现象：`endpoints.runtime.jsonl` 里 `status_code=302`，但没有任何字段说明跳到哪；下游复现时停在登录页。
- 根因：采集时只听 `response`，没跟 `request redirect` 链，也没存 `final_url`。
- 止损：每条记录必须含 `final_url` 与 `redirect_chain[]`（≤5 跳）；302 条目必须能看出目标页，
  否则记 `redirect_unknown` 并补抓一次。

### FM-AR8 · 权限树把「菜单」当「权限」

- 现象：`ROLE_B` 的菜单里没有「系统设置」，报告结论「ROLE_B 无系统设置权限」；实际 `GET /api/settings` 返回 `200`。
- 根因：菜单是前端按角色硬编码的展示逻辑，不是鉴权判据；只看了 UI 没打接口。
- 止损：权限树每个 `deny` 必须有状态码证据；只有菜单差异的一律标 `menu_only=true` 且 verdict 写 `untested`。

### FM-AR9 · 预算被 L3 交互吃光

- 现象：L3 点了 400 次，端点只新增 6 条，后面 Phase 4/5 没时间做。
- 根因：`--interactive` 没设 `--max-actions`，脚本在列表页反复翻页。
- 止损：L3 默认 `--max-actions 60`、`--rate 500`；连续 5 次交互无新端点即停，剩余交互写 `not_covered` 进 `notes.md`。

## 判据与停止条件

### 判据（端点级）

| # | 判据 | 终态 | 可观测信号 |
|---|---|---|---|
| AR-01 | 端点可被下游无歧义复现 | `confirmed` | `method + final_url + 必需标头` 齐全，两次复跑同码 |
| AR-02 | 端点存在、需身份 | `confirmed` + `auth_hint` | 匿名 `401`，带授权凭据 `200`（同一路径） |
| AR-03 | 端点存在、被角色挡住 | `confirmed` + `deny` | `403` + 业务错误码，换另一角色 `200` |
| AR-04 | 端点只是静态候选 | `hint` | 只有 bundle 命中，运行时零观测 |
| AR-05 | 端点疑似软 404 | `soft404` | 与随机路径基线同长度同哈希 |
| AR-06 | 端点已下线 | `dormant` | 静态有、运行时 `404/410`，且两轮一致 |
| AR-07 | GraphQL operation | `confirmed` + `op` | `operationName` 与响应 `data` 键一致 |
| AR-08 | 动态拼接路由 | `confirmed` + `dynamic` | 运行时观测 + `preload.js` 调用点栈 |

### 停止条件（何时收手）

1. **收敛**：连续 2 轮运行时采集没有新增 `(method, path_template)` → 停 Phase 3。
2. **预算**：`budget.json` 任一维度到 80% → 停当前 Phase，写 `blocked(budget)`，不硬跑到超时。
3. **三门全绿**：门 1/2/3 各有结论且无冲突 → 不再加角色，直接进 Phase 4。
4. **矩阵闭合**：`untested` 只剩「无凭据」一类原因 → 停 Phase 4（其余原因属越界或不可达）。
5. **孤儿收敛**：连续两次树构建孤儿数不变 → 把孤儿写 `menu_only` 收尾，不再逐个追。
6. **异常放大**：单角色请求错误率 >30%（5xx/超时）→ 立即停，判「目标不稳」，写 `blocked(stability)`。
7. **体量失控**：`bundles/` 总量 >300MB 或单文件 >10MB → 停静态层，改「只跑运行时」。
8. **越界信号**：出现 scope 之外的域或第三方回调 → 立即打标剔除，不继续追该分支。

### 终态的四个值

只用 `confirmed` / `hint` / `dormant` / `soft404` 加两个修饰（`dynamic`、`deny`），
不许出现 `maybe` / `unknown` / `TODO`——含糊的值等于把判断推给下游。

## 工具选择表

| 场景 | 首选 | 备选 | 为什么 | 何时不要用 |
|---|---|---|---|---|
| 找 bundle 清单 | 首页 HTML `grep -oE 'src=' \| head` | `httpx -json` | 只取需要的，不刷整站 | 直接 `wget -r` 整站（预算与噪声双爆） |
| 抽端点候选 | `harvest_static.py` | `grep -nE '"/api/...' \| head -n 40` | 结构化输出，可复跑 | 肉眼读压缩代码 |
| 抽路由表 | `extract_route_map.py` | sourcemap `sources` 列表 | 拿到懒加载分片图 | 只看主 bundle 就下结论 |
| 解 sourcemap | `sourcesContent` 直取 | 反查 `sources` 路径 | 原始路由表最准 | 手工还原混淆（成本远超收益） |
| MPA 爬取 | `spider_mpa.py`（仅 GET） | `katana -d 2` | 同源限速、可控深度 | 无 `--max-urls` 的裸爬 |
| SPA 运行时 | `runtime_harvest.js` L2 | 浏览器 DevTools 手工 | 一次拿 method/body/状态码 | 带 `--interactive` 却无 `--max-actions` |
| 补抓 SDK 请求 | `preload.js` | 读 bundle 里的 SDK 源码 | 零网络副作用的钩子 | 直接在页面里改 `fetch` 原型做持久化改动 |
| 鉴权三门 | `curl -w '%{http_code}'` | `http_request` | 单点、可控、易复现 | 门 2 用真实凭据（混淆了门 2 与门 3） |
| 权限矩阵 | `build_perm_tree.py` | 手工 CSV | 归一与门禁都在脚本里 | 直接在报告里手写「无权限」 |
| 差集比对 | `comm` / `python` 集合 | `jq -s` | 线性、可复跑 | 用 Excel 目测 |
| 大文件观察 | `wc -c` + 脚本 | `sed -n 'A,Bp'` | 只取需要的行 | `cat` 整个 bundle |
| 证据落盘 | `OUTDIR` 相对路径 + 行号 | `file://` 链接 | 可定位、可交接 | 贴响应体原文（体积与脱敏双风险） |

选型三条硬约束：

1. 一个意图只选一个主工具，第二个只做交叉验证并标「佐证」。
2. 先被动后主动、先只读后写入；`mutating` 请求必须在 `notes.md` 里有回滚方式。
3. 任何工具输出都只是 `signal`，终态由「判据」决定，不由工具日志决定。

## 通用说明

- **凭据处理**：`COOKIE` 只经环境变量传递，报告与日志里一律 `COOKIE#<sha8>`；`notes.md` 不出现凭据原文。
- **多角色**：角色数上限 3（匿名 + 两个身份）。再多就分任务跑，别在一个 `OUTDIR` 里堆 5 套目录。
- **时区**：所有时间戳用任务时区的 ISO 8601 带偏移（`+08:00`），`first_seen_ts` 与 `last_seen_ts` 都写。
- **编码**：bundle 可能带 BOM 或 GBK 声明，读取一律 `errors="replace"`，解码失败不中断整轮。
- **Windows**：路径分隔符统一 `/`；`OUTDIR` 用正斜杠，脚本内部 `Path` 处理。
- **可复跑**：每个 Phase 的产物都能由命令重新生成；手改过的文件必须在 `notes.md` 标注「手工修正」。
- **失败即证据**：`404` / `403` / 超时都是结论（分别对应「不存在」「有权限控制」「不可达」），不要因为「没打通」就丢掉。

## 附加资源

| 文件 | 用途 |
|---|---|
| `reference.md` | grep 配方、配置模板、排障手册、按框架分类的路由还原步骤 |
| `scripts/harvest_static.py` | 静态端点候选抽取 |
| `scripts/extract_route_map.py` | 路由表与懒加载分片抽取 |
| `scripts/spider_mpa.py` | 同源多页站 BFS 爬取 |
| `scripts/runtime_harvest.js` | Playwright 运行时采集 |
| `scripts/preload.js` | fetch/XHR/WS 钩子（零网络副作用） |
| `scripts/build_perm_tree.py` | 矩阵 → 权限树 |
| `scripts/package.json` | 脚本的 Node 侧清单（无外部依赖，`playwright` 由环境提供） |
| `templates/config.template.json` | 一次运行的完整配置模板（含全部占位符） |

上手顺序：`templates/config.template.json` 填占位符 → `harvest_static.py` → `runtime_harvest.js` L1 →
看 `endpoints.runtime.jsonl` 是否成形 → 再决定是否进 L2/L3 与多角色。别一上来就跑 `both`。
