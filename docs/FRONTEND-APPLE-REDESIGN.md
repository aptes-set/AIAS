# AIAS 8.0 前端 Apple Design 重构

- 日期：2026-12-08
- 目标：从 7.0 黑底蓝光 SOC，改为 **light-first 的 Apple 专业工作台**
- 依据：apple-design-skill 0.0.4（MIT，yqstar/apple-design-skill）
- 范围：`frontend/src` 新入口、新外壳、新页面、新主题层

---

## 1. 设计基线

```text
背景        #f5f5f7
卡片        #ffffff
次表面      #fbfbfd
主文字      #1d1d1f
次文字      #6e6e73
三级文字    #86868b
分隔线      rgba(0,0,0,.08)
主色        #0071e3
成功        #248a3d
警告        #b25000
危险        #d70015
圆角        8 / 12 / 16
阴影        低对比，不发光
字体        -apple-system / SF Pro Text / PingFang SC
```

暗色是第二主题，使用石墨层级，不是纯黑霓虹：

```text
背景 #000 · 表面 #1c1c1e · 抬升 #2c2c2e · 主色 #0a84ff
```

主题存储：

```text
localStorage: aias-theme = light | dark
未设置：跟随 prefers-color-scheme
Settings 可切换，AppShell 也可切换
```

---

## 2. 信息架构

主导航收敛到 5 个工作入口，并单独提供 AI 扫描：

```text
概览
任务
AI 扫描
资产
发现
报告
设置（底部 / 用户菜单）
```

旧 7.0 路由保留重定向：

```text
/dashboard        -> /
/ai-pentest       -> /tasks
/research         -> /findings
/user-center      -> /settings/account
/report-templates -> /reports
/monitor,/queue,/strategy,/session-manager,/ai-settings -> /settings
/admin/**         -> /settings
```

---

## 3. 新页面

```text
WelcomeView       浅色产品页，没有渐变、光晕、巨大数据墙
LoginView         浅色登录卡，保留验证码/记住我
AppShell          236px 侧栏 + 52px 顶栏 + ⌘K 跳转
OverviewView      需要处理 -> 进行中/完成 -> 统计
TasksView         筛选/搜索/新建任务/任务表
AiScanView        AI 扫描入口 + 实时事件
TaskDetailView    概览/推理/树/证据/报告 + waiting 接管
AssetsView        资产列表/新增
FindingsView      发现列表/详情抽屉
ReportsView       报告列表/阅读抽屉/打印
SettingsView      外观/账户/运行时/关于
AccountView       个人信息/修改密码
```

AI 扫描是当前可执行入口：

```text
左侧 AI 扫描
填写目标 / 提示 / 授权编号
选择沙箱或真实资产
开始扫描
点击任务行查看事件
```

说明：该入口暂时桥接旧 AI 执行器；P3 完成后切换到 8.0 ReasoningRuntime，旧入口在 P10 删除。

任务详情支持：

```text
waiting_user       输入
waiting_captcha    验证码
waiting_credential 用户名/密码
waiting_approval   批准/拒绝
finalizing         报告生成中
stop               停止并进入 finalizing
```

树/证据/报告读取 8.0 可选接口；接口未就绪时显示明确空状态，不伪造数据。

---

## 4. 组件与视觉

```text
不再使用渐变、发光、鼠标光晕、玻璃拟态
侧栏/顶栏/卡片全部实底
按钮：主按钮 Apple Blue；次按钮白底细边
输入：白底内边框，聚焦 2px 蓝环
表格：浅色表头、细分隔线、低对比 hover
下拉：触发器与展开菜单统一 7px 行圆角
移动端：底部 5 项导航，内容单列
```

删除/停用：

```text
frontend/src/styles/enhance.css  不再引入
CursorGlow                       不再渲染
旧 theme/landing/aias CSS        不再引入
旧 7.0 页面                      保留文件但不再挂路由
```

---

## 5. 验证

```text
npm run build
✓ built successfully

npm run test
5 files / 17 tests passed
```

页面截图：

- [浅色概览](design/screenshots/overview-light.png)
- [任务列表](design/screenshots/tasks-light.png)
- [AI 扫描](design/screenshots/ai-scan-light.png)
- [任务详情](design/screenshots/task-detail-light.png)
- [设置](design/screenshots/settings-light.png)
- [移动端](design/screenshots/overview-mobile-light.png)
- [暗色主题](design/screenshots/overview-dark.png)
- [欢迎页](design/screenshots/welcome-light.png)

真实 Docker API 验证：

```text
POST /api/auth/login           成功
GET  /api/v1/tasks            200
POST /api/v1/tasks            200
```

---

## 6. 限制

```text
前端已完成 8.0 当前 API 的页面与状态。
树 / 证据 / 报告 tab 已接可选接口；后端 P4/P5 未完成时显示空状态。
旧 7.0 页面文件尚未删除，当前不进入路由（P10 统一清理）。
Docker 前端镜像需要重新 build 或复制 dist 才会看到改动。
```
