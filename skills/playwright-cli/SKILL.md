---
name: playwright-cli
version: 1.0.0
entry: SKILL.md
permissions: [exec, fs:read, fs:write, net:http]
description: 用命令行驱动 Playwright 完成浏览器侧任务：开页面、快照、按引用点元素、抓控制台与网络、导状态与录像，输出结构化结果供下游判读。
license: Apache-2.0
---

# playwright-cli · 浏览器命令行工作法

浏览器自动化最容易失败的地方不是「不会写脚本」，而是**在错误的抽象层上写脚本**：
用 CSS 选择器去点一个会重渲染的列表项、用固定 `sleep` 等一个可以监听的网络事件、
在无头环境里截图却不看控制台错误。本 skill 把这些抽象层讲清楚，并给出一套命令级的操作口径。

核心心智模型：**快照（snapshot）是唯一的选址真源**。页面每次变化，引用（ref）就重排一次，
所以「先快照、再按引用操作、操作完重新快照」是唯一稳定的循环。CSS 选择器只用于快照里
根本没有的节点（`canvas`、隐藏输入框）以及跨页面复用。

本文所有命令里的 `BASE_URL`、`TARGET`、`OUTDIR`、`SESSION`、`REF`、`SCREENSHOT_PATH`、
`VIDEO_DIR`、`STATE_PATH` 都是占位符，执行前换成任务上下文里的真实值。

## Quick start

```bash
# 1. 起一个命名会话（后续命令都带 --session）
playwright-cli session open --name SESSION --viewport 1440x900

# 2. 打开页面并等网络收敛
playwright-cli goto BASE_URL --session SESSION --wait-for networkidle --timeout 15000

# 3. 拿快照（带 ref 的可访问性树）
playwright-cli snapshot --session SESSION > "$OUTDIR/snap-01.txt"

# 4. 按 ref 操作，操作完重新快照
playwright-cli click REF --session SESSION
playwright-cli snapshot --session SESSION > "$OUTDIR/snap-02.txt"
```

四步走完就能回答「这个页面上有什么、我能不能点、点了之后变了什么」。任何一步跳过，
后面都会用「猜选择器 + 猜等待时间」的方式补偿，那是失败的主要来源。

### 最短可用链

| 目标 | 最小命令集 |
|---|---|
| 页面是否可达 | `goto` + `snapshot` |
| 表单能不能填 | `goto` + `fill REF VALUE` + `snapshot` |
| 点击后跳哪 | `goto` + `click REF` + `network --since 5s` |
| 页面报错了吗 | `goto` + `console --level error` |
| 要一份可视化证据 | `screenshot --full-page` |
| 要能复跑的会话 | `storage-state export` + 下次 `--storage-state STATE_PATH` |

## Commands

命令分六组。所有命令默认输出**人读格式**，加 `--json` 输出结构化结果（下游脚本只读 `--json`）。

### 会话

| 命令 | 作用 | 关键参数 |
|---|---|---|
| `session open` | 新建浏览器上下文 | `--name`、`--viewport`、`--storage-state`、`--headful` |
| `session list` | 列出现有会话 | `--json` |
| `session close` | 关闭会话并落盘产物 | `--name`、`--keep-video` |
| `session reuse` | 复用已有 context（保留 cookie） | `--name` |

### 导航

| 命令 | 作用 | 关键参数 |
|---|---|---|
| `goto URL` | 打开地址 | `--wait-for load\|domcontentloaded\|networkidle`、`--timeout` |
| `back` / `forward` | 历史前进后退 | `--wait-for` |
| `reload` | 重载 | `--hard`（绕过缓存） |
| `frame` | 切进 iframe | `--name`、`--url-pattern` |

### 观测

| 命令 | 作用 | 关键参数 |
|---|---|---|
| `snapshot` | 可访问性树 + ref | `--depth`、`--interactive-only`、`--json` |
| `screenshot` | 截图 | `--full-page`、`--path`、`--clip` |
| `console` | 控制台消息 | `--level`、`--since`、`--json` |
| `network` | 网络请求清单 | `--since`、`--filter`、`--failed-only`、`--json` |
| `html` | 取 DOM 片段 | `--selector`、`--limit` |
| `text` | 取可见文本 | `--selector`、`--limit` |

