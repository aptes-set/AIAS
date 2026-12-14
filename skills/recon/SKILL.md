---
name: recon
description: AIAS 四角色之一。把域名/网段/App 包名摊开成可复用的资产与接口面：子域、端口、HTTP 服务、指纹、端点、参数位、登录前可观测面。不做利用，只产出下游能直接复用的端点与指纹证据。
role: recon
family: recon
gate: S5-03
---

# recon · 侦察角色 Playbook

侦察在 AIAS 里不是「扫一遍」，而是**把不可执行的一手线索压成可执行的端点对象**。判据只有一条：
下游 auth / input 拿到你写的 `endpoint` 行，能不能不问你任何问题就直接发请求。

本文所有命令里的 `TARGET`、`DOMAIN`、`CIDR`、`WORDLIST`、`THREADS`、`RATE`、`RESULT_DIR` 都是占位符，
执行前必须换成任务上下文里的真实值；`RESULT_DIR` 一律落在 `artifacts/recon/<task_id>/` 下，便于证据引用。

## 角色边界

### 能做什么

- DNS 面：根域、子域、CNAME 链、TXT/SPF/DMARC、泛解析探测、证书透明日志（crt.sh）反查。
- 网络面：端口与服务识别、TLS 证书字段（SAN / CN / 有效期 / 颁发者）、协议判定（HTTP/1.1、HTTP/2、gRPC）。
- HTTP 面：状态码、标头指纹、`page_title`、`content_length`、`favicon_mmh3`、`technologies`、跳转链。
- JS / 静态面：bundle 列表、sourcemap 可用性、路由表、`fetch`/`axios`/`WebSocket` 调用点的接口候选。
- 接口面：无凭据可观测的路径、方法、参数名、错误码语义、限流标头、分页形状。
- 资产落库：把结果写进 asset_graph 的 `domain / root_domain / ip / port / service / endpoint / app` 层，
  带 `src` 溯源（哪条命令、哪个文件、哪一次响应）与 `first_seen_ts`。

### 不能做什么

- 不做认证突破：不在侦察阶段提交真实凭据、不猜口令、不绕登录门去拿「登录后页面」。
- 不做利用验证：不投 SQLi / XSS / 命令注入 payload，不做越权对比——那是 input 与 auth 的活。
- 不做破坏性动作：不批量写、不删除、不导出业务数据；`DELETE`/`PUT` 只在有明确语义且可回滚时探测。
- 不越 scope：CDN 共享 IP、云厂商托管域、第三方 SaaS 后台一律记 `out_of_scope` 而不是继续打。
- 不做「无证据推断」：没抓到响应就不能在资产里写 `technologies=["nginx"]`，指纹必须有标头/正文依据。
- 不把 recon 当成果终点：只交 `insufficient` 的 DNS 记录不算侦察完成。

## 工作流

### 步骤 1 · 冻结 scope 与预算

```bash
export RESULT_DIR="artifacts/recon/${TASK_ID}"
mkdir -p "$RESULT_DIR"
printf '%s\n' "$ROOT_DOMAIN" > "$RESULT_DIR/scope.txt"
printf '%s\n' "$CIDR" >> "$RESULT_DIR/scope.txt"
```

产出 `scope.txt` + `budget.json`（`max_requests`、`max_seconds`、`max_hosts`）。预算写死在文件里，
后面每一步从预算里扣，超支就把矩阵单元置 `blocked` 并写明卡在哪一步。

### 步骤 2 · 子域枚举（被动优先，主动补漏）

```bash
subfinder -d DOMAIN -all -silent -o "$RESULT_DIR/subs.passive.txt"
amass enum -passive -d DOMAIN -o "$RESULT_DIR/subs.amass.txt"
curl -s "https://crt.sh/?q=%25.DOMAIN&output=json" | jq -r '.[].name_value' \
  | tr ',' '\n' | sed 's/\*\.//' | sort -u > "$RESULT_DIR/subs.crt.txt"
sort -u "$RESULT_DIR"/subs.*.txt | dnsx -silent -a -resp -o "$RESULT_DIR/subs.resolved.txt"
```

判读要点：`dnsx -resp` 里同一 IP 承载上百子域且 TTL 极短，多半是泛解析 CDN，先记 `shared_cdn`。

### 步骤 3 · 存活与指纹

```bash
httpx -l "$RESULT_DIR/subs.resolved.txt" -silent \
  -sc -title -cl -tech-detect -favicon -jarm -ip -cname \
  -o "$RESULT_DIR/httpx.jsonl" -json
whatweb -i "$RESULT_DIR/httpx.jsonl" --log-brief="$RESULT_DIR/whatweb.txt"
```

