<template>
  <CursorGlow />
  <router-view v-slot="{ Component }">
    <transition name="page-fade" mode="out-in">
      <component :is="Component" />
    </transition>
  </router-view>
</template>

<script setup>
import { onMounted, onBeforeUnmount } from 'vue'
import { useUserStore } from '@/store/user'
import CursorGlow from '@/components/CursorGlow.vue'

const userStore = useUserStore()

function handleFocus() {
  if (sessionStorage.getItem('access_token')) {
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