### 交互

| 命令 | 作用 | 关键参数 |
|---|---|---|
| `click REF` | 点击 | `--button`、`--force`、`--timeout` |
| `fill REF VALUE` | 清空后输入 | `--submit` |
| `type REF TEXT` | 逐字符输入（触发键盘事件） | `--delay` |
| `press REF KEY` | 按键 | `--modifiers` |
| `select REF VALUE` | 下拉选择 | `--label`、`--index` |
| `check` / `uncheck` | 勾选 | `--force` |
| `hover REF` | 悬停（展开菜单） | `--timeout` |
| `scroll` | 滚动 | `--to`、`--by`、`--into-view REF` |
| `upload REF FILE` | 文件上传 | `--path` |
| `wait-for` | 等待条件 | `--selector`、`--text`、`--response`、`--timeout` |

### 执行

| 命令 | 作用 | 关键参数 |
|---|---|---|
| `eval SCRIPT` | 在页面里跑一段 JS，返回 JSON | `--arg`、`--timeout` |
| `eval-file PATH` | 跑文件里的 JS | 同上 |
| `route` | 拦截/改响应 | `--pattern`、`--mock-file`、`--abort` |
| `pdf` | 打印 PDF | `--path`、`--format` |

### 产物

| 命令 | 作用 | 关键参数 |
|---|---|---|
| `storage-state export` | 导出 cookie + localStorage | `--path STATE_PATH` |
| `storage-state import` | 导入状态 | `--path STATE_PATH` |
| `tracing start` / `stop` | 轨迹录制 | `--path`、`--screenshots` |
| `video start` / `stop` | 视频录制 | `--dir VIDEO_DIR`、`--size` |

## Raw output

`--json` 的返回是一层薄信封，字段固定，便于 `jq` 直接消费：

```json
{
  "ok": true,
  "session": "SESSION",
  "command": "snapshot",
  "started_at": "2026-12-14T09:12:03.412+08:00",
  "duration_ms": 214,
  "url": "BASE_URL/orders",
  "data": { "nodes": [] },
  "warnings": []
}
```

口径三条：

1. **`ok` 只表示命令本身跑完**，不代表业务成功。`click` 返回 `ok=true` 而页面弹了「操作失败」提示，
   是完全正常的情况——业务结果要从 `snapshot` / `network` 里读。
2. **`warnings` 必看**：`strict mode violation`（选择器命中多个）、`element is not visible`、
   `intercepted by another element` 都在这里，不会让 `ok` 变 `false`。
3. **失败也用 JSON**：`ok=false` 时 `data.error` 带 `name`（如 `TimeoutError`）与 `message`，
   退出码 1；解析错误不要靠 stderr 文本匹配。

```bash
playwright-cli goto BASE_URL --session SESSION --json \
  | jq -r '.ok, .data.title, (.warnings | length)'
```

## Open parameters

`goto` 与 `session open` 的参数决定了「页面处于什么状态」，选错会让后续所有观测失真。

| 参数 | 取值 | 影响 | 建议 |
|---|---|---|---|
| `--wait-for` | `load` | 等 `load` 事件，不含异步请求 | 只用于纯静态页 |
| | `domcontentloaded` | DOM 就绪即返回 | 需要立刻拿初始快照时用 |
| | `networkidle` | 500ms 内无网络活动 | **默认**，SPA 首屏必须 |
| `--timeout` | 毫秒 | 超时后返回 `TimeoutError` | 15000 起步；目标慢就加到 30000，别用 `sleep` 补 |
| `--viewport` | `1440x900` 等 | 影响响应式布局与元素可见性 | 与目标用户主流分辨率一致，跨轮次固定 |
| `--device` | `iPhone 15` 等 | 一次性设置 viewport/UA/DPR | 只在验证移动端形态时用 |
| `--user-agent` | 字符串 | 覆盖 UA | 固定一个基线 UA，写进 `notes.md` |
| `--locale` | `zh-CN` | 影响日期格式与文案 | 与目标站点语言一致 |
| `--timezone` | `Asia/Shanghai` | 影响 `new Date()` | 跨时区任务必设，否则报表日期错一天 |
| `--headers` | `k: v` 可重复 | 附加请求头 | 只加必要的（`Authorization` 之类走 `--storage-state`） |
| `--storage-state` | 文件路径 | 预置 cookie / localStorage | 认证态一律用它，不要用 `--headers` 塞 cookie |
| `--ignore-https-errors` | 开关 | 放行自签证书 | 测试环境用；生产环境开了会让结论不可信 |
| `--headful` | 开关 | 显示浏览器窗口 | 排查「无头下不渲染」时用 |