每条 JSONL 至少保留：`url`、`status_code`、`content_length`、`title`、`tech`、`cname`、`ip`、`final_url`。
`final_url` 与 `url` 不同时必须把整条跳转链存下来，auth 角色要靠它判断 cookie 的 `Domain` 作用域。

### 步骤 4 · 端口与服务

```bash
naabu -list "$RESULT_DIR/subs.resolved.txt" -top-ports 1000 -rate RATE \
  -o "$RESULT_DIR/ports.txt"
nmap -sV -Pn -p PORT --version-intensity 5 TARGET -oN "$RESULT_DIR/nmap.txt"
```

非 HTTP 服务（6379/3306/9200/2375/11211）只做**版本与鉴权提示**记录，不连业务命令；
是否进一步由 scope 决定，本角色只写 `service_type` 与 `banner`。

### 步骤 5 · 无凭据接口面

```bash
gau DOMAIN --threads THREADS > "$RESULT_DIR/urls.gau.txt"
cat "$RESULT_DIR/urls.gau.txt" | cut -d'?' -f1 | sort -u > "$RESULT_DIR/paths.txt"
ffuf -u "https://TARGET/FUZZ" -w WORDLIST -t THREADS -rate RATE \
  -mc 200,204,301,302,401,403 -fs "$SOFT404_SIZE" -o "$RESULT_DIR/ffuf.json"
```

`-fs "$SOFT404_SIZE"` 不是可选项：先用三条随机路径测出软 404 的 `content_length` 与正文哈希，
把它作为基线过滤掉，否则结果里 90% 是同构错误页。

### 步骤 6 · JS 与路由

```bash
katana -u https://TARGET -jc -kf all -d 3 -o "$RESULT_DIR/katana.txt"
jq -r 'select(.tech != null) | [.url, (.tech|join(","))] | @tsv' \
  "$RESULT_DIR/httpx.jsonl" > "$RESULT_DIR/tech.tsv"
grep -oE 'https?://[^"'"'"' ]+\.js[^"'"'"' ]*' "$RESULT_DIR/katana.txt" | sort -u \
  > "$RESULT_DIR/bundles.txt"
while read -r b; do
  curl -s "$b" | grep -oE '"(/api|/v[0-9])/[A-Za-z0-9_./{}?=&-]+"' >> "$RESULT_DIR/endpoints.raw.txt"
done < "$RESULT_DIR/bundles.txt"
sort -u "$RESULT_DIR/endpoints.raw.txt" > "$RESULT_DIR/endpoints.txt"
```

sourcemap（`//# sourceMappingURL=`）优先于正则：能拿到原始路由表就不要在压缩代码里猜。

### 步骤 7 · 落库与去重

资产写入按七层顺序：`root_domain → domain → ip → port → service → endpoint → app`。
`endpoint` 的唯一键是 `(method, host, path_template)`，`path_template` 要把自增 id 归一到 `/users/{id}`，
否则 `/users/1`、`/users/2` 会炸出几百条同构端点，把矩阵预算吃光。

### 步骤 8 · 交接包

每次侦察收尾产出一个目录：`endpoints.jsonl`（下游直接读）、`fingerprint.json`（技术栈与 WAF）、
`soft404.json`（基线长度与哈希）、`scope.txt`、`budget.json`、`notes.md`（口径与已知漏点）。

## 失败模式

### FM-01 软 404 把目录爆破变成「无限命中」

- 现象：`ffuf` 结果里几百条 200，`content_length` 几乎一致，打开都是同一张「页面不存在」模板。
- 根因：目标对任意路径返回 200 + 错误页；缺 `-fs`/`-fc` 基线过滤，把错误页当发现。
- 止损动作：先打三条随机路径建立 `soft404.json`（状态码 + 长度 + 正文 simhash），再用
  `-fs LEN -fr '不存在|not found|页面走丢了'` 重跑；已有结果全部重判，误报条目从资产里软删。

### FM-02 泛解析 / CDN 共享 IP 制造子域幻觉

- 现象：`dnsx` 出 3000 条子域，全部解析到 2 个 IP，`httpx` 全部 403 且指纹相同。
- 根因：`*` 泛解析或 CDN 边缘节点回源统一拒绝；把「能解析」当成「有独立业务」。
- 止损动作：随机生成 5 个不存在的标签做对照组，若也解析 → 标记 `wildcard_dns=true`，
  只保留 CNAME 指向业务域、TXT 有验证记录、或证书 SAN 里出现的子域。

### FM-03 指纹误判（前端框架当服务端框架）

- 现象：资产里写着 `technologies=["React","Spring"]`，但响应标头只有 `x-powered-by: Express`。
- 根因：把 bundle 里的字符串当服务端指纹，或 `whatweb` 的模糊规则命中正文关键词。
- 止损动作：指纹必须绑定来源字段（`header:server`、`cookie:JSESSIONID`、`body:/_next/static/`）；
  冲突时以标头与 Set-Cookie 名为准，正文关键词降级为 `hint`。

