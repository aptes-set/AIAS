# P9 前端收口（CONTRACT）

- 日期：2026-12-09
- 阶段：P9（前端收口）· 分支 `v8-clean`
- 写者：`frontend-p9`（子写者）· 判定：lead 跑 `scripts/acceptance.ps1 -Stage P9`
- 上游文件：`docs/contracts/v8/00-EXECUTION-RULES-P-SERIES.md`、`docs/FRONTEND-APPLE-REDESIGN.md`、`docs/acceptance/README.md`、`docs/00-PLAN.md` §P9
- 本文件是 P9 的**唯一实现口径**；实现、单测、`scripts/e2e/verify_p9_ui.py`、`docs/acceptance/_fragments/P9.json` 都必须与本文对齐。

---

## 0. 一句话

前端把"能力"变成"看得懂、点得动、演示不翻车"的产品面：
**页面清单逐项走查 + 空/错/载三态齐 + 窄屏（≤480px）不破版 + waiting_user 可 resume + 报告阅读器可用 + 旧路由 redirect 且旧组件不复活 + 乱码清零**。
本阶段**不改后端/AI 代码、不改资产模块既有行为、不改 Apple token 定义**。

---

## 1. 范围

### 1.1 允许改

```text
frontend/src/**           页面/组件/路由/样式（本阶段唯一产品代码写域）
frontend/src/router/legacy-redirects.js  旧路径退役映射（G-01 门禁的唯一例外文件）
frontend/vite.config.ts   构建产物目录（assetsDir: static，见 §4.1）
frontend/nginx.conf       镜像内 nginx（静态目录改名同步）
frontend/tests/**         组件与路由单测（只许增，现有断言只许加强到本契约口径）
frontend/scripts/**       本阶段新增的源码门禁脚本（scan-mojibake.mjs）
scripts/e2e/verify_p9_ui.py    本阶段验收脚本（新文件，不改他人脚本）
docs/contracts/v8/P9-CONTRACT.md（本文件）
docs/evidence/p9/<timestamp>/**  本阶段截图与证据
docs/acceptance/_fragments/P9.json
```

### 1.2 禁止改

```text
backend/**  ai-platform/**  engine/**          （非本阶段写域）
frontend/src/styles/apple.css 里的 :root token 定义（只允许新增布局/断点规则，不改色值/圆角/阴影变量）
docs/acceptance/matrix.json、docs/00-*.md、docs/REPORT-*、docs/contracts/v8/0*-*.md
资产模块既有行为：AssetsView 的列表/新增/编辑动作语义与 api 契约不变（只补三态与窄屏）
git commit / git push（lead 统一提交）
```

### 1.3 Apple 视觉基线（不变）

`docs/FRONTEND-APPLE-REDESIGN.md` §1 的 light-first token、`⌘K` 跳转、下拉 7px 行圆角、无渐变/无发光/无玻璃拟态。
本阶段新增的 CSS 只能：加断点、加骨架/空态/错态样式、加抽屉与对话框的窄屏自适应。

---

## 2. 页面清单（P9 冻结）

路由以 `frontend/src/router/index.js` 为准；"状态"列 = 该页必须可复现的四种视图状态。