参数冲突的裁决顺序：`--device` < `--viewport` < 页面内 `window.resizeTo`。
两个都设时以最后生效的那次观测为准，`warnings` 里会记一条 `device_overridden`。

### 等待的正确用法

```bash
# 对：等具体条件
playwright-cli wait-for --session SESSION --response '/api/v1/orders' --timeout 10000
playwright-cli wait-for --session SESSION --selector '[data-loaded="true"]' --timeout 8000

# 错：固定睡眠（慢一倍，且不稳定）
sleep 3 && playwright-cli snapshot --session SESSION
```

三个可等待的「确定性锚点」，按优先级：

1. **响应锚点**：`--response '<url 片段>'` —— 等某个接口返回，最贴近业务完成。
2. **状态锚点**：`--selector '[data-loaded="true"]'` / `--text '加载完成'` —— 等渲染标志位。
3. **网络锚点**：`--wait-for networkidle` —— 兜底，对轮询型页面会一直不 idle，需要配 `--timeout`。

## Snapshots

快照是「可访问性树 + 引用」的文本投影，是选址的唯一真源。

```text
- main
  - heading "订单列表" [level=1]
  - textbox "搜索订单" [ref=e12]
  - button "查询" [ref=e13]
  - table
    - row
      - cell "1001"
      - cell "待发货" [ref=e21]
      - link "详情" [ref=e22]
```

### 读快照的四条口径

1. **`ref` 只在当前快照内有效**。页面一变（含异步渲染、列表刷新），`e21` 可能指向别的行。
   所以每次交互后必须重新 `snapshot`，禁止跨快照复用 ref。
2. **角色名是语义**：`textbox` / `button` / `link` / `cell` 来自可访问性树，不是 HTML 标签。
   一个 `<div role="button">` 在快照里是 `button`，用 `div.btn` 去点是脆的，用 ref 才是稳的。
3. **`--interactive-only` 用于缩小面**：几百行表格全量快照会把上下文吃光，交互前用这个开关，
   交互后再全量快照做验证。
4. **同名节点要看层级**：两行都有「详情」链接时，`ref` 不同但名称相同，选哪个取决于所在 `row`，
   所以快照一定要保留缩进（`--depth` 默认为全深度，裁剪时**不要**裁掉父层）。

### 快照的体积控制

```bash
# 只取可交互节点，限制深度
playwright-cli snapshot --session SESSION --interactive-only --depth 4 --json \
  | jq -r '.data.nodes[] | [.role, .name, .ref] | @tsv' | head -n 40
```

判据：**进上下文的快照行数 ≤120 行**。超过就先用 `jq` 抽成 `role/name/ref` 三列，
或按 `--depth` 分层取——这和 api-recon 的「grep 必带 head」是同一条预算纪律。

## Targeting elements

四层选址，稳定性从高到低：

| 层 | 形式 | 稳定性 | 何时用 |
|---|---|---|---|
| 1 | `ref`（快照引用） | 最高（当次快照内） | 默认，一切交互 |
| 2 | 角色 + 名称 | 高（跨渲染） | 快照重排后想复用同一语义目标 |
| 3 | `data-testid` / `data-*` | 高（开发者约定） | 页面有测试属性时优先于 CSS |
| 4 | CSS / XPath | 低（随样式漂移） | 前三种都拿不到（`canvas`、隐藏 `input`） |

```bash
# 层 1
playwright-cli click e22 --session SESSION
# 层 2
playwright-cli click 'role=button[name="查询"]' --session SESSION
# 层 3
playwright-cli click '[data-testid="row-1001-detail"]' --session SESSION
# 层 4（最后手段）
playwright-cli click 'css=table > tbody > tr:nth-child(1) > td:nth-child(4) > a' --session SESSION
```