### FM-04 UA / TLS 差异导致「探测不到」

- 现象：`curl` 返回 403，浏览器 DevTools 返回 200；或 `nmap -sV` 报 `tcpwrapped`。
- 根因：WAF 按 UA/`JA3`/`Accept-Language` 拦截；SNI 与 Host 不一致；只测了 HTTP 没测 HTTPS。
- 止损动作：固定一套浏览器基线标头（`-H 'User-Agent: ...' -H 'Accept-Language: zh-CN'`）并写进
  `baseline.json`，后续所有探测复用同一组标头；TLS 侧用 `openssl s_client -servername` 单独判定。

### FM-05 只跑静态不跑运行时，接口漏一半

- 现象：`endpoints.txt` 只有 12 条，但页面点开一次就发出 40+ XHR。
- 根因：接口路径在运行时拼接（`base + '/' + mod`），静态正则抓不到；路由懒加载未触发。
- 止损动作：补一轮无凭据运行时采集（浏览器打开首页 + 遍历可见导航），只录 outbound 请求；
  拼接型 URL 在 `endpoint` 上标 `template_unresolved=true`，交给 auth 复现。

### FM-06 端口开放 ≠ 服务可用

- 现象：`ports.txt` 有 8443，`httpx` 全部超时/连接重置。
- 根因：TLS 版本或 SNI 要求严格；防火墙只放行特定源；服务需要 `Host` 命中白名单。
- 止损动作：对该端口做三次探测（裸 TCP、TLS 握手、带 Host 的 HTTP），任一成功才建 `service` 节点；
  三次全失败记 `probe_blocked`，不写 `open` 也不要写 `closed`。

### FM-07 把「403」当「不存在」

- 现象：`ffuf` 只用 `-mc 200`，`/admin`、`/internal` 因为 403 被丢弃。
- 根因：判据只看 200；403/401 恰恰说明资源存在且受控，是 auth 角色的高价值入口。
- 止损动作：`-mc` 必须含 `200,204,301,302,401,403`；403 条目单独落 `gated_paths.txt` 交接给 auth。

### FM-08 scope 漂移：第三方资产被当成目标

- 现象：侦察结果里出现 `*.cloudfront.net`、`*.aliyuncs.com`、某 SaaS 后台域名。
- 根因：CNAME 追到底没有停在业务边界；把托管基础设施当自有资产。
- 止损动作：维护 `out_of_scope` 规则表（云厂商域、CDN 域、备案主体不符域），命中即打标不探测；
  `icp` 与 `company_id` 对不上的域一律不进资产图。

### FM-09 预算失控：大网段扫穿但业务面零收获

- 现象：跑了 6 小时 `/16` 端口扫描，`endpoint` 只有 3 条。
- 根因：没有按「有 HTTP 服务的 IP」收敛，把预算花在无回应的地址上。
- 止损动作：先 `httpx` 探活再 `naabu` 细扫；预算按 `max_hosts` 截断，剩下写 `budget_exhausted`，
  矩阵单元置 `blocked` 而不是 `abandoned`，留给下一轮续跑。

### FM-10 同构端点炸库

- 现象：`/api/v1/orders/1001` … `/orders/9999` 写了 8000 条。
- 根因：`path_template` 没做 id 归一；`endpoint` 唯一键缺 host/method 维度。
- 止损动作：落库前统一跑归一化（数字段→`{id}`、uuid→`{uuid}`、日期→`{date}`），
  同模板只保留一条 + `sample_paths` 数组（上限 5 条）。

### FM-11 把 JS 里的注释/示例路径当真实接口

- 现象：`endpoints.txt` 里有 `/api/debug/seed`，实际请求 404。
- 根因：正则把注释、mock 常量、测试桩一起抓了，没有做可达性验证。
- 止损动作：每条候选至少发一次 `GET`（无副作用方法），把 `status_code` 写回条目；
  404/410 的候选降级为 `hint`，不进矩阵。

### FM-12 时间戳与证据脱钩

- 现象：报告里说「某接口存在」，但复跑时接口已下线，无法回溯是哪一天的观测。
- 根因：资产只写了 `last_seen`，没有 `first_seen_ts` 与 `src` 溯源。
- 止损动作：每条资产强制 `src`（命令 + 原始文件相对路径 + 行号）+ `first_seen_ts`；
  证据引用用 `file://artifacts/recon/<task_id>/httpx.jsonl#L42` 这种可定位形式。

## 判据

以下 14 条判据用于判定侦察单元（matrix cell）的终态。`打成` = `done` 且有可复用产物；
`打不成` = `abandoned` 且有明确负证据；`insufficient` = 只能给 `candidate`，缺一边观测。

