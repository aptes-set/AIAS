/* legacy-redirects: P9 显式退役映射（只做 path -> 新路由 redirect，不含组件与接口调用） */
/**
 * 7.0 控制面路径的退役映射表（P9）。
 *
 * 约定（由 scripts/check-no-legacy.ps1 门禁检查，见 docs/contracts/v8/P9-CONTRACT.md §4）：
 *   - 这里只出现 `{ path, redirect }` 映射，不挂页面组件、不引入业务模块；
 *   - 不发起任何网络请求，本文件只是路由表片段，由 router/index.js 展开；
 *   - 新增退役路径只往数组里加一项，不要在 router/index.js 里散写。
 *
 * 退役语义：
 *   旧编排/队列/DAG 画布  -> /tasks（队列与 DAG 视图由任务树 + 决策板承载）
 *   旧 AI 渗透台          -> /scans（引擎扫描任务）
 *   旧会话/策略/模型配置  -> /settings 或 /settings/ai
 *   未知 7.0 管理页       -> /settings（/admin/logs 是新页面，命中更具体的路由）
 */
export const legacyRedirects = [
  { path: '/dashboard', redirect: '/' },
  { path: '/ai-pentest', redirect: '/ai-scan' },
  { path: '/research', redirect: '/findings' },
  { path: '/user-center', redirect: '/settings/account' },
  { path: '/report-templates', redirect: '/reports' },
  { path: '/orchestrator', redirect: '/tasks' },
  { path: '/orchestrator/:pathMatch(.*)*', redirect: '/tasks' },
  { path: '/dag', redirect: '/tasks' },
  { path: '/dag/:pathMatch(.*)*', redirect: '/tasks' },
  { path: '/queue', redirect: '/tasks' },
  { path: '/pentest', redirect: '/scans' },
  { path: '/pentest/:pathMatch(.*)*', redirect: '/scans' },
  { path: '/agent/:pathMatch(.*)*', redirect: '/tasks' },
  { path: '/agents', redirect: '/settings/ai' },
  { path: '/scan-tasks', redirect: '/scans' },
  { path: '/crawler', redirect: '/scans' },
  { path: '/vulnerability', redirect: '/vulns' },
  { path: '/vulnerabilities', redirect: '/vulns' },
  { path: '/strategy', redirect: '/settings' },
  { path: '/session-manager', redirect: '/settings' },
  { path: '/ai-settings', redirect: '/settings/ai' },
  { path: '/admin/:pathMatch(.*)*', redirect: '/settings' }
]

export default legacyRedirects