### 定位失败的三种形态与处置

| 现象 | 含义 | 处置 |
|---|---|---|
| `strict mode violation` | 选择器命中多个 | 收窄到 `role=...[name=...]`，或按父节点限定；禁止加 `--force` 掩盖 |
| `element is not visible` | 存在但不可见（`display:none` / 被折叠） | 先 `expand` 父节点或 `scroll --into-view`，再点 |
| `intercepted by another element` | 有遮罩（loading / 弹窗 / cookie 横幅） | 先关遮罩（`click` 关闭按钮），或 `wait-for` 遮罩消失 |

`--force` 只在这两种情况下允许：目标被**永不消失**的装饰层覆盖，且已知它是纯视觉层。
用 `--force` 点一个可能被遮罩挡住的业务按钮，等于制造假阳性。

## Browser Sessions

会话 = 一个 browser context。它决定 cookie、localStorage、缓存、权限是否共享。

### 会话粒度

| 场景 | 做法 | 理由 |
|---|---|---|
| 单角色探索 | 一个 `SESSION` 跑到底 | 保留登录态，减少重复登录 |
| 多角色对比 | **每角色一个 `SESSION`** | 同一 context 里切身份会串 cookie（见 FM-PW3） |
| 需要重放 | `storage-state export` → 新会话 `--storage-state` | 可复跑，不依赖登录流程 |
| 并发采集 | 会话名带后缀（`SESSION-a`/`-b`），彼此独立 | 单 context 并发会让 `page` 焦点漂移 |

```bash
playwright-cli session open --name SESSION-role-a --storage-state STATE_PATH
playwright-cli session open --name SESSION-role-b --storage-state STATE_PATH_B
playwright-cli session list --json | jq -r '.[] | [.name, .pages, .created_at] | @tsv'
```

### 生命周期

1. `session open` 后立刻 `goto` 一次并把 `--viewport`、`--locale`、`--timezone` 写进 `notes.md`。
   这三项不同，同一页面可能给出不同的可见元素集合。
2. 长会话要主动 `reload` 一次：有些 SPA 的内存态会让「第二次点击」行为不同，重载能暴露这个问题。
3. 收尾必须 `session close`，否则进程残留会拖住端口与视频文件（`--keep-video` 时才保留录像）。
4. 会话名不许含路径分隔符或空格；用 `[a-z0-9-]`，长度 ≤32。

### 页面与弹窗

```bash
playwright-cli goto BASE_URL --session SESSION
playwright-cli click e13 --session SESSION        # 可能开新标签页
playwright-cli pages --session SESSION --json     # 列出所有 page 及其 url
playwright-cli use-page 1 --session SESSION       # 切到第 2 个 page 继续操作
```

`target=_blank` 的链接不切 page 就会「点了没反应」——这是最高频的误判之一。

## Installation

### 依赖

| 组件 | 要求 | 检查命令 |
|---|---|---|
| Node | ≥18（推荐 20 LTS） | `node -v` |
| playwright | 与浏览器版本匹配 | `npx playwright --version` |
| 浏览器 | chromium（默认）/ firefox / webkit | `npx playwright install chromium` |
| 系统库（Linux） | `npx playwright install-deps chromium` | 缺库时报 `libnss3` 之类 |

### 安装

```bash
npm i -D playwright
npx playwright install chromium
# CI/容器里再补系统依赖
npx playwright install-deps chromium
```

### 环境变量（可选但常用）

| 变量 | 作用 | 备注 |
|---|---|---|
| `PLAYWRIGHT_BROWSERS_PATH` | 浏览器二进制位置 | 离线环境指向预置目录 |
| `PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD` | 跳过下载 | 配合预置二进制用 |
| `DEBUG=pw:api` | 打印 API 级日志 | 排查「命令成功但没效果」时开 |
| `HTTPS_PROXY` / `NO_PROXY` | 代理 | 与 `--ignore-https-errors` 分开配 |

### 自检五步

```bash
node -e "require('playwright'); console.log('module ok')"
npx playwright install --dry-run chromium | head -n 5
playwright-cli session open --name SELFCHECK --viewport 1280x720
playwright-cli goto "data:text/html,<h1>ok</h1>" --session SELFCHECK
playwright-cli snapshot --session SELFCHECK
```

