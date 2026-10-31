<template>
  <el-container class="layout sx-console" :class="{ 'is-collapsed': collapsed }">
    <el-aside :width="asideWidth" class="sx-aside" aria-label="侧边导航">
      <div class="sx-brand">
        <span class="sx-brand__mark" aria-hidden="true">AI</span>
        <span v-if="!collapsed" class="sx-brand__text">
          <strong>AIAS</strong>
          <small>安全运营中心</small>
        </span>
      </div>

      <el-scrollbar class="sx-nav">
        <el-menu
          :default-active="route.path"
          :collapse="collapsed"
          :collapse-transition="false"
          class="sx-menu"
          aria-label="主导航菜单"
          router
        >
          <template v-for="group in menuGroups" :key="group.key">
            <li v-if="!collapsed" class="sx-menu__group" role="presentation">
              {{ group.title }}
            </li>
            <el-menu-item
              v-for="item in group.items"
              :key="item.path"
              :index="item.path"
            >
              <el-icon><component :is="item.icon" /></el-icon>
              <template #title>{{ item.label }}</template>
            </el-menu-item>
          </template>
        </el-menu>
      </el-scrollbar>

      <div class="sx-aside__foot">
        <span v-if="!collapsed" class="sx-aside__version">v7.0 · SOC</span>
        <span v-else class="sx-aside__version-dot" title="AIAS v7.0" aria-hidden="true"></span>
      </div>
    </el-aside>

    <el-container class="sx-main">
      <el-header class="sx-topbar" height="56px">
        <div class="sx-topbar__left">
          <button
            v-if="!isNarrow"
            type="button"
            class="sx-icon-btn sx-topbar__toggle"
            :aria-label="collapsed ? '展开侧边栏' : '收起侧边栏'"
            :aria-expanded="!collapsed"
            :title="collapsed ? '展开侧边栏' : '收起侧边栏'"
            @click="toggleSidebar"
          >
            <el-icon :size="16"><Expand v-if="collapsed" /><Fold v-else /></el-icon>
          </button>

          <el-breadcrumb class="sx-crumb" separator="/" aria-label="面包屑导航">
            <el-breadcrumb-item :to="{ path: '/dashboard' }">AIAS</el-breadcrumb-item>
            <el-breadcrumb-item>{{ crumb.group }}</el-breadcrumb-item>
            <el-breadcrumb-item>
              <span class="sx-crumb__current">{{ crumb.title }}</span>
            </el-breadcrumb-item>
          </el-breadcrumb>
        </div>

        <div class="sx-topbar__right">
          <span
            class="sx-env"
            :class="isProd ? 'is-prod' : 'is-dev'"
            :title="`当前运行环境：${envLabel}`"
          >
            <i class="sx-env__dot" aria-hidden="true"></i>{{ envLabel }}
          </span>

          <button
            type="button"
            class="sx-viewmode"
            :aria-label="`切换视图模式，当前为${viewModeText}`"
            :title="`点击切换为${userStore.viewMode === 'expert' ? '简版' : '专家'}视图`"
            @click="toggleViewMode"
          >
            {{ viewModeText }}
          </button>

          <el-button
            class="sx-home-btn"
            link
            aria-label="返回门户首页"
            title="返回门户首页"
            @click="router.push('/welcome')"
          >
            <el-icon :size="16"><HomeFilled /></el-icon>
          </el-button>

          <el-dropdown trigger="click" @command="handleCommand">
            <button type="button" class="sx-user" aria-label="打开用户菜单">
              <span class="sx-user__avatar" aria-hidden="true">{{ avatarChar }}</span>
              <span class="sx-user__meta">
                <strong>{{ userStore.username || '管理员' }}</strong>
                <small>{{ userStore.viewMode === 'expert' ? '安全专家' : '普通用户' }}</small>
              </span>
              <el-icon class="sx-user__caret" :size="12" aria-hidden="true"><ArrowDown /></el-icon>
            </button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="profile">个人中心</el-dropdown-item>
                <el-dropdown-item command="toggle-view">
                  {{ userStore.viewMode === 'expert' ? '切换到简版视图' : '切换到专家视图' }}
                </el-dropdown-item>
                <el-dropdown-item command="logout" divided>退出登录</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </el-header>

      <el-main class="sx-content">
        <router-view v-slot="{ Component }">
          <transition name="page-fade" mode="out-in">
            <component :is="Component" />
          </transition>
        </router-view>
      </el-main>
    </el-container>
  </el-container>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import {
  Aim,
  ArrowDown,
  Box,
  Connection,
  Document,
  Expand,
  Files,
  Fold,
  Histogram,
  HomeFilled,
  Key,
  Lock,
  MagicStick,
  Odometer,
  Timer,
  Operation,
  Setting,
  Tickets,
  User,
  UserFilled,
  Warning
} from '@element-plus/icons-vue'
import { useUserStore } from '@/store/user'
import '@/styles/dashboard.css'
import '@/styles/aias-console.css'

