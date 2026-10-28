<template>
  <el-container class="layout">
    <el-aside width="220px" class="sidebar">
      <div class="logo">
        <h2>Sentinel-X</h2>
      </div>
      <el-menu
          :default-active="$route.path"
          router
          background-color="transparent"
          text-color="#94a3b8"
          active-text-color="#4f8cf7"
      >
        <!-- ===== 简版菜单 ===== -->
        <el-menu-item index="/dashboard">工作台</el-menu-item>
        <el-menu-item index="/tasks">扫描任务</el-menu-item>
        <el-menu-item index="/findings">Finding 管理</el-menu-item>
        <el-menu-item index="/ai-pentest">AI 一键测试</el-menu-item>
        <el-menu-item index="/reports">扫描报告</el-menu-item>

        <!-- ===== 专家版菜单 ===== -->
        <template v-if="userStore.viewMode === 'expert'">
          <div class="menu-group-title">专家</div>
          <el-menu-item index="/assets">资产管理</el-menu-item>
          <el-menu-item v-if="userStore.hasPermission('report:template')" index="/report-templates">报告模板</el-menu-item>
          <el-menu-item index="/ai-settings">AI 设置</el-menu-item>
          <el-menu-item index="/session-manager">会话管理</el-menu-item>
          <el-menu-item index="/monitor">系统监控</el-menu-item>
        </template>

        <!-- ===== 通用 ===== -->
        <el-menu-item index="/user-center">用户中心</el-menu-item>

        <!-- ===== 管理员菜单 ===== -->
        <template v-if="userStore.hasPermission('user:list') || userStore.hasPermission('role:list') || userStore.hasPermission('permission:list') || userStore.hasPermission('log:list')">
          <div class="menu-group-title">管理</div>
          <el-menu-item v-if="userStore.hasPermission('user:list')" index="/admin/users">用户管理</el-menu-item>
          <el-menu-item v-if="userStore.hasPermission('role:list')" index="/admin/roles">角色管理</el-menu-item>
          <el-menu-item v-if="userStore.hasPermission('permission:list')" index="/admin/permissions">权限管理</el-menu-item>
          <el-menu-item v-if="userStore.hasPermission('log:list')" index="/admin/logs">日志审计</el-menu-item>
        </template>
      </el-menu>
    </el-aside>

    <el-container>
      <el-header class="header">
        <span class="header-title">安全运营平台</span>
        <div class="header-right">
          <el-tag
              :type="userStore.viewMode === 'expert' ? 'warning' : 'info'"
              size="small"
              effect="plain"
              style="margin-right: 12px; cursor: pointer;"
              @click="toggleViewMode"
          >
            {{ userStore.viewMode === 'expert' ? '专家视图' : '简版视图' }}
          </el-tag>
          <el-button class="header-home-btn" link @click="$router.push('/welcome')" title="返回首页">
            <el-icon><HomeFilled /></el-icon>
          </el-button>
          <el-dropdown @command="handleCommand">
          <span class="user-dropdown">
            {{ userStore.username || '管理员' }} <el-icon><ArrowDown /></el-icon>
          </span>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="toggle-view">
                {{ userStore.viewMode === 'expert' ? '切换到简版视图' : '切换到专家视图' }}
              </el-dropdown-item>
              <el-dropdown-item command="profile" divided>个人中心</el-dropdown-item>
              <el-dropdown-item command="logout">退出登录</el-dropdown-item>
            </el-dropdown-menu>
          </template>
          </el-dropdown>
        </div>
      </el-header>

      <el-main class="content">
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
import { ArrowDown, HomeFilled } from '@element-plus/icons-vue'
import { useRouter } from 'vue-router'
import { useUserStore } from '@/store/user'
import { ElMessage } from 'element-plus'

const router = useRouter()
const userStore = useUserStore()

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
</script>

<style scoped>
.layout { height: 100vh; }
.sidebar {
  background: rgba(13, 18, 32, 0.85);
  backdrop-filter: blur(10px);
  border-right: 1px solid rgba(255, 255, 255, 0.08);
}
.menu-group-title {
  padding: 12px 20px 4px;
  font-size: 11px;
  color: #64748b;
  text-transform: uppercase;
  letter-spacing: 0.5px;
}
.logo { padding: 20px; text-align: center; }
.logo h2 { margin: 0; color: #4f8cf7; font-size: 20px; }
.header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  background: rgba(13, 18, 32, 0.6);
  backdrop-filter: blur(10px);
  border-bottom: 1px solid rgba(255, 255, 255, 0.08);
  padding: 0 20px;
}
.header-title { color: #e2e8f0; font-size: 14px; }
.header-right { display: flex; align-items: center; gap: 12px; }
.user-dropdown { color: #94a3b8; cursor: pointer; }
.content { padding: 20px; background: #0a0e17; }
.page-fade-enter-active, .page-fade-leave-active { transition: opacity 0.2s; }
.page-fade-enter-from, .page-fade-leave-to { opacity: 0; }
</style>