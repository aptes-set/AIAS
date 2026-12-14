# api-recon · reference

`SKILL.md` 讲判据与阶段，本文件只放**可复制的东西**：grep 配方、按框架分类的路由还原步骤、
配置模板、脚本参数速查、排障手册。所有命令里的 `TARGET` / `BASE_URL` / `OUTDIR` / `COOKIE` /
`BUNDLE_DIR` / `LIMIT` 都是占位符；`LIMIT` 默认 40，永远跟着 `head` 走。

阅读顺序建议：先「一、快速索引」定位到需要的配方，再回 `SKILL.md` 确认该配方的判据归属。
本文件不重复判据，重复了就会有两份互相漂移的真相。

## 一、快速索引

| 我要做的事 | 跳转 | 命令入口 |
|---|---|---|
| 从首页找 JS 清单 | 二 · 2.1 | `grep -oE 'src="[^"]+\.js"' \| head` |
| 从 bundle 抽路径 | 二 · 2.3 | `harvest_static.py` |
| 抽 GraphQL operation | 二 · 2.7 | `grep -nE 'operationName' \| head` |
| 还原 Vue/React 路由 | 三 | `extract_route_map.py` |
| 跑运行时采集 | 四 | `runtime_harvest.js` |
| 补抓 SDK 内部请求 | 四 · 4.4 | `preload.js` |
| 算角色差集 | 五 · 5.2 | `comm -13 <(...) <(...)` |
| 生成权限树 | 五 · 5.4 | `build_perm_tree.py` |
| 填一次运行的配置 | 六 | `templates/config.template.json` |
| 排障（TLS/代理/编码/超时） | 八 | 逐节 |

## 二、静态提取配方

### 2.1 首页 → JS 清单

```bash
curl -s -H 'User-Agent: MOZILLA_BASELINE' "BASE_URL/" > "$OUTDIR/index.html"
grep -oE '(src|href)="[^"]+\.(js|mjs)[^"]*"' "$OUTDIR/index.html" | head -n 40 | cut -d'"' -f2 \
  | sort -u > "$OUTDIR/js.list"
wc -l "$OUTDIR/js.list"
```

注意三种写法都要覆盖：`src="..."`、`href="...preload..."`、`<link rel="modulepreload">`。
只有 `modulepreload` 的站点（Vite 产物）在 `src` 正则会全军覆没——加一条：

```bash
grep -oE 'rel="modulepreload"[^>]*href="[^"]+"' "$OUTDIR/index.html" | head -n 40
```

### 2.2 判断是否压缩 / 是否有 sourcemap

```bash
# 压缩判定：平均行长 > 500 基本就是压缩过的
awk '{ t += length($0); n += 1 } END { print (n ? int(t/n) : 0) }' "$OUTDIR/bundles/app.js"
# sourcemap 指针
grep -n 'sourceMappingURL' "$OUTDIR"/bundles/*.js | head -n 10
# 是否有内联 base64 sourcemap（体积会翻倍）
grep -c 'sourceMappingURL=data:application/json' "$OUTDIR"/bundles/*.js
```

### 2.3 通用路径抽取（带 head）

```bash
# 引号里的绝对路径
grep -oE '"/[A-Za-z0-9_][A-Za-z0-9_./{}$:-]*"' "$BUNDLE_DIR"/app.js | head -n LIMIT | sort -u
# 带 /api 前缀的（优先）
grep -oE '"/?(api|rest|graphql|bff|v[0-9]+)/[A-Za-z0-9_./{}$:-]*"' "$BUNDLE_DIR"/*.js \
  | head -n LIMIT | cut -d: -f2- | sort -u
# 模板字符串里的路径（反引号）
grep -oE '`/[A-Za-z0-9_./${}:-]+`' "$BUNDLE_DIR"/app.js | head -n LIMIT | sort -u
```

三条口径：

1. 先 `grep -c` 看命中量，再决定 `head` 取多少；命中 >2000 说明正则太宽。
2. `sort -u` 一定要在 `head` **之后**，否则先排序会把头部样本变成字典序样本，丢掉「热点簇」信息。
3. 抽出来的路径不能直接当端点：缺 method、缺 host，`confidence=hint`。

### 2.4 fetch / axios / XHR 调用点