const SIDEBAR_STORAGE_KEY = 'sx_sidebar_collapsed'
const NARROW_BREAKPOINT = 1200

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()

const ROUTE_CRUMBS = {
  '/dashboard': { group: '安全运营', title: '工作台' },
  '/tasks': { group: '安全运营', title: '扫描任务' },
  '/findings': { group: '安全运营', title: 'Finding 管理' },
  '/ai-pentest': { group: '安全运营', title: 'AI 一键测试' },
  '/research': { group: '安全运营', title: '漏洞研究台' },
  '/reports': { group: '安全运营', title: '扫描报告' },
  '/assets': { group: '专家工具', title: '资产管理' },
  '/report-templates': { group: '专家工具', title: '报告模板' },
  '/ai-settings': { group: '专家工具', title: 'AI 设置' },
  '/session-manager': { group: '专家工具', title: '会话管理' },
  '/monitor': { group: '专家工具', title: '系统监控' },
  '/user-center': { group: '账户', title: '用户中心' },
  '/admin/users': { group: '管理', title: '用户管理' },
  '/admin/roles': { group: '管理', title: '角色管理' },
  '/admin/permissions': { group: '管理', title: '权限管理' },
  '/admin/logs': { group: '管理', title: '日志审计' }
}

const userCollapsed = ref(sessionStorage.getItem(SIDEBAR_STORAGE_KEY) === '1')
const viewportWidth = ref(window.innerWidth)

const isNarrow = computed(() => viewportWidth.value < NARROW_BREAKPOINT)
const collapsed = computed(() => isNarrow.value || userCollapsed.value)
const asideWidth = computed(() => (collapsed.value ? '64px' : '236px'))
const crumb = computed(() => ROUTE_CRUMBS[route.path] || { group: '安全运营', title: '工作台' })
const isProd = import.meta.env.PROD
const envLabel = isProd ? '生产环境' : '开发环境'
const viewModeText = computed(() => (userStore.viewMode === 'expert' ? '专家视图' : '简版视图'))
const avatarChar = computed(() => {
  const name = (userStore.username || 'A').trim()
  return name.slice(0, 1).toUpperCase()
})

const menuGroups = computed(() => {
  const groups = [
    {
      key: 'ops',
      title: '安全运营',
      items: [
        { path: '/dashboard', label: '工作台', icon: Odometer },
        { path: '/tasks', label: '扫描任务', icon: Aim },
        { path: '/findings', label: 'Finding 管理', icon: Warning },
        { path: '/ai-pentest', label: 'AI 一键测试', icon: MagicStick },
        { path: '/research', label: '漏洞研究台', icon: MagicStick },
        { path: '/ai-settings', label: 'AI 模型', icon: Setting },
        { path: '/reports', label: '扫描报告', icon: Document }
      ]
    }
  ]

  if (userStore.viewMode === 'expert') {
    const items = [{ path: '/assets', label: '资产管理', icon: Box }]
    if (userStore.hasPermission('report:template')) {
      items.push({ path: '/report-templates', label: '报告模板', icon: Files })
    }
    items.push(
      { path: '/session-manager', label: '会话管理', icon: Connection },
      { path: '/monitor', label: '系统监控', icon: Histogram },
      { path: '/queue', label: '队列监控', icon: Timer },
      { path: '/strategy', label: '专家策略', icon: Operation }
    )
    groups.push({ key: 'expert', title: '专家工具', items })
  }

  groups.push({
    key: 'account',
    title: '账户',
    items: [{ path: '/user-center', label: '用户中心', icon: User }]
  })

  const adminItems = []
  if (userStore.hasPermission('user:list')) {
    adminItems.push({ path: '/admin/users', label: '用户管理', icon: UserFilled })
  }
  if (userStore.hasPermission('role:list')) {
    adminItems.push({ path: '/admin/roles', label: '角色管理', icon: Key })
  }
  if (userStore.hasPermission('permission:list')) {
    adminItems.push({ path: '/admin/permissions', label: '权限管理', icon: Lock })
  }
  if (userStore.hasPermission('log:list')) {
    adminItems.push({ path: '/admin/logs', label: '日志审计', icon: Tickets })
  }
  if (adminItems.length) {
    groups.push({ key: 'admin', title: '管理', items: adminItems })
  }

  return groups
})

function toggleSidebar() {
  if (isNarrow.value) return
  userCollapsed.value = !userCollapsed.value
  sessionStorage.setItem(SIDEBAR_STORAGE_KEY, userCollapsed.value ? '1' : '0')
}

