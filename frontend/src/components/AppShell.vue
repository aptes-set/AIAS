<template>
  <div class="app-shell">
    <aside class="app-sidebar" aria-label="主导航">
      <router-link class="app-brand" to="/">
        <span class="app-brand__mark" aria-hidden="true">A</span>
        <span class="app-brand__name">AIAS</span>
        <span class="app-brand__sub">8.0</span>
      </router-link>

      <nav class="app-nav">
        <span class="app-nav__label">工作区</span>
        <router-link
          v-for="item in nav"
          :key="item.path"
          :to="item.path"
          class="app-nav__item"
          :class="{ 'is-active': isActive(item.path) }"
        >
          <el-icon><component :is="item.icon" /></el-icon>
          <span>{{ item.label }}</span>
        </router-link>
      </nav>

      <div class="app-sidebar__foot">
        <router-link class="app-nav__item" to="/settings" :class="{ 'is-active': isActive('/settings') }">
          <el-icon><Setting /></el-icon>
          <span>设置</span>
        </router-link>
        <div style="padding: 10px 10px 0">AIAS 8.0 · local</div>
      </div>
    </aside>

    <div class="app-main">
      <header class="app-topbar">
        <span class="app-topbar__title">{{ pageTitle }}</span>
        <span v-if="pageSub" class="app-topbar__crumb">{{ pageSub }}</span>
        <span class="app-topbar__spacer"></span>

        <button class="app-icon-btn" type="button" title="搜索与跳转 (⌘K)" @click="openPalette">
          <el-icon><Search /></el-icon>
        </button>
        <button class="app-icon-btn" type="button" :title="themeLabel" @click="toggleTheme">
          <el-icon><Sunny v-if="isDark" /><Moon v-else /></el-icon>
        </button>

        <el-dropdown trigger="click" @command="onUserCommand">
          <button class="app-user" type="button" aria-label="用户菜单">
            <span class="app-user__avatar">{{ avatarChar }}</span>
            <span class="small" style="color: var(--text)">{{ userStore.username || '未登录' }}</span>
            <el-icon class="small"><ArrowDown /></el-icon>
          </button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="settings">设置</el-dropdown-item>
              <el-dropdown-item divided command="logout">退出登录</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </header>

      <main class="app-content">
        <router-view />
      </main>
    </div>

    <el-dialog v-model="paletteOpen" title="跳转" width="520px" :show-close="false" class="command-palette">
      <el-input
        ref="paletteInput"
        v-model="paletteQuery"
        size="large"
        placeholder="输入页面或任务关键词"
        :prefix-icon="Search"
        @keyup.enter="goFirst"
      />
      <div class="palette-list">
        <button
          v-for="item in paletteItems"
          :key="item.path"
          type="button"
          class="palette-item"
          @click="go(item.path)"
        >
          <el-icon><component :is="item.icon" /></el-icon>
          <span>{{ item.label }}</span>
          <span class="small">{{ item.path }}</span>
        </button>
        <div v-if="!paletteItems.length" class="empty-state" style="min-height: 100px">
          <p class="empty-state__text">没有匹配项</p>
        </div>
      </div>
      <div class="small" style="margin-top: 10px">Esc 关闭 · Enter 打开第一个</div>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, nextTick, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  ArrowDown,
  Box,
  Document,
  Grid,
  Key,
  List,
  MagicStick,
  Moon,
  Search,
  Setting,
  Sunny,
  Warning
} from '@element-plus/icons-vue'
import { useUserStore } from '@/store/user'
import { applyTheme, getPreferredTheme } from '@/utils/theme'

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()

const nav = [
  { path: '/', label: '概览', icon: Grid },
  { path: '/tasks', label: '任务', icon: List },
  { path: '/ai-scan', label: 'AI 扫描', icon: MagicStick },
  { path: '/auth-lab', label: '登录适配', icon: Key },
  { path: '/assets', label: '资产', icon: Box },
  { path: '/findings', label: '发现', icon: Warning },
  { path: '/reports', label: '报告', icon: Document }
]

const paletteOpen = ref(false)
const paletteQuery = ref('')
const paletteInput = ref(null)
const theme = ref(getPreferredTheme())

const allDestinations = computed(() => [
  ...nav,
  { path: '/settings', label: '设置', icon: Setting }
])

const paletteItems = computed(() => {
  const q = paletteQuery.value.trim().toLowerCase()
  if (!q) return allDestinations.value
  return allDestinations.value.filter((item) =>
    `${item.label} ${item.path}`.toLowerCase().includes(q)
  )
})

const pageTitle = computed(() => route.meta.title || 'AIAS')
const pageSub = computed(() => route.meta.sub || '')
const isDark = computed(() => theme.value === 'dark')
const themeLabel = computed(() => (isDark.value ? '切换到浅色' : '切换到深色'))
const avatarChar = computed(() => (userStore.username || 'A').slice(0, 1).toUpperCase())

function isActive(path) {
  if (path === '/') return route.path === '/'
  return route.path === path || route.path.startsWith(`${path}/`)
}

function toggleTheme() {
  theme.value = applyTheme(isDark.value ? 'light' : 'dark')
}

function openPalette() {
  paletteOpen.value = true
  paletteQuery.value = ''
  nextTick(() => paletteInput.value?.focus?.())
}

function go(path) {
  paletteOpen.value = false
  router.push(path)
}

function goFirst() {
  if (paletteItems.value.length) go(paletteItems.value[0].path)
}

function onUserCommand(command) {
  if (command === 'settings') router.push('/settings')
  if (command === 'logout') {
    userStore.logout()
    router.push('/welcome')
  }
}
</script>

<style scoped>
.command-palette :deep(.el-dialog__header) {
  margin-right: 0;
}
.palette-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin-top: 12px;
  max-height: 320px;
  overflow: auto;
}
.palette-item {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  min-height: 42px;
  padding: 0 10px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: var(--text);
  font: inherit;
  text-align: left;
  cursor: pointer;
}
.palette-item:hover {
  background: var(--fill);
}
.palette-item .small {
  margin-left: auto;
}
</style>