```bash
# fetch('...') / fetch("...")
grep -nE "fetch\(\s*['\"\`][^'\"\`]+" "$BUNDLE_DIR"/app.js | head -n LIMIT
# axios.get/post/put/delete
grep -nE "axios\.(get|post|put|patch|delete)\(\s*['\"\`][^'\"\`]+" "$BUNDLE_DIR"/app.js | head -n LIMIT
# request({url: '...'}) 形式
grep -nE "url\s*:\s*['\"\`][^'\"\`]+" "$BUNDLE_DIR"/app.js | head -n LIMIT
# 业务封装：xxxApi.getXxx(...)
grep -nE "[A-Za-z]+Api\.(get|list|query|fetch|save|update)[A-Z][A-Za-z]*\(" \
  "$BUNDLE_DIR"/app.js | head -n LIMIT
```

第 4 条配方是**最有价值**的一条：现代前端普遍把接口封在 `orderApi.list()` 这类方法里，
最后给下游 `input` 的「参数位」信息往往就藏在这些方法的参数名里。

### 2.5 参数名抽取

```bash
# 对象字面量的键名（body 参数候选）
grep -oE '\b[A-Za-z_][A-Za-z0-9_]{1,24}\s*:' "$BUNDLE_DIR"/app.js | head -n LIMIT | sort -u
# 常见分页/排序参数（高价值固定集）
grep -oE '\b(page|pageSize|size|limit|offset|orderBy|sort|sortBy|order|begin|end|startDate|endDate)\b' \
  "$BUNDLE_DIR"/app.js | sort | uniq -c | sort -rn | head -n 20
# 路由参数（Vue/React 通用）
grep -oE '(:[a-z][A-Za-z0-9_]*|\{[a-z][A-Za-z0-9_]*\})' "$BUNDLE_DIR"/app.js | head -n LIMIT | sort -u
```

`uniq -c` 的计数是有用信号：出现 30 次的 `pageSize` 说明有分页，出现 1 次的 `debug` 说明有调试开关。

### 2.6 分片与懒加载图

```bash
# webpack：chunk 名到 hash 的映射
grep -oE '"[a-z0-9_-]+"\s*:\s*"[0-9a-f]{8,}"' "$BUNDLE_DIR"/runtime*.js | head -n LIMIT
# Vite：动态 import 的相对路径
grep -oE 'import\("\./[A-Za-z0-9_.\/-]+\.js"\)' "$BUNDLE_DIR"/app.js | head -n LIMIT | sort -u
# Next：_next/static/chunks
grep -oE '_next/static/[a-z]+/[A-Za-z0-9_.\/-]+' "$BUNDLE_DIR"/app.js | head -n LIMIT | sort -u
```

拿到分片清单后再回到 2.3 逐片抽——**主 bundle 往往只是框架代码**，业务路径全在分片里。
这一步漏掉，就是 `FM-AR3`（只跑静态漏一半）。

### 2.7 GraphQL

```bash
# operationName
grep -oE '"(query|mutation|subscription)\s+[A-Za-z0-9_]+' "$BUNDLE_DIR"/app.js | head -n LIMIT | sort -u
# gql 模板里的 operation
grep -nE '(query|mutation)\s+[A-Za-z0-9_]+\s*[({]' "$BUNDLE_DIR"/app.js | head -n LIMIT
# 变量名
grep -nE '\$[A-Za-z][A-Za-z0-9_]*\s*:' "$BUNDLE_DIR"/app.js | head -n LIMIT
```

GraphQL 的端点表维度是 `operationName`，写成 `path_template=/graphql#GetUserOrders`。
`subscription` 要单独列：它走 WS，运行时采集要开 `WebSocket` 监听（`preload.js` 已含）。

### 2.8 开关 / 死代码识别

```bash
# feature flag 常量
grep -oE '\b(enable|disable|feature|flag|toggle)[A-Z][A-Za-z0-9_]*' "$BUNDLE_DIR"/app.js \
  | head -n LIMIT | sort -u
# 环境分支
grep -oE '"(development|production|staging|test)"' "$BUNDLE_DIR"/app.js | sort | uniq -c
```

命中大量 flag 的站点，`static_only` 集合里会有一堆「代码有、线上无」的端点——它们不是错的，
要在报告里标 `dormant`，别直接删。

## 三、按框架还原路由

### 3.1 Vue Router

