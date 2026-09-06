<template>
  <router-view v-slot="{ Component }">
    <transition name="page-fade" mode="out-in">
      <component :is="Component" />
    </transition>
  </router-view>
</template>

<script setup>
// 权限同步兜底：管理员调整权限/禁用用户后，用户切回浏览器标签页（聚焦）
// 即触发一次权限刷新（带 5 分钟 TTL 节流），无需等待 TTL 自然过期或重新登录
import { onMounted, onBeforeUnmount } from 'vue'
import { useUserStore } from '@/store/user'

const userStore = useUserStore()

function handleFocus() {
  if (localStorage.getItem('access_token')) {
    userStore.refreshPermissionsIfNeeded()
  }
}

onMounted(() => {
  window.addEventListener('focus', handleFocus)
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') handleFocus()
  })
})

onBeforeUnmount(() => {
  window.removeEventListener('focus', handleFocus)
})
</script>

<style>
/* 路由过渡动画类 page-fade-* 定义在 src/styles/theme.css（全局） */
</style>