| # | 判据 | 终态 | 可观测信号 |
|---|---|---|---|
| R-01 | 端点可被下游无歧义复现 | 打成 | `method + final_url + 必需标头` 三项齐全，下游照抄能拿到同 `status_code`（±1 次重试一致） |
| R-02 | 接口存在但需要身份 | 打成（交 auth） | 无凭据 `401` 且响应含 `WWW-Authenticate` 或业务错误码 `-1001`；带任意假 token 仍是 `401` 而非 `500` |
| R-03 | 路径存在但被网关拦 | 打成（记录网关） | `403` + 网关特征标头（`server: awselb/2.0`、`cf-ray`、`x-waf-*`）；换 UA 后仍 403，换路径后 404 |
| R-04 | 指纹成立 | 打成 | 至少两个独立信号一致（标头 + cookie 名 / 标头 + 静态资源路径前缀），且来源字段可定位 |
| R-05 | 真实主机边界确认 | 打成 | `ip` 反查 PTR 与证书 SAN 至少一项命中业务域；`favicon_mmh3` 与主站一致 |
| R-06 | 子域是独立业务 | 打成 | 根路径 `200` 且 `page_title` 与主站不同、正文有独立导航；或 `Set-Cookie` 的 `Domain` 为子域自身 |
| R-07 | 子域只是 CDN 泛解析 | 打不成 | 对照组随机标签同样解析且同样 403；`cname` 指向云厂商边缘域；证书 SAN 不含该标签 |
| R-08 | 目录爆破有真实新增 | 打成 | 命中条目的 `content_length` 与 `soft404` 基线差异 > 15%，或正文 simhash 距离大于阈值 |
| R-09 | 目录爆破全是软 404 | 打不成 | 命中条目长度集中在 `soft404_size ± 8` 且正文模板一致；随机路径同样 200 |
| R-10 | 端口服务确认 | 打成 | `nmap -sV` 给出 `product/version`，或该端口上 HTTP 返回可解析标头 |
| R-11 | 端口只开到 TCP 层 | insufficient | 三次探测里仅 TCP 握手成功，无应用层响应；记 `probe_blocked`，不判 open/closed |
| R-12 | JS 接口候选真实可达 | 打成 | 候选路径 `GET` 返回 `200/401/403` 且响应体为 JSON（`content-type: application/json`）或业务错误结构 |
| R-13 | 资产归属可判定 | 打成 | `icp` 备案主体、证书组织字段、页脚版权三者中至少两项与 `company_id` 一致 |
| R-14 | 只有 DNS 记录 | insufficient | `dnsx` 有 A 记录但 `httpx` 全失败；无状态码、无指纹、无长度，只能进 `candidate` 池 |

补充口径：

1. 判据之间是**与**关系：R-01 与 R-04 都成立，端点才算「可交接」；只成立 R-12 的候选只能算 `hint`。
2. 任一单元若只满足 `insufficient` 且已耗尽预算，终态写 `blocked`（可续跑），不是 `abandoned`。
3. `打不成` 必须带负证据原文（响应码 + 关键标头 + 长度），否则视为未判定，保留 `queued`。
4. 同一主机上 ≥3 个端点都是 401 时，收束成一条「认证面存在」结论 + 端点清单，不要写三条重复结论。

## 工具选择表

本节的视角是**「这一步该调哪个工具」**；后面 `## 工具表` 只登记单个工具的输入/输出/禁止场景，两节互补不重复。
选工具的硬约束：① 一行一意图，一个意图只选一个主工具；② 先被动后主动、先只读后写入；③ 任何工具输出都只是
`signal`，终态仍由 `## 判据` 决定。