```bash
# v3：new Router({routes:[{path:'/x',component:...}]})
grep -nE "path\s*:\s*'/" "$BUNDLE_DIR"/*.js | head -n LIMIT
# v4：createRouter({routes})
grep -nE "createRouter\(|routes\s*:\s*\[" "$BUNDLE_DIR"/*.js | head -n LIMIT
# 懒加载
grep -nE "component\s*:\s*\(\)\s*=>\s*import\(" "$BUNDLE_DIR"/*.js | head -n LIMIT
# 路由守卫（鉴权逻辑源头）
grep -nE "beforeEach|beforeResolve|router\.beforeEach" "$BUNDLE_DIR"/*.js | head -n LIMIT
```

`beforeEach` 里的判断就是**前端权限模型**的原文，权限树的第一版可以直接从这里抄结构，
但必须用后端状态码复核（`FM-AR8`）。

### 3.2 React Router

```bash
grep -nE '<Route[^>]*path=' "$BUNDLE_DIR"/*.js | head -n LIMIT
grep -nE 'useRoutes\(|createBrowserRouter\(' "$BUNDLE_DIR"/*.js | head -n LIMIT
grep -nE "lazy\s*:\s*\(\)\s*=>\s*import\(" "$BUNDLE_DIR"/*.js | head -n LIMIT
```

### 3.3 Next.js

```bash
# 页面清单（构建产物里 pages 目录结构）
grep -oE '"(/[A-Za-z0-9_\-\[\]]*)+"' "$BUNDLE_DIR"/app.js | head -n LIMIT | sort -u
# 数据预取
grep -nE 'getServerSideProps|getStaticProps|useSWR\(' "$BUNDLE_DIR"/*.js | head -n LIMIT
# 内联数据（首屏 JSON，含真实字段名）
grep -oE '__NEXT_DATA__' "$OUTDIR/index.html" | head -n 1
```

`__NEXT_DATA__` 里有 `pageProps`，字段名就是接口字段名——比正则猜参数名准确得多。

### 3.4 Angular

```bash
grep -nE "path\s*:\s*'[^']+',\s*component" "$BUNDLE_DIR"/*.js | head -n LIMIT
grep -nE 'canActivate|canLoad' "$BUNDLE_DIR"/*.js | head -n LIMIT
grep -nE 'HttpClient\.(get|post|put|delete)<' "$BUNDLE_DIR"/*.js | head -n LIMIT
```

### 3.5 服务端渲染 MPA

```bash
# 表单与字段
grep -oE '<form[^>]*action="[^"]*"' "$OUTDIR/index.html" | head -n 20
grep -oE '<input[^>]*name="[^"]*"' "$OUTDIR/index.html" | head -n 40
# 分页链接
grep -oE 'href="[^"]*(page|p)=[0-9]+"' "$OUTDIR/index.html" | head -n 20
```

MPA 的接口面就藏在 form 的 `action` + `input` 的 `name` 里；这些是**确定性字段**，不需要猜。

## 四、运行时配方

### 4.1 最小 L1

```bash
node scripts/runtime_harvest.js \
  --base-url BASE_URL \
  --outdir "$OUTDIR" \
  --depth L1 \
  --cookie "$COOKIE" \
  --timeout-ms 15000
```

L1 的判读：`endpoints.runtime.jsonl` 里若出现 `content-type: text/html` 的 XHR，说明前端在拿 HTML 片段
做局部渲染（老式 jQuery 站点），这类请求本身就是接口，要进端点表并标 `fragment=true`。

### 4.2 L2 铺导航

```bash
node scripts/runtime_harvest.js \
  --base-url BASE_URL --outdir "$OUTDIR" \
  --depth L2 --coverage coverage \
  --max-navs 20 --rate 800 \
  --nav "$OUTDIR/nav.txt"
```

`--nav` 是显式清单；不给时脚本自己从首页 `a[href^="/"]` 里取，取到的第一页往往是「更多」按钮，
所以**优先给清单**。

### 4.3 L3 交互（幂等）

```bash
node scripts/runtime_harvest.js \
  --base-url BASE_URL --outdir "$OUTDIR" \
  --depth L3 --coverage both --interactive \
  --max-actions 60 --rate 500 --blocked-text '删除,提交,发布,支付,注销'
```

`--blocked-text` 是最后一道保险：文本命中的按钮一律不点。它比不上人工判读，但比「见到按钮就点」安全得多。

### 4.4 preload 钩子

```bash
node scripts/runtime_harvest.js --base-url BASE_URL --outdir "$OUTDIR" \
  --depth L2 --preload scripts/preload.js
```

`preload.js` 记录三样东西：

