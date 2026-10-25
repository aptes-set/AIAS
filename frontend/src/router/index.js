import { createRouter, createWebHistory } from 'vue-router'
import { ElMessage } from 'element-plus'
import { useUserStore } from '@/store/user'
import Layout from '@/views/Layout.vue'
import DashboardView from '@/views/DashboardView.vue'
import AssetManagement from '@/views/AssetManagement.vue'
import ScanTask from '@/views/ScanTask.vue'
import Vulnerability from '@/views/Vulnerability.vue'
import Finding from '@/views/Finding.vue'
import ReportView from '@/views/ReportView.vue'
import ReportTemplates from '@/views/ReportTemplates.vue'
import AiAssistant from '@/views/AiAssistant.vue'
import AiPentest from '@/views/AiPentest.vue'
import AiSettings from '@/views/AiSettings.vue'
import SessionManager from '@/views/SessionManager.vue'
import Crawler from '@/views/Crawler.vue'
import SystemMonitor from '@/views/SystemMonitor.vue'
import LoginView from '@/views/LoginView.vue'
import UserCenter from '@/views/UserCenter.vue'
import AdminUsers from '@/views/admin/AdminUsers.vue'
import AdminRoles from '@/views/admin/AdminRoles.vue'
import AdminPermissions from '@/views/admin/AdminPermissions.vue'
import AdminLogs from '@/views/admin/AdminLogs.vue'
import RegisterView from "@/views/RegisterView.vue";
import LandingView from "@/views/Landing.vue";

const routes = [
    { path: '/welcome', component: LandingView, meta: { requiresAuth: false } },
    { path: '/login', component: LoginView, meta: { requiresAuth: false } },
    { path: '/register', component: RegisterView, meta: { requiresAuth: false } },
    {
        path: '/',
        component: Layout,
        redirect: '/dashboard',
        children: [
            { path: 'dashboard', component: DashboardView, meta: { requiresAuth: true } },
            { path: 'assets', component: AssetManagement, meta: { requiresAuth: true } },
            { path: 'tasks', component: ScanTask, meta: { requiresAuth: true } },
            { path: 'vulns', component: Vulnerability, meta: { requiresAuth: true } },
            { path: 'findings', component: Finding, meta: { requiresAuth: true } },
            { path: 'reports', component: ReportView, meta: { requiresAuth: true } },
            { path: 'report-templates', component: ReportTemplates, meta: { requiresAuth: true } },
            { path: 'ai', component: AiAssistant, meta: { requiresAuth: true } },
            { path: 'ai-pentest', component: AiPentest, meta: { requiresAuth: true } },
            { path: 'ai-settings', component: AiSettings, meta: { requiresAuth: true } },
            { path: 'session-manager', component: SessionManager, meta: { requiresAuth: true } },
            { path: 'crawler', component: Crawler, meta: { requiresAuth: true } },
            { path: 'monitor', component: SystemMonitor, meta: { requiresAuth: true } },
            { path: 'user-center', component: UserCenter, meta: { requiresAuth: true } },
            { path: 'admin/users', component: AdminUsers, meta: { requiresAuth: true, permission: 'user:list' } },
            { path: 'admin/roles', component: AdminRoles, meta: { requiresAuth: true, permission: 'role:list' } },
            { path: 'admin/permissions', component: AdminPermissions, meta: { requiresAuth: true, permission: 'permission:list' } },
            { path: 'admin/logs', component: AdminLogs, meta: { requiresAuth: true, permission: 'log:list' } }
        ]
    }
]

const router = createRouter({
    history: createWebHistory(),
    routes
})

router.beforeEach(async (to, from, next) => {
    const token = localStorage.getItem('access_token')
    if (to.meta.requiresAuth === true && !token) {
        next('/welcome')
        return
    }
    if (to.path === '/login' && token) {
        next('/dashboard')
        return
    }
    // 首次登录/密码被重置：未修改密码前强制停留在用户中心改密
    if (token && localStorage.getItem('must_change_password') === '1' && to.path !== '/user-center') {
        ElMessage.warning('首次登录（或密码被重置），请先修改密码')
        next('/user-center')
        return
    }
    if (to.meta.permission) {
        // 权限缓存过期时自动向后端同步，保证管理员改权限后无需重新登录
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

export default router