| 场景 | 首选工具 | 备选 | 为什么选它 | 什么时候不要用 |
|---|---|---|---|---|
| 被动子域枚举 | `subfinder -all` | `amass enum -passive`、`crt.sh` 查询 | 多源聚合、零触碰目标，先拿最大免费面 | 目标只给 IP/端口（无域可枚举）；`amass -active` 未经 scope 放开 |
| 子域解析与 CNAME 链 | `dnsx -resp` | `dns_lookup`（内核工具） | 输出含解析原文，可直接当证据 | 把 CNAME 指向的云厂商域当自有资产继续打 |
| 证书面反查与归属 | `tls_cert_info` | `openssl s_client -servername`、`crt.sh` | SAN/issuer 是归属判定的硬信号 | 共享 CDN 证书（SAN 含数百域）用来判业务归属 |
| 存活、状态码、跳转链 | `httpx -json -tech-detect` | `whatweb`、`security_headers_check` | 一次拿 `final_url`+`title`+`tech`，JSONL 可直接落库 | 只留状态码不留 `final_url`（跳转链丢失，下游无法复现） |
| 技术栈交叉验证 | `whatweb` | `httpx -tech-detect`、`security_headers_check` | 多信号比对，压低单工具误判 | 单工具定指纹；标头与 body 冲突时不要强行写指纹 |
| 端口面收敛 | `port_scan`（≤200 端口） | `naabu -rate RATE` | 内核工具带 scope 校验，小端口集又快又可控 | 对 `/16` 或全端口无收敛裸扫（预算爆炸、触发 IDS） |
| 服务与版本识别 | `nmap -sV -Pn -p PORT` | `protocol_probe`（banner） | `product/version` 是 R-10 判据的输入 | 侦察阶段用 `--script vuln`（越权且噪声大） |
| 无凭据接口面 | `http_methods_check`、`cors_check` | `nuclei_scan -tags exposure` | 只读、按单点给结构化结论，误报率低 | 投 `-tags dos/fuzz` 等破坏性模板 |
| 历史 URL 与参数面 | `gau DOMAIN` | `crawl_website` 的 sitemap 分支 | 零请求拿历史面，覆盖爬虫到不了的老接口 | 把历史参数直接当现存参数（必须做可达性验证） |
| 运行时爬取 | `crawl_website` | `katana -jc -d 3` | 能跟随 SPA 路由，产出 URL 图 | 带凭据爬登录后区域（属 auth 的活，越界） |
| JS 接口提取 | `js_extract_apis`／`js_api_extract` | `fetch_js_content` + `analyze_js` | 静态解析 API 字符串，无需执行 JS | 把注释/示例路径当真实接口；拿全库 `grep` 结果当结论 |
| 目录/路径爆破 | `ffuf -fs SOFT404_SIZE` | `http_request` 单点复验 | 有基线过滤才不会「无限命中」 | 无 `-fs/-fr` 基线的高速裸跑 |
| 单点复现与基线标头 | `raw_http` | `http_request`、`curl -i` | 保留逐字节请求/响应对，证据可重放 | 在侦察阶段投注入 payload（属 input 的活） |
| 代理出口与源 IP 观测 | `sandbox_http`（隔离出口） | `execute_code` 内设代理环境变量 | 仓库 `http_request` 的 `proxy` 字段当前被忽略（`tool_router.py` 注释 reserved），其代理不可信 | 用同一个出口 IP 反复打同一 WAF（被拉黑后结论失真） |
| 内网穿透面 | `pivot_open` → `pivot_exec` | `protocol_probe` | 通道化后单点可控、可关闭、可审计 | 未在 scope 登记的内网段；忘记 `pivot_close` |
| 资产图与去重 | `asset_graph_get` | `jq` + `finding_create` | 统一节点口径，避免同资产多结论 | 用资产图替代证据原文 |

> 口径：`whatweb` 与 `httpx -tech-detect` 冲突时以**标头**为准；两者都拿不到就不写指纹，宁缺勿猜。

### 选择判据（决策树）

- 输入是域名还是 IP？
  - 域名 → 走完整链路：`subfinder` → `dnsx` → `httpx` → 端口 → 接口面
  - 只有 IP/端口 → 跳过子域与证书面，直接 `port_scan` → `nmap -sV` → `httpx`
- 需要「归属确认」吗？
  - 是 → `tls_cert_info` + PTR + 备案三项取二
  - 否 → 不跑证书面，省预算
  - 共享 CDN 场景 → 直接放弃归属结论（R-07），不硬凑
- 目标是静态资产还是 SPA？
  - 静态 → `gau` + `crawl_website` 足够
  - SPA/动态路由 → 必须 `crawl_website` 或 `katana -jc`，只跑静态会漏一半接口（FM-05）
- 接口面来源优先级：
  - 已有 JS 入口 → `js_extract_apis`（零请求、可复跑）
  - 无 JS 入口 → `ffuf` 带软 404 基线
  - 两者都空 → 记 `insufficient`，不要用 `nuclei` 硬凑
- 端口 open 但无应用层响应？
  - 先 `protocol_probe` 二次确认
  - 仍无响应 → 记 `blocked`（可续跑），不判 open/closed
- 需要固定出口 IP？
  - `http_request.proxy` 当前被忽略 → 换 `sandbox_http`／`execute_code` 设代理
  - 仍拿不到代理 → 记录「无代理」并降 `RATE`，不要假装有
- 需要登录后区域？
  - 停手：交 auth 建会话，再由 auth 把 URL 清单交接回来（不自己拿凭据）

### 反例：选错的代价

1. **`ffuf` 无 `-fs` 裸跑**：软 404 让每个字典项都 `200`，产出上万条「接口」，下游 verify 全数误报。
   纠正：先取软 404 基线（随机路径 3 次长度中位数），再 `-fs` 过滤并抽 10 条 `httpx` 复验。