| 字段 | 含义 | 用途 |
|---|---|---|
| `kind` | `fetch` / `xhr` / `ws` | 分辨调用通道 |
| `url` | 原始入参（拼接前） | 识别动态拼接模板 |
| `stack` | 调用点栈顶框架文件名 | 定位是哪个模块发的请求 |

栈顶文件名的价值：`orderService.js` 里发的请求，参数语义与 `order` 相关；下游 `input` 靠它判断参数重要性。

### 4.5 HAR 抽样与体积控制

```bash
# HAR 一律用脚本处理，不进上下文
python - <<'PY'
import json, pathlib
har = json.loads(pathlib.Path("OUTDIR_PLACEHOLDER/har.har").read_text("utf-8"))
entries = har["log"]["entries"]
print("entries", len(entries))
for e in entries[:40]:
    req = e["request"]
    print(req["method"], req["url"].split("?")[0], e["response"]["status"])
PY
```

只打印前 40 条用于「格式是否对」，其余靠 `endpoints.runtime.jsonl`。HAR 本体留作证据，不复读。

### 4.6 WebSocket

```bash
grep -oE 'wss?://[^"'"'"' ]+' "$OUTDIR/har.har" | head -n 20 | sort -u
```

WS 不进 `path_template` 体系（无 method），单独落 `ws_endpoints.jsonl`，字段 `url`、`protocol`、`first_frame_bytes`。
帧内容不解码——那是另一件事，且容易越界。

## 五、合并与权限树配方

### 5.1 归一化规则（可直接照抄）

| 段 | 正则 | 替换 |
|---|---|---|
| 纯数字 | `^[0-9]{1,12}$` | `{id}` |
| uuid | `^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-...$` | `{uuid}` |
| 日期 | `^[0-9]{4}-[0-9]{2}-[0-9]{2}$` | `{date}` |
| 毫秒时间戳 | `^[0-9]{13}$` | `{ts}` |
| 短哈希 | `^[0-9a-f]{7,12}$` | `{hash}`（仅在路径中间段） |
| `:id` 风格 | `^:[a-zA-Z_]+$` | `{id}` |
| `{id}` 风格 | 已归一 | 保留 |

口径：**先判断是不是 id 再归一**。`/api/v1` 的 `v1` 是版本，不是 id；`/orders/2024` 可能是年份也可能是
id，遇到歧义保留原样并标 `ambiguous=true`，别硬归一。

### 5.2 角色差集

```bash
sort -u "$OUTDIR/roles/ROLE_A/paths.txt" > /tmp/a.txt
sort -u "$OUTDIR/roles/ROLE_B/paths.txt" > /tmp/b.txt
comm -13 /tmp/a.txt /tmp/b.txt > "$OUTDIR/delta.b_minus_a.txt"
comm -23 /tmp/a.txt /tmp/b.txt > "$OUTDIR/delta.a_minus_b.txt"
wc -l /tmp/a.txt /tmp/b.txt "$OUTDIR"/delta.*.txt
```

两侧差集都要看：`b_minus_a` 是 B 独有（B 权限更大），`a_minus_b` 是 A 独有。
只有一边的差集是**最常见误报源**——另一边的「缺失」可能是采集没走到，不是权限差异。

### 5.3 矩阵 → CSV

```bash
python scripts/build_perm_tree.py \
  --endpoints "$OUTDIR/endpoints.jsonl" \
  --matrix "$OUTDIR/perm_matrix.csv" \
  --roles ROLE_A,ROLE_B \
  --out "$OUTDIR"
head -n 10 "$OUTDIR/perm_matrix.csv"
```

CSV 首行固定 `role,endpoint_id,verdict,why,evidence`。`why` 只在 `untested` 时非空。

### 5.4 树输出口径

```bash
python - <<'PY'
import json, pathlib
tree = json.loads(pathlib.Path("OUTDIR_PLACEHOLDER/perm_tree.json").read_text("utf-8"))
for role, node in tree["roles"].items():
    print(role, "menus", len(node["menus"]), "orphans", len(node["orphans"]))
PY
```

`orphans` 非空不算失败——它就是结论：说明这些菜单背后没有可触发接口（纯展示或已下线）。

## 六、配置模板

`templates/config.template.json` 是完整版，字段与脚本参数一一对应：