function toggleViewMode() {
  userStore.toggleViewMode()
  ElMessage.success(`已切换到${userStore.viewMode === 'expert' ? '专家' : '简版'}视图`)
}

function handleCommand(command) {
  if (command === 'toggle-view') {
    toggleViewMode()
    return
  }
  if (command === 'profile') {
    router.push('/user-center')
  } else if (command === 'logout') {
    userStore.logout()
    ElMessage.success('已退出登录')
    router.push('/welcome')
  }
}

function handleResize() {
  viewportWidth.value = window.innerWidth
}

onMounted(() => {
  window.addEventListener('resize', handleResize, { passive: true })
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', handleResize)
})
</script>

<style scoped>
.layout.sx-console {
  height: 100vh;
  overflow: hidden;
  background: var(--sx-page);
}

/* ---------- 侧边栏 ---------- */
.sx-aside {
  display: flex;
  flex-direction: column;
  min-width: 0;
  overflow: hidden;
  background: #0b111c;
  border-right: 1px solid var(--sx-line);
  transition: width 0.16s ease;
}

.sx-brand {
  display: flex;
  flex: none;
  align-items: center;
  gap: 10px;
  height: 56px;
  padding: 0 15px;
  border-bottom: 1px solid var(--sx-line);
  overflow: hidden;
}

.sx-brand__mark {
  display: grid;
  flex: none;
  place-items: center;
  width: 30px;
  height: 30px;
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 0.02em;
  color: #fff;
  background: var(--sx-primary);
  border-radius: 8px;
}

.sx-brand__text {
  display: flex;
  flex-direction: column;
  min-width: 0;
  line-height: 1.2;
  white-space: nowrap;
}

.sx-brand__text strong {
  font-size: 14px;
  font-weight: 600;
  color: var(--sx-ink);
}

.sx-brand__text small {
  margin-top: 2px;
  font-size: 11px;
  color: var(--sx-ink-3);
}

.is-collapsed .sx-brand {
  justify-content: center;
  padding: 0;
}

.sx-nav {
  flex: 1;
  min-height: 0;
}

.sx-nav :deep(.el-scrollbar__view) {
  padding: 4px 0 10px;
}

.sx-nav :deep(.el-scrollbar__wrap) {
  overflow-x: hidden;
}

.sx-menu {
  --el-menu-bg-color: transparent;
  --el-menu-text-color: var(--sx-ink-2);
  --el-menu-active-color: var(--sx-ink);
  --el-menu-hover-bg-color: rgba(148, 163, 184, 0.06);
  border-right: none;
}

.sx-menu__group {
  padding: 14px 14px 6px;
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.08em;
  color: var(--sx-ink-3);
  list-style: none;
  white-space: nowrap;
}

.sx-menu :deep(.el-menu-item) {
  height: 38px;
  margin: 2px 8px;
  border-radius: 8px;
  font-size: 13px;
  line-height: 38px;
  transition: background-color 0.15s ease, color 0.15s ease;
}

/* 收起状态由 Element Plus 控制内边距，避免内容溢出 */
.sx-menu:not(.el-menu--collapse) :deep(.el-menu-item) {
  padding-left: 12px !important;
}

.sx-menu.el-menu--collapse :deep(.el-menu-item) {
  justify-content: center;
  margin: 2px 8px;
  padding: 0 !important;
}

.sx-menu.el-menu--collapse :deep(.el-menu-item .el-icon) {
  margin-right: 0;
}

.sx-menu :deep(.el-menu-item .el-icon) {
  width: 16px;
  margin-right: 10px;
  font-size: 16px;
}

.sx-menu :deep(.el-menu-item::before),
.sx-menu :deep(.el-menu-item::after) {
  content: none !important;
  display: none !important;
}

.sx-menu :deep(.el-menu-item:hover) {
  color: var(--sx-ink);
  background: rgba(148, 163, 184, 0.06) !important;
}

.sx-menu :deep(.el-menu-item.is-active) {
  color: var(--sx-ink) !important;
  background: var(--sx-primary-soft) !important;
}

.sx-menu :deep(.el-menu-item.is-active .el-icon) {
  color: var(--sx-primary);
}

.sx-aside__foot {
  display: flex;
  flex: none;
  align-items: center;
  justify-content: center;
  height: 38px;
  border-top: 1px solid var(--sx-line);
}

.sx-aside__version {
  font-size: 11px;
  color: var(--sx-ink-3);
  white-space: nowrap;
}

.sx-aside__version-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--sx-success);
}

/* ---------- 顶栏 ---------- */
.sx-main {
  min-width: 0;
  background: var(--sx-page);
}