| # | 路由 | 视图 | 主要数据源 | 空态 | 错态 | 载态 | 备注 |
|---|---|---|---|---|---|---|---|
| 1 | `/welcome` | WelcomeView | 无 | — | — | — | 静态产品页 |
| 2 | `/login` | LoginView | `/api/captcha`、`/api/auth/login` | — | 表单内错误 | 按钮 loading | 验证码/记住我保留 |
| 3 | `/` | OverviewView | `/dashboard/stats`、`/tasks` | ✓ | ✓ | ✓ skeleton | 需要处理 → 进行中 → 统计 |
| 4 | `/tasks` | TasksView | `/v1/tasks` | ✓ | ✓ | ✓ skeleton | 筛选/搜索/新建 |
| 5 | `/tasks/:taskId` | TaskDetailView | `/v1/tasks/{id}` + tree/evidence/report/timeline/events | ✓ 每 tab | ✓ inline-error | ✓ skeleton | 见 §3 |
| 6 | `/ai-scan` | AiScanView | `/v1/tasks`、events | ✓ | ✓（本阶段补） | ✓（本阶段补 skeleton） | 创建任务入口 |
| 7 | ~~`/auth-lab`~~ | ~~AuthLabView~~ | — | — | — | — | **2026-12-11 移除**：该页只是全局 Adapter 手工验证台，任务内人工登录已由 AuthPanel（`/v1/tasks/{id}/auth/*` + login-handoff）覆盖；页面、路由、菜单、`/api/v1/auth/*` 代理与对应测试一并删除。`AuthLabController`（`/auth-lab/login`、`/auth-lab/captcha`）是自建靶站，T3 验收链依赖，保留 |
| 8 | `/assets` | AssetsView | `/assets`、`/asset-groups` | ✓ | ✓ | ✓ | **只读加固，不改行为** |
| 9 | `/findings` | FindingsView | `/vulns` | ✓ | ✓ | ✓ | 详情抽屉 |
| 10 | `/scans` | ScanTasksView | `/scan-tasks` | ✓ | ✓ | ✓ | 引擎扫描任务 |
| 11 | `/scans/new` | ScanNewView | `/scan-tasks/types` | ✓（类型空） | ✓ | 按钮 loading | 新建扫描 |
| 12 | `/scans/:id` | ScanDetailView | `/scan-tasks/{id}` + 12 类结果 | ✓ 每 tab | ✓ | ✓ skeleton | 结果表 |
| 13 | `/vulns` | VulnsView | `/vulns` | ✓ | ✓ | ✓ | 漏洞台账 + 详情/编辑 |
| 14 | `/reports` | ReportsView | `/reports`、`/reports/{id}/content|download|pdf` | ✓ | ✓ + 抽屉内错误（本阶段补） | ✓ skeleton + 纸张骨架 | 预览抽屉/阅读器/下载/PDF |
| 15 | `/monitor` | MonitorView | `/monitor/*` | ✓ | ✓ | ✓ | 需 `system:user:manage` |
| 16 | `/admin/logs` | LogsView | `/admin/logs` | ✓ | ✓ | ✓ | 需 `log:list` |
| 17 | `/settings` | SettingsView | 本地 | — | — | — | 外观/信息 |
| 18 | `/settings/ai` | AiSettingsView | `/ai-config/*` | ✓ | ✓ | ✓ | BYOK |
| 19 | `/settings/account` | AccountView | `/user/profile`、`/user/password` | — | ✓（本阶段补） | ✓（本阶段补） | 强改密跳转落点 |
| 20 | `/settings/access` | AccessView | `/admin/users`、`/admin/roles` | ✓ | ✓ | ✓ | 需 `user:list` |
| 21 | `/:pathMatch(.*)*` | NotFound | 无 | — | — | — | 未知路径 404 语义页 |

组件（不算页面，但被走查覆盖）：
`AppShell`（侧栏/顶栏/⌘K/主题）、`TaskTree`、`DecisionBoard`（含 frontier 下一步）、`AttackChainView`、`EvidenceDrawer`、`TaskReportPanel`、`TaskTimeline`、`TaskEventStream`、`AuthPanel`。

---

## 3. 任务详情状态矩阵（waiting / resume）

| 任务 state | 期望 UI | 可执行动作 | 断言锚点 |
|---|---|---|---|
| `planning` / `running` | 正常详情 + SSE 事件流 | 停止 | `[data-test="task-facts"]` |
| `waiting_user` | 顶部 `waiting-panel`（提示 + 补充说明输入） | **继续任务（resume）** | `[data-test="waiting-panel"]` + 按钮文案"继续任务" |
| `waiting_captcha` / `waiting_credential` / `waiting_login` | `AuthPanel`（按 Adapter 字段渲染，含验证码图） | 提交/刷新验证码 | `.auth-panel` |
| `waiting_login` + `mode=login` | `AuthPanel` 常驻 | 提交 | `.auth-panel` |
| `blocked_biometric` | `AuthPanel` + 阻塞说明 | 无（不可 resume） | `.auth-panel` |
| `finalizing` | `finalizing-bar`（正在生成报告） | 报告 tab 刷新 | `.finalizing-bar` |
| `stopped` | 详情 + **恢复任务** 按钮 | resume | 按钮文案"恢复任务" |
| 终态（done/failed/cancelled） | 详情 + 报告 tab 可用 | 无 resume | 报告 tab 内容 |
| 任务不存在/无权限 | `empty-state`（任务不存在或没有权限） | 返回列表 | 文案断言 |

resume 语义：`POST /v1/tasks/{id}/resume`，成功后状态由后端返回；前端**不得**自行伪造状态。

---

## 4. 旧路由 redirect 表（本阶段新增）

