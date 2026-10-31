# AIAS 7.0 PC Command Center UI（阶段 2/C）

## 范围

- 仅 PC 端，不做移动端重排
- 在既有深色 SOC 基础上重做视觉层，不改业务流/接口
- 本轮覆盖：全局壳（侧栏/顶栏/页面头）、Dashboard、审批中心
- 其余页面继承新的 token、面板、表格、按钮、弹窗样式

## 设计

- 主色：`#6b9cff`；辅助青 `#22d3ee`
- 背景：深海军蓝 + 网格纹理 + 双径向光晕
- 侧栏：248px，品牌标记、分组标签、左侧发光 active 指示
- 顶栏：半透明模糊、环境徽标、用户胶囊
- 页面：留白更大、标题层级更清晰、KPI/面板统一 16px 圆角
- 表格：透明底、轻分隔线、10px 大写字距表头
- 审批：4 格队列摘要（PENDING / HUMAN / ONCE-TASK / REFRESH）
- 焦点可见、reduced-motion 保留

## 文件

- `frontend/src/styles/aias-console.css`
- `frontend/src/views/Layout.vue`
- `frontend/src/views/DashboardView.vue`
- `frontend/src/views/ApprovalCenter.vue`

## 验证

- `npm run build` OK
- `npm test -- --run`：**18 passed**
- 1600×1000 登录后截图：
  - `docs/assets/aias-7-dashboard.png`
  - `docs/assets/aias-7-approvals.png`
- HTTPS 200；preflight ALL GREEN

## 说明

- 审批页当前队列为 0，显示空态；有 pending 时沿用新表格/弹窗样式
- 本轮不是“全站每页重写”，是 PC 壳 + Dashboard + 审批中心的全面视觉升级；后续页面按同一设计系统逐步替换