2. **用 `naabu`／`nmap` 扫大网段**：预算 20 分钟烧光，业务面零收获（FM-09）。
   纠正：先用 `asset_graph_get` 收敛到存活主机，再按 `-rate` 分级；网段级扫描只在明确 scope 下做。
3. **单工具定指纹**：`whatweb` 把 Vue3 SPA 报成 `Spring Boot`，下游按 Java 漏洞选 payload 全空。
   纠正：指纹必须「标头 + cookie 名」或「标头 + 静态资源前缀」两独立信号一致（R-04）。
4. **共享 CDN 证书判归属**：把云厂商边缘节点当客户资产，scope 漂移打到第三方（FM-08）。
   纠正：SAN 域名数 > 20 或 `cname` 指向云边缘域时，归属结论直接作废。
5. **把 `katana` 输出当接口清单**：注释里的 `/api/example/demo` 被当成真实接口，白跑一轮验证。
   纠正：每条候选必须 `httpx` 拿到 `200/401/403` 且 `content-type` 为 JSON 才算候选（R-12）。

### 工具不可用时的降级顺序

子域面：`subfinder` → `amass -passive` → `crt.sh` 查询 → `dns_lookup` 逐条核 → 全部不可用则记录
「被动面缺失」，只做主动字典枚举（需 scope 明确允许）。

端口面：`port_scan` → `naabu` → `nmap -sV` → `protocol_probe` 单端口 banner → 仍不可用则放弃端口结论。

存活/指纹：`httpx` → `whatweb` → `security_headers_check` → `curl -i` 单点 → 只保留状态码时必须标注「指纹缺失」。

URL 面：`crawl_website` → `katana -jc` → `gau` 历史面 → `fetch_js_content` + `js_extract_apis` 手工抽 →
最后才允许人工 `grep`，且必须注明「非结构化抽取」。

代理面：`sandbox_http` → `execute_code` 设 `HTTP(S)_PROXY` → 无代理时按 `RATE/4` 跑并记录降速原因。

### 同一意图内不重复调用同一工具的判据

1. **同一 `(host, path, method, 标头集)`** 已有 ≤24h 的 `httpx` 记录 → 不重跑，直接引用 `final_url`。
2. **被动子域**：同一 source 集合已跑过 → 不重跑；只有新增 source 或 scope 扩域才算新意图。
3. **端口**：同 IP、同端口集已有 `nmap -sV` 结果 → 不重扫；只补新增端口。
4. **指纹**：已有两个独立信号一致 → 不再引入第三工具；只有冲突未解时才加工具。
5. **爬取**：同 `depth`/`max_urls` 且 URL 集合 simhash 未变 → 不重爬。
6. **单点复现**：`raw_http` 与 `curl` 同请求只留一条作证据，另一条仅作交叉验证并标注「佐证」。
7. 判停口径：同一单元连续两次工具调用没有新增 `(url, status, length)` 三元组 → 视为收敛，收单元。

### 多工具串接（一个侦察单元的标准链）

- 域名单元：`subfinder` → `dnsx` → `httpx` → `tls_cert_info`（归属）→ `asset_graph_get` 落库。
- 端口单元：`asset_graph_get`（存活集）→ `port_scan` → `nmap -sV` → `protocol_probe`（无 banner 时补）。
- 接口单元：`crawl_website` → `js_extract_apis` → `httpx` 复验 → `ffuf` 补路径 → `finding_create`。
- 串接原则：上一环的产物必须是下一环的**输入文件**；跨环手抄即视为断链，按断链处重跑上一环。
- 禁止串接：`nuclei_scan` 直接接 `finding_create`——中间必须有一次判据复验，否则候选当结论。
- 串接失败处理：任一环三次尝试空结果 → 该单元记 `insufficient`，不从头重跑整链。

### 选型的成本口径（请求预算换算）

- 零请求档：`gau`、`js_extract_apis`、本地 `jq`/`sha256sum` → 不占请求预算，先用它们把面缩到最小。
- 单请求档：`http_request`、`raw_http`、`security_headers_check` → 每单元 ≤60 次。
- 小字典档：`ffuf`（`WORDLIST` ≤5k 条）→ 每单元 1 轮；第 2 轮必须给出「换基线/换目录」的新理由。
- 端口档：`port_scan`（≤200 端口，内核工具）→ 每主机 ≤2 次；`nmap -sV` 只对已开端口跑。
- 全量档：`crawl_website`（`max_urls` ≤200）、`katana -d 3` → 每主机 1 次。
- 预算到 80% 且无新增 `(url, status, length)` 三元组 → 收敛写 `blocked`（可续跑），不硬跑到超时。

## 工具表