五步全过才说明「浏览器能跑」。只过第一步（模块存在）最常见——二进制没装、系统库缺失都在第 4 步暴露。

## Examples

### 例 1 · 登录后抓一页接口（单角色）

```bash
export OUTDIR="artifacts/playwright-cli/TASK_ID"
mkdir -p "$OUTDIR"
playwright-cli session open --name SESSION --viewport 1440x900 --timezone Asia/Shanghai
playwright-cli goto BASE_URL/login --session SESSION --wait-for networkidle
playwright-cli snapshot --session SESSION --interactive-only > "$OUTDIR/login.snap.txt"
# 从快照里读到用户名/密码框的 ref，再填
playwright-cli fill e3 'USER_PLACEHOLDER' --session SESSION
playwright-cli fill e5 'PASS_PLACEHOLDER' --session SESSION --submit
playwright-cli wait-for --session SESSION --response '/api/login' --timeout 15000
playwright-cli storage-state export --session SESSION --path "$OUTDIR/state.json"
playwright-cli network --session SESSION --since 60s --json > "$OUTDIR/net.json"
playwright-cli session close --session SESSION
```

### 例 2 · 表单校验的可视证据

```bash
playwright-cli goto BASE_URL/signup --session SESSION --wait-for networkidle
playwright-cli fill e7 'not-an-email' --session SESSION
playwright-cli click e9 --session SESSION            # 提交
playwright-cli snapshot --session SESSION --interactive-only > "$OUTDIR/after.snap.txt"
playwright-cli screenshot --session SESSION --path "$OUTDIR/after.png"
playwright-cli console --session SESSION --level error --json > "$OUTDIR/console.json"
```

判读：提交后若 `network` 里**没有** `/api/signup` 请求，而页面出现了「邮箱格式不正确」，
说明校验在前端完成——这类结论只能从「快照 + 网络」两份证据同时读出来。

### 例 3 · 多角色可见性对比

```bash
for role in role-a role-b; do
  playwright-cli session open --name "SESSION-$role" --storage-state "$OUTDIR/state-$role.json"
  playwright-cli goto BASE_URL/ --session "SESSION-$role" --wait-for networkidle
  playwright-cli snapshot --session "SESSION-$role" --interactive-only \
    > "$OUTDIR/nav-$role.snap.txt"
  playwright-cli session close --session "SESSION-$role"
done
diff "$OUTDIR/nav-role-a.snap.txt" "$OUTDIR/nav-role-b.snap.txt" | head -n 40
```

`diff` 出来的是**菜单差异**，不是权限差异。要判权限，必须再去打接口（见 `api-recon` 的 FM-AR8）。

### 例 4 · 模拟慢网与失败重试

```bash
playwright-cli route --session SESSION --pattern '**/api/v1/orders' --mock-file "$OUTDIR/orders.json"
playwright-cli route --session SESSION --pattern '**/api/v1/reports' --abort
playwright-cli goto BASE_URL/orders --session SESSION --wait-for domcontentloaded
playwright-cli snapshot --session SESSION --interactive-only > "$OUTDIR/degraded.snap.txt"
```

用途：验证「接口挂了页面还在不在」。这是 `verify` 角色判断「降级逻辑是否正确」的常用手法。

### 例 5 · 导出可交接的轨迹

```bash
playwright-cli tracing start --session SESSION --path "$OUTDIR/trace.zip" --screenshots
# ... 一串操作 ...
playwright-cli tracing stop --session SESSION
playwright-cli session close --session SESSION
# 打开查看器（本地）
npx playwright show-trace "$OUTDIR/trace.zip"
```

轨迹的价值：它能证明「我确实点了那一下、页面确实那样响应」。报告里引用轨迹时给路径 + 时间偏移。

## 失败模式

### FM-PW1 · 跨快照复用 ref

- 现象：`click e22` 报「element not found」，但快照里明明有 `e22`。
- 根因：上一次操作触发了渲染，ref 表重排；`e22` 现在是另一个节点或已不存在。
- 止损：把「操作 → 快照」写成固定循环；交互后先 `snapshot` 再取新 ref，禁止缓存 ref。

