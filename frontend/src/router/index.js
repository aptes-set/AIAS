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

// Layout is the only eager shell; every view is lazy so Landing/Login do not
// pay for Element Plus + ECharts + the whole console bundle.
import Layout from '@/views/Layout.vue'

const routes = [
    { path: '/welcome', component: () => import('@/views/Landing.vue'), meta: { requiresAuth: false, title: '欢迎' } },
    { path: '/login', component: () => import('@/views/LoginView.vue'), meta: { requiresAuth: false, title: '登录' } },
    { path: '/register', component: () => import('@/views/RegisterView.vue'), meta: { requiresAuth: false, title: '注册' } },
    {
        path: '/',
        component: Layout,
        redirect: '/dashboard',
        children: [
            // ===== 简版（默认可见）=====
            { path: 'dashboard', component: () => import('@/views/DashboardView.vue'), meta: { requiresAuth: true, title: '总览' } },
            { path: 'tasks', component: () => import('@/views/ScanTask.vue'), meta: { requiresAuth: true, title: '扫描任务' } },
            { path: 'findings', component: () => import('@/views/Finding.vue'), meta: { requiresAuth: true, title: '漏洞' } },
            { path: 'ai-pentest', component: () => import('@/views/AiPentest.vue'), meta: { requiresAuth: true, title: 'AI 渗透' } },
            { path: 'approvals', component: () => import('@/views/ApprovalCenter.vue'), meta: { requiresAuth: true, permission: 'approval:list', title: '待审批' } },
            { path: 'research', component: () => import('@/views/ResearchConsole.vue'), meta: { requiresAuth: true, title: '漏洞研究' } },
            { path: 'reports', component: () => import('@/views/ReportView.vue'), meta: { requiresAuth: true, title: '报告' } },
            { path: 'user-center', component: () => import('@/views/UserCenter.vue'), meta: { requiresAuth: true, title: '个人中心' } },

            // ===== 专家版（requiresExpert=true）=====
            { path: 'assets', component: () => import('@/views/AssetManagement.vue'), meta: { requiresAuth: true, requiresExpert: true, title: '资产' } },
            { path: 'report-templates', component: () => import('@/views/ReportTemplates.vue'), meta: { requiresAuth: true, requiresExpert: true, permission: 'report:template', title: '报告模板' } },
            { path: 'ai-settings', component: () => import('@/views/AiSettings.vue'), meta: { requiresAuth: true, title: 'AI 设置' } },
            { path: 'session-manager', component: () => import('@/views/SessionManager.vue'), meta: { requiresAuth: true, requiresExpert: true, title: '会话管理' } },
            { path: 'monitor', component: () => import('@/views/SystemMonitor.vue'), meta: { requiresAuth: true, requiresExpert: true, permission: 'system:user:manage', title: '系统监控' } },
            { path: 'queue', component: () => import('@/views/QueueMonitor.vue'), meta: { requiresAuth: true, requiresExpert: true, permission: 'system:user:manage', title: '队列监控' } },
            { path: 'strategy', component: () => import('@/views/ExpertStrategy.vue'), meta: { requiresAuth: true, requiresExpert: true, title: '专家策略' } },

            // ===== 管理员 =====
            { path: 'admin/users', component: () => import('@/views/admin/AdminUsers.vue'), meta: { requiresAuth: true, permission: 'user:list', title: '用户管理' } },
            { path: 'admin/roles', component: () => import('@/views/admin/AdminRoles.vue'), meta: { requiresAuth: true, permission: 'role:list', title: '角色管理' } },
            { path: 'admin/permissions', component: () => import('@/views/admin/AdminPermissions.vue'), meta: { requiresAuth: true, permission: 'permission:list', title: '权限管理' } },
            { path: 'admin/logs', component: () => import('@/views/admin/AdminLogs.vue'), meta: { requiresAuth: true, permission: 'log:list', title: '操作日志' } }
        ]
    },
    { path: '/:pathMatch(.*)*', component: () => import('@/views/NotFound.vue'), meta: { requiresAuth: false, title: '页面不存在' } }
]

const router = createRouter({
    history: createWebHistory(),
    routes,
    scrollBehavior: () => ({ top: 0 })
})

let bootstrapTried = false

router.beforeEach(async (to, from, next) => {
    // 新窗口/浏览器重启：用 refresh token 静默恢复登录（记住我 = 7 天）
    let token = getAccessToken()
    if (!token && !bootstrapTried) {
        bootstrapTried = true
        await bootstrapSession()
        token = getAccessToken()
        if (token) {
            // 静默刷新发生在 Pinia 初始化之前，这里把用户名/权限灌回 store
            const store = useUserStore()
            store.username = getUsername()
            store.permissions = getPermissions()
            store.permissionsFetchedAt = getPermissionsFetchedAt()
        }
    }
    const viewMode = localStorage.getItem('view_mode') || 'simple'

    if (to.meta.requiresAuth === true && !token) {
        next('/welcome')
        return
    }
    if ((to.path === '/login' || to.path === '/welcome') && token) {
        next('/dashboard')
        return
    }
    if (token && sessionStorage.getItem('must_change_password') === '1' && to.path !== '/user-center') {
        ElMessage.warning('首次登录（或密码被重置），请先修改密码')
        next('/user-center')
        return
    }
    if (to.meta.requiresExpert && viewMode !== 'expert') {
        ElMessage.warning('该页面仅在专家视图下可用')
        next('/dashboard')
        return
    }
    if (to.meta.permission) {
        const userStore = useUserStore()
        await userStore.refreshPermissionsIfNeeded()
        if (!userStore.hasPermission(to.meta.permission)) {
            ElMessage.error('没有权限访问该页面')
            next('/dashboard')
            return
        }
    }
    next()
})

router.afterEach((to) => {
    const title = to.meta && to.meta.title ? to.meta.title : ''
    document.title = title ? `${title} · Sentinel-X` : 'Sentinel-X'
})

export default router
