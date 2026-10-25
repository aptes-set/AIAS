<template>
  <el-container class="layout">
    <!-- 侧边栏 -->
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
        <el-menu-item index="/dashboard">工作台</el-menu-item>
        <el-menu-item index="/assets">资产管理</el-menu-item>
        <el-menu-item index="/tasks">扫描任务</el-menu-item>
        <el-menu-item index="/crawler">安全爬虫</el-menu-item>
        <el-menu-item index="/vulns">漏洞管理</el-menu-item>
        <el-menu-item index="/findings">Finding 管理</el-menu-item>
        <el-menu-item index="/reports">扫描报告</el-menu-item>
        <el-menu-item v-if="userStore.hasPermission('report:template')" index="/report-templates">报告模板</el-menu-item>
        <el-menu-item index="/ai">AI助手</el-menu-item>
        <el-menu-item index="/ai-pentest">AI 一键测试</el-menu-item>
        <el-menu-item index="/ai-settings">AI 设置</el-menu-item>
        <el-menu-item index="/session-manager">会话管理</el-menu-item>
        <el-menu-item index="/monitor">系统监控</el-menu-item>
        <el-menu-item index="/user-center">用户中心</el-menu-item>

        <!-- 后台管理菜单，根据权限显示 -->
        <el-menu-item v-if="userStore.hasPermission('user:list')" index="/admin/users">用户管理</el-menu-item>
        <el-menu-item v-if="userStore.hasPermission('role:list')" index="/admin/roles">角色管理</el-menu-item>
        <el-menu-item v-if="userStore.hasPermission('permission:list')" index="/admin/permissions">权限管理</el-menu-item>
        <el-menu-item v-if="userStore.hasPermission('log:list')" index="/admin/logs">日志审计</el-menu-item>
      </el-menu>
    </el-aside>

    <!-- 右侧主区域 -->
    <el-container>
      <!-- 顶部栏 -->
      <el-header class="header">
        <span class="header-title">安全运营平台</span>
        <div class="header-right">
          <el-button class="header-home-btn" link @click="$router.push('/welcome')" title="返回首页">
            <el-icon><HomeFilled /></el-icon>
          </el-button>
          <el-dropdown @command="handleCommand">
          <span class="user-dropdown">
            {{ userStore.username || '管理员' }} <el-icon><ArrowDown /></el-icon>
          </span>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="profile">个人中心</el-dropdown-item>
              <el-dropdown-item command="logout">退出登录</el-dropdown-item>
            </el-dropdown-menu>
          </template>
          </el-dropdown>
        </div>
      </el-header>

      <!-- 内容区 -->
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

function handleCommand(command) {
  if (command === 'profile') {
    router.push('/user-center')
  } else if (command === 'logout') {
    userStore.logout()
    localStorage.removeItem('access_token')
    localStorage.removeItem('refresh_token')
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
.logo { padding: 22px 20px; text-align: center; }
.logo h2 {
  margin: 0;
  font-size: 20px;
  letter-spacing: 1px;
  background: linear-gradient(90deg, #4f8cf7, #00d4ff);
  -webkit-background-clip: text;
  background-clip: text;
  color: transparent;
}
.logo h2::after {
  content: '';
  display: block;
  margin: 10px auto 0;
  width: 36px;
  height: 2px;
  border-radius: 2px;
  background: linear-gradient(90deg, #4f8cf7, #00d4ff);
  box-shadow: 0 0 8px rgba(79, 140, 247, 0.8);
}
.header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  border-bottom: 1px solid rgba(255, 255, 255, 0.08);
  background: rgba(13, 18, 32, 0.6);
  backdrop-filter: blur(10px);
}
.header-title { font-size: 18px; font-weight: bold; color: #e2e8f0; }
.header-right { display: flex; align-items: center; gap: 12px; }
.header-home-btn { color: #94a3b8 !important; font-size: 18px; }
.header-home-btn:hover { color: #00d4ff !important; }
.user-dropdown {
  cursor: pointer;
  display: flex;
  align-items: center;
  gap: 4px;
  color: #94a3b8;
  transition: color 0.2s ease;
}
.user-dropdown:hover { color: #4f8cf7; }
.content { background: #0b0f1a; }
</style>

<style>
/* 菜单项样式：el-menu 的行内背景色需要 !important 覆盖（全局，作用于所有 el-menu） */
.el-menu { border-right: none !important; }
.el-menu .el-menu-item {
  margin: 4px 10px;
  border-radius: 8px;
  transition: background-color 0.2s ease, color 0.2s ease;
}
.el-menu .el-menu-item:hover {
  background: rgba(255, 255, 255, 0.05) !important;
  color: #e2e8f0 !important;
}
.el-menu .el-menu-item.is-active {
  background: linear-gradient(90deg, rgba(79, 140, 247, 0.18), rgba(99, 102, 241, 0.06)) !important;
  color: #4f8cf7 !important;
}
.el-menu .el-menu-item.is-active::before {
  content: '';
  position: absolute;
  left: 0;
  top: 20%;
  height: 60%;
  width: 3px;
  border-radius: 3px;
  background: linear-gradient(180deg, #4f8cf7, #00d4ff);
  box-shadow: 0 0 8px rgba(79, 140, 247, 0.8);
}
</style>