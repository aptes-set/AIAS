# UI Phase 1.2 + 1.7（补）：会话列表 / 越权提示条 / reports 空错态

日期：2026-12-10　范围：`frontend/src/**`、`frontend/tests/**`（未碰 backend / ai-platform / labs / scripts / matrix.json，未 commit）

## 1. 改了哪些文件

| 文件 | 一句话 |
| --- | --- |
| `frontend/src/store/authzHint.js`（新增） | `authz_need_detected` 的前端状态：从 task_event 数组里取最后一条提示，读写 `localStorage.authz_hint_dismissed`。 |
| `frontend/src/components/AuthPanel.vue` | 新增**会话列表 UI**（每 label 一行：打开真实画面 / 我已完成登录 / 删除，1 位起、上限 4、删除只删该 label）+ **越权提示条**（三个按钮，非弹窗）。 |
| `frontend/src/views/TaskDetailView.vue` | 把事件流（`events` ref，和 `decision_frame`/`tool_route` 同一个 SSE/轮询源）里的 `authz_need_detected` 用 `extractAuthzHint` 算成 `authzHint` 传给 AuthPanel。 |
| `frontend/src/views/ReportsView.vue` | 载态/错态/空态/列表改成 `v-if / v-else-if` 互斥；错态给限宽横幅 + `重试` 按钮；`load()` 兜住 `HTTP 200 + code!=200`。 |
| `frontend/tests/authz-hint.test.js`（新增） | 12 条：无事件只有 1 位 / 注入事件出提示条 / 加对比账号长第二位 / 暂不需要不落盘 / 不再提示落盘且"刷新"不再出现 / 4 位上限 disabled / 删除只删该 label / 后端 labels 归一 / 事件流→提示条接线（TaskDetailView）。 |
| `frontend/tests/reports-states.test.js`（新增） | 4 条：空态文案 / `code=50000` 错态 + 重试 / 真 5xx 错态 + 重试恢复 / 错态 DOM 里不存在空态块 + 横幅限宽。 |

### 行为契约（验收时可直接照着点）

- **默认 1 个登录位**：`sessions` 初始只有 `primary`（handoff 里是 primary/secondary/… 之一就沿用，`user-requested` 这类探测 label 归一到 `primary`）。
- **上限 4**：到 4 个时 `[+ 新建会话]` `disabled`，并显示"最多 4 个会话，先删除不用的会话"（`data-test="session-limit-hint"`）。
- **删除只删该 label**：调 `POST /v1/tasks/{id}/login-handoff/screen/close`（body `{label}`），本地只移除该行；只剩 1 行时删除按钮 `disabled`。响应里若带 `labels`（后端真实会话列表）则以服务端为准。
- **每个 label 的按钮用自己的 label**：`screen` / `finish` 都带 `label`，对应后端 `screen-login-<label>` 的独立 context（A、B 两套 cookie 互不覆盖）。
- **提示条**：只在收到 `authz_need_detected` 时出现，文案
  `检测到可能需要验证越权：<endpoint>。要验证"用户 A 能否访问用户 B 的数据"需要两个账号。`
  `[加一个对比账号]` → 长出第二位并收起提示；`[暂不需要]` → 本次页面内收起（不写存储）；`[不再提示]` → `localStorage.setItem('authz_hint_dismissed','1')`，刷新后不再出现。
- **reports 三态互斥**：`loading → error → empty → table`，错态时 `[data-test="report-empty"]` 在 DOM 里不存在（不是靠 CSS 隐藏），错态横幅 `max-width: 640px` + 正文可换行。

## 2. 自检（真跑，命令原样）

### `cd D:\projects\AIAS\frontend; npm test`

新增两个文件的关键行：

```
✓ tests/reports-states.test.js (4 tests) 476ms
✓ tests/authz-hint.test.js (12 tests) 1049ms
```

输出尾部：

```
     ✓ shows the empty state when there is no log  372ms
 ✓ tests/task-flow.test.js (7 tests) 1182ms
     ✓ renders paged tasks, total count and page size controls  362ms

 Test Files  19 passed (19)
      Tests  83 passed (83)
   Start at  03:48:39
   Duration  7.00s (transform 10.39s, setup 0ms, import 70.53s, tests 12.55s, environment 22.26s)
```

（基线 17 文件 / 67 条 → 现在 19 文件 / 83 条，新增 16 条；既有用例全绿，没有删断言、没有 skip。）
stderr 里 `DOMException: iframe page loading is disabled` 与 `--localstorage-file` 警告是基线就有的 happy-dom/Node 噪声，与本次改动无关。

### `cd D:\projects\AIAS\frontend; npm run build`

```
> sentinel-x-frontend@0.0.0 build
> vue-tsc -b && vite build
```

输出尾部：