```json
{
  "task_id": "TASK_ID",
  "target": "TARGET",
  "base_url": "BASE_URL",
  "outdir": "OUTDIR",
  "cookie": "COOKIE",
  "mode": "both",
  "static": {
    "bundle_dir": "BUNDLE_DIR",
    "max_file_bytes": 5242880,
    "limit_per_file": 400,
    "prefix_allow": ["/api", "/rest", "/bff", "/graphql", "/v1", "/v2"],
    "prefix_deny": ["/static", "/assets", "/img", "/fonts"]
  },
  "runtime": {
    "depth": "L2",
    "coverage": "coverage",
    "max_navs": 20,
    "max_actions": 60,
    "rate_ms": 800,
    "timeout_ms": 15000,
    "interactive": false,
    "blocked_text": ["删除", "提交", "发布", "支付", "注销"],
    "preload": "scripts/preload.js"
  },
  "roles": [
    {"name": "anonymous", "cookie": ""},
    {"name": "ROLE_A", "cookie": "COOKIE_A"},
    {"name": "ROLE_B", "cookie": "COOKIE_B"}
  ],
  "limits": {"max_requests": 1200, "max_seconds": 1800, "max_navs": 20, "max_roles": 3},
  "output": {"index_context_bytes": 20480, "grep_limit": 40, "sample_paths": 5}
}
```

字段口径：

- `mode`：`static` / `runtime` / `both`，与 `SKILL.md` 的模式表一致。
- `limits.max_requests`：整次运行的请求总数上限，脚本内部计数，到 80% 打印警告并减速。
- `output.index_context_bytes`：允许进入上下文的最大片段字节数（默认 20KB），超过就必须落文件。
- `output.grep_limit`：所有 `head` 的默认值，写死 40，改大要在 `notes.md` 说明理由。

## 七、脚本参数速查

### 7.1 harvest_static.py

| 参数 | 默认 | 说明 |
|---|---|---|
| `--input` | 必填 | bundle 目录（递归） |
| `--out` | 必填 | 输出 JSONL |
| `--mode` | `static` | 固定 `static`，保留位 |
| `--max-file-bytes` | `5242880` | 单文件读取上限，超限跳过并记 `skipped` |
| `--limit-per-file` | `400` | 单文件候选上限 |
| `--prefix-allow` | `/api,/rest,/bff,/graphql,/v1,/v2` | 前缀白名单（逗号分隔） |
| `--ext` | `.js,.mjs,.map,.json,.html` | 参与抽取的扩展名 |

### 7.2 extract_route_map.py

| 参数 | 默认 | 说明 |
|---|---|---|
| `--input` | 必填 | bundle 目录 |
| `--out` | 必填 | 输出目录（写 `routes.jsonl`、`chunks.json`） |
| `--framework` | `auto` | `auto/vue/react/next/angular` |
| `--limit` | `400` | 单文件路由上限 |

### 7.3 spider_mpa.py

| 参数 | 默认 | 说明 |
|---|---|---|
| `--base-url` | 必填 | 同源起点 |
| `--outdir` | 必填 | 输出目录 |
| `--depth` | `2` | BFS 深度 |
| `--max-urls` | `200` | 总 URL 上限（硬截断） |
| `--rate-ms` | `500` | 请求间隔 |
| `--same-origin-only` | `true` | 同源约束，不可关闭 |

### 7.4 runtime_harvest.js

| 参数 | 默认 | 说明 |
|---|---|---|
| `--base-url` | 必填 | 起始页 |
| `--outdir` | 必填 | 输出目录 |
| `--depth` | `L1` | `L1/L2/L3` |
| `--coverage` | `depth` | `depth/coverage/both` |
| `--max-navs` | `20` | 导航次数上限 |
| `--max-actions` | `60` | L3 交互上限 |
| `--rate` | `800` | 导航间隔（ms） |
| `--cookie` | `""` | 会话凭据（环境变量优先） |
| `--preload` | `""` | 注入脚本路径 |
| `--interactive` | `false` | L3 显式开关 |

### 7.5 build_perm_tree.py

| 参数 | 默认 | 说明 |
|---|---|---|
| `--endpoints` | 必填 | 端点 JSONL |
| `--matrix` | 必填 | 输出/输入矩阵 CSV |
| `--roles` | 从矩阵推 | 角色清单 |
| `--out` | 必填 | 输出目录 |
| `--max-orphans` | `200` | 孤儿上限，超限截断并记 `truncated` |

## 八、排障

### 8.1 首页拿到了，但 `js.list` 是空的