### FM-PW2 · 用固定 sleep 等异步

- 现象：`sleep 3` 后快照是空白；改 `sleep 8` 就好了——于是脚本里出现 12 个 `sleep`。
- 根因：等待对象选错（等时间而不是等条件），机器慢一点就崩。
- 止损：改成 `wait-for --response '<接口片段>'` 或 `--selector '[data-loaded="true"]'`；
  确实要等时间的场景（动画）用 `--timeout` 并写进 `notes.md` 说明为什么。

### FM-PW3 · 同一 context 里切角色

- 现象：角色 B 的快照里出现了角色 A 的菜单，报告结论「两个角色权限相同」。
- 根因：同一 context 共享 cookie，`storage-state import` 覆盖不彻底（localStorage 残留）。
- 止损：每角色独立 `session open` + 独立 `--storage-state`；切换前 `goto /` 并核对
  `console` 里的当前用户标识（`userId` / 用户名）。

### FM-PW4 · 点击「成功」但业务没发生

- 现象：`click` 返回 `ok=true`，页面无变化，报告写「按钮可用」。
- 根因：`ok` 只代表命令跑完；按钮可能被遮罩挡住（`warnings` 里有 `intercepted`）、
  可能是 `disabled`（Playwright 会等到超时才报，若配了 `--force` 就直接过）。
- 止损：点击后必须有一次「状态断言」——`wait-for` 目标响应、或快照里出现预期文本；
  读 `warnings` 并把它写进证据。

### FM-PW5 · 无头模式下渲染差异

- 现象：无头截图是全白，`--headful` 就正常；或字体缺失导致布局错位。
- 根因：WebGL/字体/`prefers-reduced-motion` 在无头环境的默认值不同；容器缺字体包。
- 止损：先 `--headful` 复现一次确认差异来源；容器里补字体（`fonts-noto-cjk`），
  需要 WebGL 的场景加 `--enable-webgl` 并接受「结论只在该配置下成立」。

### FM-PW6 · 快照把上下文吃光

- 现象：一次 `snapshot` 输出 1800 行，之后所有推理都在猜「刚才那行是什么」。
- 根因：全量快照 + 无裁剪就贴进上下文。
- 止损：`--interactive-only --depth 4` 先缩面，再用 `jq -r '.data.nodes[] | [.role,.name,.ref] | @tsv'`
  抽三列，单次 ≤120 行；需要完整结构时落文件并只引行号。

### FM-PW7 · 会话泄漏

- 现象：跑第二轮时端口占用 / 视频文件被锁 / `session list` 里一堆僵尸会话。
- 根因：异常路径没有 `session close`。
- 止损：外层用 `trap 'playwright-cli session close --name SESSION' EXIT`；
  收尾统一 `session list --json` 核对，残留一律 `session close --force`。

## 判据与停止条件

### 判据

| # | 判据 | 终态 | 可观测信号 |
|---|---|---|---|
| PW-01 | 页面加载完成 | 成立 | `goto` 的 `ok=true` 且快照非空（≥3 个节点） |
| PW-02 | 元素可交互 | 成立 | 快照里该节点有 `ref` 且 `enabled` 不为 false |
| PW-03 | 操作产生了预期状态变化 | 成立 | 操作后快照出现预期文本，或 `wait-for` 命中目标响应 |
| PW-04 | 操作无副作用外溢 | 成立 | `network` 里除预期请求外无 `POST/PUT/DELETE` |
| PW-05 | 页面无致命前端错误 | 成立 | `console --level error` 为空，或错误与操作无关且已归类 |
| PW-06 | 身份正确 | 成立 | 快照/console 里的当前用户标识与预期角色一致 |
| PW-07 | 证据可重放 | 成立 | `trace.zip` 或 `storage-state` + 命令序列能复原同一观测 |
| PW-08 | 无头与有头一致 | 成立 | 两种模式下关键快照的 `role/name/ref` 集合一致（允许顺序不同） |

判据之间是**与**关系：PW-03 成立而 PW-04 不成立，说明「点成功了但顺带改了数据」，
必须写进 `notes.md` 的风险段，而不是当作成功。

### 停止条件