.sx-topbar {
  display: flex;
  flex: none;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 0 18px 0 12px;
  background: rgba(10, 15, 24, 0.92);
  border-bottom: 1px solid var(--sx-line);
}

.sx-topbar__left,
.sx-topbar__right {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.sx-icon-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 30px;
  height: 30px;
  padding: 0;
  color: var(--sx-ink-2);
  background: transparent;
  border: 1px solid transparent;
  border-radius: 6px;
  cursor: pointer;
  transition: color 0.15s ease, background-color 0.15s ease;
}

.sx-icon-btn:hover {
  color: var(--sx-ink);
  background: rgba(148, 163, 184, 0.08);
}

.sx-icon-btn:focus-visible {
  outline: 2px solid var(--sx-primary);
  outline-offset: 1px;
}

.sx-crumb {
  min-width: 0;
}

.sx-crumb :deep(.el-breadcrumb__inner) {
  font-size: 12px;
  font-weight: 400;
  color: var(--sx-ink-3);
}

.sx-crumb :deep(.el-breadcrumb__inner.is-link:hover) {
  color: var(--sx-ink-2);
}

.sx-crumb :deep(.el-breadcrumb__separator) {
  color: var(--sx-line-strong);
  margin: 0 7px;
}

.sx-crumb :deep(.el-breadcrumb__item:last-child .el-breadcrumb__inner) {
  color: var(--sx-ink);
}

.sx-crumb__current {
  font-weight: 500;
}

.sx-env {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 22px;
  padding: 0 8px;
  font-size: 11px;
  line-height: 1;
  color: var(--sx-ink-2);
  background: rgba(148, 163, 184, 0.08);
  border: 1px solid var(--sx-line);
  border-radius: 999px;
  white-space: nowrap;
}

.sx-env__dot {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: var(--sx-ink-3);
}

.sx-env.is-prod .sx-env__dot {
  background: var(--sx-success);
}

.sx-env.is-dev .sx-env__dot {
  background: var(--sx-warning);
}

.sx-viewmode {
  height: 24px;
  padding: 0 9px;
  font: inherit;
  font-size: 11px;
  color: var(--sx-primary);
  background: var(--sx-primary-soft);
  border: 1px solid rgba(79, 140, 247, 0.28);
  border-radius: 999px;
  cursor: pointer;
  white-space: nowrap;
  transition: background-color 0.15s ease, border-color 0.15s ease;
}

.sx-viewmode:hover {
  background: rgba(79, 140, 247, 0.18);
  border-color: rgba(79, 140, 247, 0.45);
}

.sx-viewmode:focus-visible {
  outline: 2px solid var(--sx-primary);
  outline-offset: 2px;
}

.sx-home-btn {
  color: var(--sx-ink-2) !important;
}

.sx-home-btn:hover {
  color: var(--sx-ink) !important;
}

.sx-user {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  height: 36px;
  padding: 0 8px;
  font: inherit;
  color: var(--sx-ink);
  background: transparent;
  border: 1px solid transparent;
  border-radius: 8px;
  cursor: pointer;
  transition: background-color 0.15s ease;
}

.sx-user:hover {
  background: rgba(148, 163, 184, 0.08);
}

.sx-user:focus-visible {
  outline: 2px solid var(--sx-primary);
  outline-offset: 1px;
}

.sx-user__avatar {
  display: grid;
  flex: none;
  place-items: center;
  width: 26px;
  height: 26px;
  font-size: 12px;
  font-weight: 600;
  color: var(--sx-primary);
  background: var(--sx-primary-soft);
  border-radius: 50%;
}

.sx-user__meta {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  line-height: 1.2;
}

.sx-user__meta strong {
  font-size: 12px;
  font-weight: 500;
}

.sx-user__meta small {
  margin-top: 1px;
  font-size: 11px;
  color: var(--sx-ink-3);
}

.sx-user__caret {
  color: var(--sx-ink-3);
}

/* ---------- 内容区 ---------- */
.sx-content {
  padding: 20px 24px 28px;
  overflow-y: auto;
  background: transparent;
}

/* ---------- 响应式 ---------- */
@media (max-width: 1199px) {
  .sx-topbar {
    padding-left: 16px;
  }
}

@media (max-width: 1023px) {
  .sx-crumb :deep(.el-breadcrumb__item:nth-child(2)) {
    display: none;
  }

  .sx-user__meta {
    display: none;
  }
}

@media (max-width: 767px) {
  .sx-content {
    padding: 12px;
  }

  .sx-env {
    display: none;
  }

  .sx-viewmode {
    display: none;
  }

  .sx-brand {
    padding: 0 10px;
  }
}
</style>