1. 先看 HTML 是否只是壳：`wc -c "$OUTDIR/index.html"` 小于 2KB 且含 `noscript` → 大概率 SPA。
2. 脚本可能走 `type="module"` 且路径是相对（`./assets/x.js`）：`grep -oE 'src="[^"]*"' | head -n 20` 看完整值。
3. 也可能是 CSP 里 `script-src` 用了 nonce，静态 HTML 与运行时不同 → 直接进运行时 L1。

### 8.2 bundle 下载回来是 403 页面

```bash
head -c 200 "$OUTDIR/bundles/app.8f3a.js"
```

命中 `Access Denied` / `Request blocked` 说明 CDN 按 `Referer` 或 UA 拦。补 `-H 'Referer: BASE_URL/'` 再试。
仍 403 就标 `bundle_blocked=true`，改走运行时（浏览器会自带正确 Referer）。

### 8.3 sourcemap 404

- `sourceMappingURL` 指向绝对 CDN 路径 → 用 `BASE_URL` 拼，别用页面 URL 拼。
- 生产构建常关 map，`sourcesContent` 也可能被删；只拿到 `sources` 列表时，用分片名回推路由（`orders.[hash].js` → `orders`）。
- 拿到 map 但 `sources` 全是 `webpack:///./node_modules/` → 跳过 node_modules，只看 `src/`。

### 8.4 正则一条都抽不到

按顺序排查：

1. 路径可能被拆分拼接：`"/api"+"v1"` → 用更宽的正则 `"/(api|rest)[^"']*"` 先拿到前缀。
2. 路径可能来自常量对象：`{LIST: "/orders/list"}` → `grep -nE '[A-Z_]{3,}\s*:\s*"/'`。
3. 可能被 base64/反混淆：先看是否 `atob(`、`fromCharCode`，命中就记 `obfuscated=true` 并放弃静态层（不是失败，是选择）。
4. 抽取对象选错：业务代码在分片里，不在主 bundle（见 2.6）。

### 8.5 运行时采集全是 `net::ERR_CERT_AUTHORITY_INVALID`

测试域名是自签证书。两个正规做法：

```bash
node scripts/runtime_harvest.js --base-url BASE_URL --outdir "$OUTDIR" --ignore-https-errors
export NODE_EXTRA_CA_CERTS=/path/to/CA_PLACEHOLDER.pem
```

不要关掉全局证书校验（`NODE_TLS_REJECT_UNAUTHORIZED=0`）——它会影响同一进程里的其他请求。

### 8.6 运行时只录到 `document` 请求

- 可能是多标签页（`target=_blank`）：脚本默认只跟当前页，需要 `--follow-popups`。
- 可能是 iframe 内的站：`page.frames()` 要逐个挂监听，`runtime_harvest.js` 已对同源 iframe 生效；
  跨源 iframe 记 `cross_origin_iframe` 不采集（越界）。

### 8.7 采集到一半被 WAF 拦（`403` + 挑战页）

```bash
grep -c 'challenge\|captcha\|Just a moment' "$OUTDIR/har.har"
```

命中就立刻降速：`--rate 3000`，并把 `--max-navs` 减半。若仍被拦，记 `waf_blocked`，
把已采到的部分收尾（不要为了「补齐」而加代理池——出口 IP 漂移会让结论不可归因）。

### 8.8 中文乱码

```bash
python -c "import pathlib;print(pathlib.Path('OUTDIR_PLACEHOLDER/bundles/app.js').read_text('utf-8',errors='replace')[:80])"
```

GBK 站点用 `gb18030` 读。Windows 终端输出乱码不代表文件乱码——先 `read_text` 核对再判。

### 8.9 权限树角色错位

- 现象：`ROLE_A` 的 `allow` 在 `ROLE_B` 里也是 `allow`，但人工看后台明显不同。
- 根因：两个 `COOKIE` 其实是同一账号（复制时串了），或 `COOKIE` 过期被降级成匿名。
- 核对：请求 `/api/v1/users/me`，比对 `userId`；不同 `COOKIE` 拿到同 `userId` 就是串了。

### 8.10 预算吃光但产物少

按「先砍哪一步」排优先级：L3 交互 → 多角色第二遍 → `spider_mpa` 深翻页 → `extract_route_map`。
**不要砍 Phase 2 的三门**：三门是权限树的骨架，砍了后面全白做。

## 九、反模式清单

