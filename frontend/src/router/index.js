import { createRouter, createWebHistory } from 'vue-router'
import { ElMessage } from 'element-plus'
import { useUserStore } from '@/store/user'
import {
  bootstrapSession,
  getAccessToken,
  getPermissions,
  getPermissionsFetchedAt,
  getUsername
} from '@/utils/auth'

import AppShell from '@/components/AppShell.vue'

const routes = [
  { path: '/welcome', component: () => import('@/views/WelcomeView.vue'), meta: { title: '欢迎' } },
  { path: '/login', component: () => import('@/views/LoginView.vue'), meta: { title: '登录' } },
  {
    path: '/',
    component: AppShell,
    children: [
      { path: '', component: () => import('@/views/OverviewView.vue'), meta: { requiresAuth: true, title: '概览' } },
      { path: 'tasks', component: () => import('@/views/TasksView.vue'), meta: { requiresAuth: true, title: '任务' } },
      { path: 'ai-scan', component: () => import('@/views/AiScanView.vue'), meta: { requiresAuth: true, title: 'AI 扫描' } },
      { path: 'auth-lab', component: () => import('@/views/AuthLabView.vue'), meta: { requiresAuth: true, title: '登录适配' } },
      { path: 'tasks/:taskId', component: () => import('@/views/TaskDetailView.vue'), meta: { requiresAuth: true, title: '任务详情' } },
      { path: 'assets', component: () => import('@/views/AssetsView.vue'), meta: { requiresAuth: true, title: '资产' } },
      { path: 'findings', component: () => import('@/views/FindingsView.vue'), meta: { requiresAuth: true, title: '发现' } },
      { path: 'scans', component: () => import('@/views/ScanTasksView.vue'), meta: { requiresAuth: true, title: '扫描任务' } },
      { path: 'scans/new', component: () => import('@/views/ScanNewView.vue'), meta: { requiresAuth: true, title: '新建扫描' } },
      { path: 'scans/:id', component: () => import('@/views/ScanDetailView.vue'), meta: { requiresAuth: true, title: '扫描详情' } },
      { path: 'vulns', component: () => import('@/views/VulnsView.vue'), meta: { requiresAuth: true, title: '漏洞' } },
      { path: 'reports', component: () => import('@/views/ReportsView.vue'), meta: { requiresAuth: true, title: '报告' } },
      { path: 'monitor', component: () => import('@/views/MonitorView.vue'), meta: { requiresAuth: true, permission: 'system:user:manage', title: '运行状态' } },
      { path: 'admin/logs', component: () => import('@/views/LogsView.vue'), meta: { requiresAuth: true, permission: 'log:list', title: '操作日志' } },
      { path: 'settings', component: () => import('@/views/SettingsView.vue'), meta: { requiresAuth: true, title: '设置' } },
      { path: 'settings/ai', component: () => import('@/views/AiSettingsView.vue'), meta: { requiresAuth: true, title: 'AI 设置' } },
      { path: 'settings/account', component: () => import('@/views/AccountView.vue'), meta: { requiresAuth: true, title: '账户' } },
      { path: 'settings/access', component: () => import('@/views/AccessView.vue'), meta: { requiresAuth: true, permission: 'user:list', title: '访问管理' } }
    ]
  },

  // The old 7.0 navigation is retired. Keep redirects so existing URLs do not 404.
  { path: '/dashboard', redirect: '/' },
  { path: '/ai-pentest', redirect: '/ai-scan' },
  { path: '/research', redirect: '/findings' },
  { path: '/user-center', redirect: '/settings/account' },
  { path: '/report-templates', redirect: '/reports' },
  { path: '/queue', redirect: '/settings' },
  { path: '/strategy', redirect: '/settings' },
  { path: '/session-manager', redirect: '/settings' },
  { path: '/ai-settings', redirect: '/settings/ai' },
  { path: '/admin/:pathMatch(.*)*', redirect: '/settings' },

  { path: '/:pathMatch(.*)*', component: () => import('@/views/NotFound.vue'), meta: { title: '页面不存在' } }
]

const router = createRouter({
  history: createWebHistory(),
  routes,
  scrollBehavior: () => ({ top: 0 })
})

let bootstrapTried = false

router.beforeEach(async (to) => {
  let token = getAccessToken()
  if (!token && !bootstrapTried) {
    bootstrapTried = true
    await bootstrapSession()
    token = getAccessToken()
    if (token) {
      const store = useUserStore()
      store.username = getUsername()
      store.permissions = getPermissions()
      store.permissionsFetchedAt = getPermissionsFetchedAt()
    }
  }

  if (to.meta.requiresAuth === true && !token) {
    return { path: '/welcome' }
  }
  if (to.path === '/login' && token) {
    return { path: '/' }
  }
  if (token && sessionStorage.getItem('must_change_password') === '1' && to.path !== '/settings/account') {
    ElMessage.warning('请先修改密码')
    return { path: '/settings/account' }
  }
  if (to.meta.permission) {
    const store = useUserStore()
    await store.refreshPermissionsIfNeeded()
    if (!store.hasPermission(to.meta.permission)) {
      ElMessage.error('没有权限访问该页面')
      return { path: '/' }
    }
  }
  return true
})

router.afterEach((to) => {
  const title = to.meta?.title || ''
  document.title = title ? `${title} · AIAS` : 'AIAS'
})

export default router