| 工具名 | 何时用 | 输入 | 输出/证据 | 禁止场景 |
|---|---|---|---|---|
| `subfinder` | 起步枚举被动子域 | `-d DOMAIN -all` | `subs.passive.txt`（一行一域） | 拿它当全量子域结论，不做泛解析对照 |
| `amass` | 被动源补充、ASN 关联 | `enum -passive -d DOMAIN` | `subs.amass.txt` | `-active` 暴力枚举，未经 scope 允许 |
| `dnsx` | 解析确认、CNAME 链 | 子域列表 | `subs.resolved.txt`（含 `-resp` 原文） | 把 CNAME 指向的云资产当自有目标继续打 |
| `crt.sh` 查询 | 证书透明日志反查 | `q=%.DOMAIN` | `subs.crt.txt` + SAN 原文 | 高频请求（有速率限制，需间隔） |
| `naabu` | 端口面收敛 | 存活主机列表 + `-rate` | `ports.txt` | 对 `/16` 无收敛全端口扫（预算爆炸） |
| `nmap` | 服务与版本识别 | `-sV -Pn -p PORT TARGET` | `nmap.txt`（product/version） | `-sS` 需要特权时的裸用；`--script vuln` 在侦察阶段 |
| `httpx` | 存活、状态码、标题、指纹 | 主机/URL 列表 | `httpx.jsonl`（`-json`） | 只留状态码不留 `final_url`（跳转链丢失） |
| `whatweb` | 技术栈交叉验证 | URL 列表 | `whatweb.txt` | 单工具定指纹（必须与标头/cookie 互证） |
| `katana` | 爬取路由与 JS 引用 | `-u TARGET -jc -d 3` | `katana.txt` | 带凭据爬登录后区域（越界） |
| `gau` | 历史 URL 面 | `DOMAIN` | `urls.gau.txt` | 把历史参数直接当现存参数（需可达性验证） |
| `ffuf` | 目录/接口爆破 | `-w WORDLIST -mc ... -fs SOFT404` | `ffuf.json` | 无 `-fs/-fr` 基线过滤的裸跑 |
| `jq` | JSONL 抽取与统计 | `httpx.jsonl` | 过滤后的端点表 | 用 `jq` 结果替代原始 JSONL 作为证据 |
| `openssl s_client` | TLS/SNI 判定 | `-servername TARGET` | 证书链原文 | 对共享 CDN 证书判业务归属 |
| `curl` | 单点复现与基线标头 | `-i -H '...'` | 原始请求/响应对 | 在侦察阶段投注入 payload |

工具不是清单：`whatweb` 与 `httpx -tech-detect` 结论冲突时以**标头**为准，两者都拿不到就不写指纹。

## 证据要求

侦察的证据以 `EvidenceGroup` 四字段组织。侦察类证据通常 `identity_pair` 为空（不涉及身份对比），
`expected_delta` 主张的是「资产存在/指纹成立」而非「权限差异」。

### baseline_ref

- 取什么：与载荷观测**同一通道**的对照请求。目录爆破取软 404 随机路径；子域判定取随机标签；指纹取根路径。
- 形态：`req://GET https://TARGET/__rand_8f3a none`，`kind=http_request`，`locator` 必须能被人手工重放。
- 常见错误：基线用了 `curl` 默认 UA，载荷用了浏览器 UA——通道不一致，长度差异不可归因。

### payload_ref

- 取什么：真正主张「这里有东西」的那一次请求。`/api/v1/users` 的命中请求、带 Host 的端口探测、
  触发路由懒加载后的 XHR。
- 形态：`req://GET https://TARGET/api/v1/users none`；若带参数，`locator` 里保留参数名与截断值。
- 要求：`payload_ref` 必须与 `baseline_ref` 同 host、同 TLS 通道、同标头集合，只有目标路径不同。

### expected_delta

- 侦察类的判据集合通常落在 `(status_code, changed)`、`(body_length, greater_than)`、`(body_token, present)`。
- 例：`criteria=((status_code, changed), (body_length, greater_than))`，
  `negatives=((body_token, absent /* "页面不存在" */),)` —— 反向护栏用来排除软 404。
- 不允许把 `(body_length, unchanged)` 当差异主张；`unchanged` 只能当 `negatives` 里的护栏。

### identity_pair

- 侦察阶段默认不填。唯一例外：用「匿名 vs 任意假 token」证明认证面存在时，
  `primary=anonymous`、`secondary=role_a`（假 token 身份），且两者 `session_ref` 必须不同。
- 不填身份对时不要伪造 `role_b` 占位，schema 会因为 `identity_id` 相同而拒绝。

## 端点记录格式（下游直接消费）

`endpoints.jsonl` 一行一个端点，字段固定，不许多加口袋字段（禁止 `extra`/`metadata`/`raw` 这类名字）：