| 反模式 | 后果 | 正确做法 |
|---|---|---|
| `cat bundle.js` 进上下文 | 预算清零 + 幻觉路径 | `harvest_static.py` / `grep -n \| head` |
| 正则命中即 `confirmed` | 下游全量误报 | 一律 `hint`，运行时复验才升 |
| 只看主 bundle | 漏懒加载接口（`FM-AR3`） | 2.6 抽分片，逐片再抽 |
| GraphQL 按 URL 建表 | 端点表只有 1 行 | 用 `operationName` 做维度 |
| 门 2 用真凭据 | 混淆「未认证」与「无权」 | 门 2 只用假 token |
| 菜单当权限 | 权限树全错（`FM-AR8`） | 每个 `deny` 必须有状态码 |
| HAR 整份贴进报告 | 体积爆炸 + 凭据泄露 | 只贴 `src` 行号 |
| `NODE_TLS_REJECT_UNAUTHORIZED=0` | 影响同进程其他请求 | `--ignore-https-errors` 或 `NODE_EXTRA_CA_CERTS` |
| 为绕 WAF 上代理池 | 结论不可归因 | 降速 + 记 `waf_blocked` |
| 一轮就 `--mode both --depth L3` | 首轮就烧完预算 | 先 `L1` 看产物是否成形 |

## 十、证据与交接格式

### 10.1 端点行（下游直接消费）

```json
{"id":"ep-0001","method":"GET","host":"TARGET",
 "path_template":"/api/v1/orders/{id}","sample_paths":["/api/v1/orders/1001"],
 "status_code":403,"content_type":"application/json","auth_hint":"bearer",
 "confidence":"confirmed","tags":["dynamic"],"src":"endpoints.runtime.jsonl#L12",
 "first_seen_ts":"2026-12-14T09:12:03+08:00","last_seen_ts":"2026-12-14T09:41:55+08:00"}
```

字段固定，禁止口袋字段。`tags` 只允许 `dynamic` / `dormant` / `fragment` / `soft404` / `ambiguous` /
`cross_origin_iframe` / `obfuscated` 七个值。

### 10.2 鉴权门

```json
{"gate":"weak","role":"anonymous","result":"pass",
 "probe":{"method":"GET","path":"/api/v1/users/me","header":"authorization: Bearer INVALID"},
 "status_code":401,"error_code":-1001,"evidence":"gate2.tsv#L1"}
```

### 10.3 权限树

```json
{"roles":{"ROLE_A":{"menus":[{"name":"订单管理","endpoint":"ep-0001","verdict":"allow",
   "evidence":"perm_matrix.csv#L3"}],"orphans":[{"name":"报表","menu_only":true}]}},
 "generated_from":{"endpoints":"endpoints.jsonl","matrix":"perm_matrix.csv"},
 "checksum":"sha256:0000000000000000000000000000000000000000000000000000000000000000"}
```

### 10.4 给下游的三句话

1. `input` 只读 `endpoints.jsonl` 的 `confirmed` 行 + `params`，`hint` 行仅供参考。
2. `verify` 只读 `auth_gates.json` 与 `perm_matrix.csv`，用它们判断「这条主张该不该成立」。
3. 任何人要引用端点，引用 `id` 与 `src` 两件套，不要引用报告里的自然语言句子。

## 十一、常见问答

**Q：`TARGET` 是 IP，没有域名，静态层还有意义吗？**
有。bundle 是按 `Host` 分发的，用 IP + `Host` 头能拿到同一份前端产物；只是归属判定（`recon` 的 R-13）做不了。

**Q：`COOKIE` 过期了怎么办？**
门 3 会退回门 1 的结果，权限树全是 `deny` —— 这是**假结论**。判据：门 3 的 `/users/me` 返回 302 即视为
凭据失效，整轮 Phase 3/4 作废重跑，别在报告里写结论。

**Q：能不能只跑静态就交？**
可以，但报告必须写 `runtime_missing=true` 与「差集未知」，并且端点全部 `hint`。下游会打折使用。

**Q：`limit_per_file=400` 不够用怎么办？**
按前缀分批抽（`--prefix-allow /api` 先跑一遍），或按分片分批跑。**不要**把上限提到 5000——那等于把
噪声问题推给下游。

**Q：为什么脚本不直接判 `confirmed`？**
可达性需要真实请求与会话，属于运行时层的职责。脚本只做确定性抽取，判定权留给判据，这是分层的目的。
