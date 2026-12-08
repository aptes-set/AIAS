# P9 前端重构验收文档

- 当前状态：Apple Design 已落地大部分（Tasks/TaskDetail/AiScan/AuthPanel/DecisionBoard/AttackChain/EvidenceDrawer，31 tests）；P9 未正式收口（页面清单逐项验收、空/错/载态、窄屏、报告下载补齐）
- 设计：浅色优先，dark 可选，Apple 视觉规范

## 1. 必留页面

```text
Welcome
Login
Overview
Tasks
TaskDetail
AI 扫描
AuthLab / 登录适配
Assets
Findings
Reports
Settings
Account
Access
```

## 2. 必留组件

```text
AppShell
TaskTree
DecisionBoard
AttackChainView
证据抽屉
Timeline
Report reader
Resume / waiting
```

## 3. P5/P6/P7 新增页面

```text
Report/PoC
OOB callback
Auth session
Browser handoff
Internal asset graph
```

## 4. 验收矩阵

```text
[ ] 旧路由不 404（redirect）
[ ] 旧页面源码删除
[ ] TaskDetail 能看树/frontier/attempt/evidence
[ ] DecisionBoard 显示目标/边界/下一步
[ ] AttackChain 显示 candidate/confirmed/dead
[ ] 证据抽屉能打开
[ ] Report/PoC 可阅读
[ ] waiting 页面可 resume
[ ] 空态/错误态/加载态
[ ] mobile 不破版
[ ] Apple 视觉一致：留白/层级/字体/圆角
[ ] build/test 通过
```

## 5. 不做什么

```text
不引入完整图库
不做纯展示 DAG
不让前端从 events 拼假树
```

## 6. 当前文件

```text
frontend/src/views/*
frontend/src/components/*
frontend/src/router/index.js
frontend/src/styles/apple.css
```