1. **收敛**：同一操作连续两次快照的 `role/name` 集合无变化 → 该操作不再重复。
2. **预算**：单会话交互 >60 次或总时长 >15 分钟 → 停，落盘产物，写 `blocked(budget)`。
3. **不稳定**：同一命令两次都在同一处 `TimeoutError` → 停，改判「该元素不可达」，
   不要靠加 `--timeout` 硬等。
4. **副作用**：`network` 里出现非预期的 `DELETE/PUT` → 立即停会话，核对数据是否被改。
5. **身份不明**：无法确认当前登录身份 → 停，导入 `storage-state` 重开会话，不继续操作。
6. **环境差异**：无头/有头结论冲突且无法归因 → 停，把冲突写进报告，不选一个当结论。

## 工具选择表

| 场景 | 首选 | 备选 | 为什么 | 何时不要用 |
|---|---|---|---|---|
| 打开页面并确认可达 | `playwright-cli goto --wait-for networkidle` | `curl -i` | 真实渲染，能拿到 SPA 结果 | 只要状态码时（浏览器太重） |
| 找可点元素 | `snapshot`（ref） | `role=...[name=...]` | 语义稳定，抗重渲染 | 缓存 ref 跨快照复用 |
| 页面结构大 | `snapshot --interactive-only --depth 4` | `html --selector` | 体积可控 | 全量快照贴进上下文 |
| 判断操作是否生效 | `wait-for --response` | 快照文本断言 | 贴近业务完成点 | 用 `sleep` 代替 |
| 读前端报错 | `console --level error --json` | `screenshot` | 结构化、可 `jq` | 只看截图不看控制台 |
| 抓接口清单 | `network --json` | `route` 拦截 | 真实请求 + 状态码 | 用它替代 `api-recon` 的判据（它不做归一与鉴权） |
| 复跑登录态 | `storage-state export/import` | 重放登录流程 | 稳定、可交接 | 用 `--headers` 塞 cookie（易漏 `localStorage`） |
| 模拟异常分支 | `route --mock-file` / `--abort` | 改后端 | 不动环境就能验降级 | 在生产角色上 mock（结论不可信） |
| 交证据 | `tracing` / `video` | 逐帧截图 | 可回放 | 只看不存（无法复核） |
| 一份 PDF | `pdf` | `screenshot --full-page` | 分页/打印样式真实 | 用 PDF 当 DOM 证据（文本层可能缺） |
| 排查环境问题 | `--headful` + `DEBUG=pw:api` | 换 firefox/webkit | 差异最小化 | 直接把 `--force` 当修法 |

选型三条硬约束：

1. 一个断言只用一个观测源；两源冲突时写进报告，不要「取好看的那个」。
2. 任何会让状态变化的命令（`click` 提交类、`fill --submit`）执行前，先确认有回滚或幂等依据。
3. 工具输出是 `signal`，结论由「判据与停止条件」决定。

## Specific tasks

| 任务 | 读哪篇 | 关键点 |
|---|---|---|
| 想知道每个节点的属性从哪来 | `references/element-attributes.md` | 可访问性属性、`ref` 的来源、属性与角色的映射 |
| 要把探索写成可跑的测试 | `references/playwright-tests.md` | 断言、fixture、`expect` 轮询 |
| 要 mock 接口或改响应 | `references/request-mocking.md` | `route` 的匹配、fallback、`fulfill`/`abort` |
| 要在页面里跑一段 JS | `references/running-code.md` | `eval` 的序列化边界与 `page.evaluate` 差异 |
| 要管理多会话/并发 | `references/session-management.md` | context 隔离、命名、清理 |
| 要复跑登录态 | `references/storage-state.md` | cookie/localStorage 结构、过期、跨域 |
| 要批量生成用例 | `references/test-generation.md` | 从快照生成定位器与断言的完整流程 |
| 要回放一次失败 | `references/tracing.md` | trace 结构、snapshot 时序、如何引用 |
| 要留视频证据 | `references/video-recording.md` | 录制开销、尺寸、与 trace 的取舍 |

具体任务的入口顺序：先 `snapshot` 定性（这是什么页）→ 读对应 reference 定法（用什么命令）
→ 回到本文的「判据」验收。跳过第一步直接读 reference，通常会选错抽象层。