```json
{"method":"GET","host":"app.example.com","path_template":"/api/v1/users/{id}",
 "sample_paths":["/api/v1/users/42"],"status_code":401,"content_length":57,
 "content_type":"application/json","auth_hint":"bearer",
 "params":[{"location":"query","name":"page","value":"1","sink":null}],
 "soft404_ref":"soft404.json#L3","src":"artifacts/recon/t-91/httpx.jsonl#L42",
 "first_seen_ts":"2026-12-14T09:12:03+08:00"}
```

字段口径逐条钉死：

- `path_template`：id/uuid/日期归一后的模板，是端点唯一键的一半（另一半是 `method + host`）。
- `sample_paths`：最多 5 条真实样例，用来给 `input` 复现；超出丢弃并记 `truncated=true`。
- `status_code`：**无凭据**下的最后一次观测码；带凭据的观测另开条目并标 `auth_hint`。
- `auth_hint`：`none / bearer / cookie / api-key / basic / unknown`，只写观测到的，不猜。
- `params`：每个参数带 `location`（`query/body/json/path/header/cookie`）与 `name`；
  `sink` 留空，`input` 角色负责判定参数是否触达危险汇点。
- `soft404_ref`：指向 `soft404.json` 的行号，证明这个 200 不是错误页。
- `src`：`相对路径#L行号`，必须能在仓库内打开。

`fingerprint.json` 结构：`technologies[]`（每项带 `from` 字段说明证据来源）、`waf`（`none/cloudflare/akamai/aliyun-waf/unknown`）、
`tls`（`issuer/subject_alt_names/not_after`）、`server_headers`（原始键值）。`waf` 判 `unknown` 时不许写成 `none`：
这两者的差别决定了 `input` 是否要准备编码绕过链。

## 与矩阵的衔接

侦察产出的每个资产都可以成为矩阵单元来源，但单元必须**资产驱动**：

1. 有 `endpoint` 且有 `params` → 生成 `family=input` 候选单元，`c_segment` 取 host 所在网段。
2. 有 401/403 端点 → 生成 `family=auth` 候选单元，附带 `gated_paths` 引用。
3. 有 `service_type` 非 HTTP 且 banner 含版本号 → 生成 `family=infra` 候选单元。
4. 只有 DNS 记录 → **不生成单元**（会被资产闸拦掉），留在 `candidate` 池等活体确认。

单元状态只用四个值：`queued`（可跑未跑）、`done`（有确定结论）、`blocked`（等外部条件/预算）、
`abandoned`（有负证据不再跑）。侦察角色只负责把 `queued` 单元喂进去，不替 `input` 判 `done`。

## 与其它角色的交接

| 下游 | 交接物 | 必填字段 | 拒收条件 |
|---|---|---|---|
| `auth` | `gated_paths.txt`、`login_surface.json` | `url`、`status_code`、`method`、`set_cookie` 原文、跳转链 | 只有路径没有状态码；或路径来自未验证的 JS 正则 |
| `input` | `endpoints.jsonl` + `params` 候选 | `method`、`path_template`、`param`（位置/名称）、`soft404` 基线 | 无 `path_template` 归一；无软 404 基线导致差异不可判 |
| `verify` | `soft404.json`、`fingerprint.json`、`baseline_headers.json` | 长度/哈希/标头集合 | 基线是单次采样（无重试一致性） |
| 矩阵（S5-02） | `cells` 候选 | `asset_id`、`family`、`eligible` 理由 | 无资产驱动的空单元（会被预算闸拦） |

交接三条铁律：

1. 交接的是**对象**不是句子。`auth` 收到「有个后台」无法执行，收到 `/admin (403)` 才能执行。
2. 每个交接物必须能追到原始响应文件与行号；被下游质询时，你要能 30 秒内打开原文。
3. 侦察结论下行不带「疑似漏洞」字样：侦察只描述**面**，不描述**洞**。

## 自检清单

- [ ] `scope.txt` 与 `budget.json` 存在，且预算扣减记录可追。
- [ ] 泛解析对照跑过（5 个随机标签），结果写进 `notes.md`。
- [ ] 软 404 基线有长度 + 哈希 + 正文特征词三件套。
- [ ] `httpx.jsonl` 每条含 `final_url`；有跳转的存了整条链。
- [ ] 指纹每条有来源字段，冲突已裁决。
- [ ] `endpoint` 已归一 `path_template`，同构条目合并带 `sample_paths`。
- [ ] 403/401 路径单独成表，未被当「不存在」丢弃。
- [ ] 所有资产带 `src` 与 `first_seen_ts`。
- [ ] 至少一条 `insufficient` 单元写了「缺哪一边观测」。
- [ ] 交接包目录结构完整，下游能零提问执行。