`/orchestrator`、`/pentest`、`/agent/*`、`/queue`、`/dag` 等 7.0 路径不再有页面组件，只在 router 里做 redirect。
旧页面源码**不保留**（`frontend/src` 里不存在对应 `.vue`），旧 API 调用不保留。

| 旧路径 | 去向 | 理由 |
|---|---|---|
| `/orchestrator`、`/orchestrator/:pathMatch(.*)*` | `/tasks` | 编排控制面 → 任务列表（队列/DAG 视图以 task_tree + DecisionBoard 补回） |
| `/dag`、`/dag/:pathMatch(.*)*` | `/tasks` | DAG 画布 → 任务详情的"树/决策" tab |
| `/queue` | `/tasks` | 任务队列 → 任务列表 |
| `/pentest`、`/pentest/:pathMatch(.*)*` | `/scans` | 7.0 AI 渗透台 → 引擎扫描任务 |
| `/agent/:pathMatch(.*)*` | `/tasks` | agent 会话页 → 任务详情 |
| `/agents` | `/settings/ai` | agent/模型配置 → AI 设置 |
| `/scan-tasks`、`/crawler` | `/scans` | 7.0 扫描/爬虫入口 |
| `/vulnerability`、`/vulnerabilities` | `/vulns` | 7.0 漏洞页 |
| `/dashboard` | `/` | 7.0 仪表盘 |
| `/ai-pentest` | `/ai-scan` | 7.0 AI 扫描 |
| `/research` | `/findings` | 7.0 研究发现 |
| `/user-center` | `/settings/account` | 7.0 用户中心 |
| `/report-templates` | `/reports` | 7.0 报告模板 |
| `/strategy`、`/session-manager`、`/ai-settings` | `/settings`、`/settings/ai` | 7.0 策略/会话/模型配置 |
| `/admin/**`（除 `/admin/logs`） | `/settings` | 7.0 管理后台 |

约束：
1. redirect 用 router 记录级 `redirect`（不新增组件、不写转发页）。
2. 全部旧路径映射集中在 `frontend/src/router/legacy-redirects.js`（导出 `legacyRedirects` 数组），
   `router/index.js` 只 `...legacyRedirects` 展开 —— 这是 G-01（`scripts/check-no-legacy.ps1`）
   允许的唯一例外文件；`index.js` 自身不得出现旧控制面字样。
3. 该文件里只允许 `{ path, redirect }` 映射：不 import 任何页面组件/接口模块、不发网络请求
   （门禁用 `axios|fetch(|/api/|import .*View` 检查，注释里踩雷也算命中）。
4. `/admin/logs` 是新页面（操作日志），必须先于 `/admin/:pathMatch(.*)*` 命中。
5. 未知路径落到 `NotFound`（不是空白页、不是死循环）。
6. 浏览器直连 `GET /orchestrator` 由 nginx SPA fallback 返回 `index.html`（200），随后前端跳转到 `/tasks` —— 断言看**最终 URL + 最终页面锚点**，不看首跳状态码。

### 4.1 静态目录与产品路由的撞名（走查发现并修复）

`/assets`（资产页）会被 nginx 的静态目录 `/usr/share/nginx/html/assets/` 抢走：
`try_files $uri $uri/ /index.html` 命中目录后 301 到 `/assets/`，再因 `autoindex off` 返回 **403**。
修复（前端写域内，不改部署侧 nginx 挂载）：

```text
frontend/vite.config.ts   build.assetsDir = 'static'   -> 产物 /static/*.js|css
frontend/nginx.conf       location /assets/ -> /static/（镜像内配置同步；长缓存语义不变）
结果：https://localhost/assets -> 200 index.html（资产页正常），/static/* 200
```

---

## 5. 乱码（mojibake）口径

定义：源码中出现 GBK/UTF-8 往返造成的乱码字符（如 `锛`、`鈥`、`鍒`、`銆`、`浠`、`鏄`、`鎴`、`鍜`、`浣`、`寮`、`瀹`、`鍚`、`鏍`、`缁`、`璁`、`鏂`、`鐢`、`鐐`、`鎵`、`涓`、`澶`、`瑕`、`鍐`、`瀛`、`鍙`、`鍔`、`椤`、`鐩`、`鏃`、`鏆`、`鏁`、`鏋`、`绔`、`缃`、`缂`、`缇`、`鍓`、`鎻`、`鎾`、`閰`、`閿`、`閺`、`閻`、`閹`、`闁`、`缁`、`绮`、`鍥`、`璋`、`鍏`、`鍖`、`鍘`、`鍝`、`鍞`、`闄`、`璇`、`鎬`、`鏉`）（含 `U+FFFD` 替换符与 `â€¦` 类 Latin-1 乱码）。