```
dist/static/TaskDetailView-BuMCi1kG.js              74.74 kB │ gzip:  23.97 kB
dist/static/user-Bs9ZRS9W.js                       199.81 kB │ gzip:  70.83 kB
dist/static/index-CkHpEeuk.js                      837.07 kB │ gzip: 263.60 kB
```
（中间省略的是逐文件 dist 列表；`vue-tsc -b` 无任何类型错误，直接进入 vite build。）
最后一段（build 尾部）：

```
(!) Some chunks are larger than 500 kB after minification. Consider:
- Using dynamic import() to code-split the application
- Use build.rolldownOptions.output.codeSplitting to improve chunking: ...
- Adjust chunk size limit for this warning via build.chunkSizeWarningLimit.
✓ built in 1.56s
```

chunk 体积警告是既有现象（`index-*.js` 837 kB），非本次引入。

## 3. 用户怎么看到这个提示（3 步）

1. 打开任务详情 `/tasks/<taskId>`（任务处于 `waiting_login` 或 `mode=login`）→ 顶部"人工登录"面板里默认只有 **1 个登录位**。
2. 等后端在事件流里写下 `authz_need_detected`（越权线索，紧跟 `decision_frame`）→ 面板顶部出现**蓝色提示条**：`检测到可能需要验证越权：http://…/api/users/bob/orders。…需要两个账号。`
3. 点 **`加一个对比账号`** → 登录会话列表立刻多出 `secondary` 一行；两行各自 `打开真实画面` 登录 A/B，再点各自的 `我已完成登录`（cookie 分开落库，互不覆盖）。

## 4. 遗留 / 已知限制

- `docs/acceptance/matrix.json` 未改（按分工由 lead 合并，本次只给建议条目）。
- 会话列表是**前端本地状态**：后端在 `screen` / `screen/close` 响应里带 `labels` 时才以服务端为准；重进任务详情不会自动枚举"上次那 4 个 label"（需要一个 `GET /login-handoff/screens` 列表接口才能补齐，属 N-36 的下一半）。
- 提示条只出现在任务详情页的 AuthPanel；`AiScanView` 的任务列表页没有提示条（那里本来也不做登录）。
- 前端不判断"第二个账号是否已登录成功"，真实判定仍在后端 `authz_compare`（A 看 A → refuted，A 看 B → confirmed）——前端只负责提示与加账号。
- 没有真实 noVNC 双账号 e2e（需要 labs 里双账号靶场 + 人工点两次登录）；本次是 vitest DOM 断言层。
- 未跑 `scripts/acceptance.ps1`（约定由 lead 跑门禁）。

## matrix items

建议加入 `P9` 阶段（该阶段已有 P9-01/02/03/04 的 L3+ cmd 条目，且已有 `负向` 用例，符合 R1/R2）。
两条都只用 ASCII 子串、命令里无 `;`/`&&`/`||`、`expect` 齐全（R3/R6/R7 自检已核）。
`expect.contains` 里的 needle 是**实际输出里出现过的行**（已跑 `npx --no-install vitest run <file>` 验证）。

```json
[
  {
    "id": "P9-06",
    "title": "负向：reports 页错态不得同时渲染空态块（HTTP 200 + code=50000 / 真 5xx 都出错误横幅 + 可点重试）",
    "level": "L2",
    "kind": "cmd",
    "cwd": "frontend",
    "command": "npx --no-install vitest run tests/reports-states.test.js",
    "expect": {
      "exit": 0,
      "contains": ["reports-states.test.js", "4 passed"]
    }
  },
  {
    "id": "P9-07",
    "title": "越权提示条与会话位：无 authz_need_detected 时只有 1 位；注入后出提示条 + 加对比账号长第二位；不再提示落 localStorage；4 位上限 disabled；删除只删该 label",
    "level": "L2",
    "kind": "cmd",
    "cwd": "frontend",
    "command": "npx --no-install vitest run tests/authz-hint.test.js",
    "expect": {
      "exit": 0,
      "contains": ["authz-hint.test.js", "12 passed"]
    }
  }
]
```

说明：

- 两条都是 **L2 / cmd**：验的是前端 DOM 行为与状态机，不是 L3/L4 的产品路径命令，所以不触发 R1 的"L3/L4 必须是产品路径"；P9 阶段里 L3+ 的 cmd 条目仍由 P9-01~04 承担。
- `cwd` 用 `frontend`（与 G-05a/G-05b 同口径），命令本身不含 `cd`/`&&`，退出码就是 vitest 自己的退出码。
- 用 `npx --no-install` 而不是 `npx`：只走 `node_modules/.bin`，不联网、不兜底安装。
- 若更希望"一条命令覆盖全部前端用例"，GLOBAL 的 G-05a（`npm test`）已经整体覆盖；上面两条是给 P9 阶段做**可归因的细分信号**（谁红了能一眼看出是 reports 还是 authz）。