处理优先级：**用户可见文案 > 注释 > 内部标识**。标识符（selector/data-test/事件名）乱码按用户可见处理（会出现在 DOM 里）。

现状（2026-12-09 实测）：
- `frontend/src/**` 共 658 个不同 CJK 字符，全部为常用简体字，无乱码；非 CJK 非 ASCII 字符只有 `→ · ⌘ ⌄` 四个。
- 因此 P9-03 的交付形态是**门禁 + 自检 + 端到端负向**：脚本 `frontend/scripts/scan-mojibake.mjs`
  ①自带负向自检（运行时用码点拼出已知乱码样例，必须被检出）；②扫真实源码必须 0 命中；
  ③验收脚本再往 `frontend/src` 真的塞一个乱码探针文件，扫描器必须 FAIL，删掉后必须恢复 PASS。
  后续任何回归（含新写页面）都会被它挡住。检测字符集按**码点**维护，脚本自身不含乱码字符，避免自我误伤。
- 注意：Windows PowerShell 控制台把 UTF-8 中文按 GBK 解码会**显示**成乱码（`Get-Content` 看到 `鍙栨渶` 一类），这是控制台显示问题，不是源码乱码；判定一律以 UTF-8 解码后的扫描结果为准。

---

## 6. 窄屏（≤480px）口径

| 元素 | ≤900px（已有） | ≤480px（本阶段新增） |
|---|---|---|
| 侧栏 | 底部 5+ 项横滑 | 保持横滑，图标/文字不换行、不溢出 |
| 顶栏 | padding 16px | 收起面包屑、标题单行省略 |
| 内容 | 单列、padding 16px | padding 12px，卡片内 padding 缩小 |
| 抽屉（报告/发现/漏洞/日志） | 固定像素宽 | **全宽**（`width:100%!important`），内容区可滚动 |
| 对话框（新建任务/生成报告/新增资产/⌘K） | 固定 520–620px | `width: calc(100vw - 24px)`，不横向溢出 |
| 详情 tabs（8 个） | 单行 | 横向滚动，不换行挤压 |
| 表格 | 列宽固定 | 容器内横向滚动，页面本身不横向滚动 |
| 报告阅读器 | `height: calc(100vh - 168px)` | 同式，纸张 padding 缩小 |
| 判定 | —— | `document.scrollingElement.scrollWidth <= window.innerWidth + 1`（允许 1px 舍入） |

---

## 7. 验收口径（P9-01 … P9-05）

矩阵 fragment：`docs/acceptance/_fragments/P9.json`；执行器：`scripts/e2e/verify_p9_ui.py`（支持 `--only <ID>`）。
`expect.contains` 只用 ASCII；脚本内所有 check 名用 ASCII，中文只出现在截图文件名与 JSON 证据里。

| ID | Level | kind | 内容 | 命令 | 期望 |
|---|---|---|---|---|---|
| P9-01 | L4 | cmd | 全页面视觉走查：18 条路由（2026-12-11 移除 `/auth-lab` 后；旧文案写 21 是历史数字）桌面 1440×900 + 窄屏 390×844，截图落 `docs/evidence/p9/<ts>/`；含空态/错态/载态断言（空/错用 Playwright route 拦截造，载态用延迟响应抓骨架），waiting_user 面板 + 继续任务按钮存在，报告抽屉可打开且纸张阅读器渲染，窄屏横向溢出 = 0 | `python scripts/e2e/verify_p9_ui.py --only P9-01` | `[PASS] P9-01`、`FAIL=0` |
| P9-02 | L3 | cmd | 旧路由 redirect：逐个访问 `/orchestrator /dag /queue /pentest /agent/1 /scan-tasks /crawler /vulnerability`，最终 URL 落在 §4 指定新路由；且 `/orchestrator` 页面不含任何旧编排组件锚点；未知路径落 NotFound | 同脚本 `--only P9-02` | `[PASS] P9-02`、`redirect_cases=8`、`FAIL=0` |
| P9-03 | L2 | cmd | 乱码清零：`node frontend/scripts/scan-mojibake.mjs`（自检 + 源码扫描）＋端到端探针（植入乱码文件必须被拒、删除后恢复通过），范围 `frontend/src` + `frontend/tests` + `index.html` | 同脚本 `--only P9-03` | `[PASS] P9-03`、`mojibake_hits=0`、`FAIL=0` |
| P9-04 | L4 | cmd | **负向**：旧页面源码/旧 API 调用不存在。检查器先在**植入的旧面样例**上必须报违规（证明检测器真的会拒），再对真实 `frontend/src` 断言 0 违规；口径：旧组件 import/符号、旧控制面 API 端点、旧页面路径（只允许出现在 redirect 行；`src/api/**` 的 API base 不参与该条）；白名单只允许两个与旧控制面无关的新域枚举/接口（`authorized_pentest` 扫描类型值、`/admin/users` 访问管理接口） | 同脚本 `--only P9-04` | `[PASS] P9-04`、`negative_control=rejected`、`old_surface_hits=0`、`FAIL=0` |
| P9-05 | L5 | manual | 人眼视觉签字（桌面/窄屏截图对照 Apple 基线：层级、留白、圆角、无渐变发光、暗色不刺眼、下拉展开与触发一致） | `python scripts/e2e/verify_p9_ui.py --only P9-05` | `PENDING-HUMAN`（不计 PASS，不阻塞开发，阻塞发布） |

L4 负向补充（P9-04 的语义）：
> "该拒的会拒"的实证是**双跑**——同一检测器，喂一份含有 `OrchestratorView.vue` + `/api/v1/agent` 的植入样例必须判 FAIL（否则说明检查器是空转），喂真实源码必须判 PASS。

---

## 8. 证据与执行

```text
1) build/test     : cd frontend; npm test（≥65，只增不减）; npm run build
2) 源码门禁        : node frontend/scripts/scan-mojibake.mjs
3) 真栈 UI 验收    : python scripts/e2e/verify_p9_ui.py             (需栈在跑 + 前端镜像已重建)
                      python scripts/e2e/verify_p9_ui.py --only P9-01
4) 截图            : docs/evidence/p9/<YYYYmmdd_HHMMSS>/desktop-*.png / narrow-*.png
5) 证据 JSON       : docs/evidence/p9/<ts>/summary.json（含每步 URL、断言、截图名、shim 标记）
6) 镜像重建        : cd D:\projects\AIAS-docker; docker compose build frontend; docker compose up -d frontend
7) 真请求          : http://localhost<path>（nginx 80 → 301 https）→ 最终 200；页面引用的 /static/*.js|css 无 404
```

数据与清理约束：
- 截图与断言默认跑在**真实栈**上（admin 账号 + 验证码从 Redis 读取，走产品登录路径）。
- 主库现在的可用业务数据为 0（`task=0 / vulnerability=0`），空态用真实接口天然复现。
- 需要"有数据"或"错误态"的断言一律用 Playwright `page.route` 拦截并**在证据 JSON 里标记 `shim: true`**，不写库、不造残留（G-06）。
- waiting_user 的 resume 按钮存在性用拦截的 waiting 任务断言；点击后发出的 `POST /v1/tasks/{id}/resume` 也被拦截并断言（不产生真实状态迁移）。
- 本阶段脚本**不写主库**，故无需 runtime.pause。

---

## 9. 交付清单（子写者产出）

```text
docs/contracts/v8/P9-CONTRACT.md                  ← 本文件（先写契约）
frontend/src/router/legacy-redirects.js           旧路径退役映射（G-01 唯一例外文件，index.js 只展开）
frontend/src/router/index.js                      展开 legacyRedirects（自身不含旧控制面字样）
frontend/vite.config.ts + frontend/nginx.conf     产物目录 assets -> static（/assets 路由撞名修复）
frontend/src/utils/request.js                     错误消息中文化（5xx/网络错误不再漏 axios 英文）
frontend/scripts/scan-mojibake.mjs                乱码门禁（自检 + 端到端可拒）
frontend/src/views/*.vue                          三态补齐 / 窄屏 / 抽屉自适应 / 报告错误态
frontend/src/styles/apple.css                     ≤480px 断点（只加布局规则，不动 token）
frontend/scripts/scan-mojibake.mjs                乱码门禁（含负向自检）
frontend/tests/*.test.js                          redirect 表、三态、窄屏抽屉尺寸等新增断言
scripts/e2e/verify_p9_ui.py                       P9-01..P9-05 执行器
docs/evidence/p9/<ts>/*.png + summary.json        截图与证据
docs/acceptance/_fragments/P9.json                矩阵 fragment（5 条）
```

不宣布"P9 完成"：由 lead 跑 `acceptance.ps1 -Stage P9` 判定。
