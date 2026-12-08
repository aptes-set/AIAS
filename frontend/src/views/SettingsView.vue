<template>
  <section>
    <header class="page-head">
      <div class="page-head__main">
        <p class="page-kicker">工作区</p>
        <h1 class="page-title">设置</h1>
        <p class="page-sub">外观、账户和当前运行环境。</p>
      </div>
    </header>

    <div class="settings-layout">
      <section class="surface surface-pad">
        <h2 class="section-title">外观</h2>
        <p class="section-sub">默认跟随系统。暗色使用石墨层级，不使用纯黑霓虹。</p>
        <el-radio-group v-model="themeChoice" class="theme-choices" @change="changeTheme">
          <el-radio-button value="light">浅色</el-radio-button>
          <el-radio-button value="dark">深色</el-radio-button>
          <el-radio-button value="system">跟随系统</el-radio-button>
        </el-radio-group>
      </section>

      <section class="surface surface-pad">
        <h2 class="section-title">账户</h2>
        <dl class="fact-list">
          <div><dt>用户名</dt><dd>{{ userStore.username || '—' }}</dd></div>
          <div><dt>权限数</dt><dd>{{ userStore.permissions.length }}</dd></div>
        </dl>
        <div class="row" style="margin-top: 18px">
          <el-button @click="$router.push('/settings/account')">修改密码</el-button>
          <el-button v-if="userStore.hasPermission('user:list')" @click="$router.push('/settings/access')">访问管理</el-button>
          <el-button text type="danger" @click="logout">退出登录</el-button>
        </div>
      </section>

      <section class="surface surface-pad">
        <h2 class="section-title">任务运行时</h2>
        <p class="section-sub">AIAS 8.0 使用 backend TaskRuntime 作为唯一状态源。</p>
        <dl class="fact-list">
          <div><dt>API</dt><dd class="mono">/api/v1/tasks</dd></div>
          <div><dt>事件</dt><dd class="mono">/api/v1/tasks/:id/events</dd></div>
          <div><dt>状态</dt><dd>UUID · waiting_* · finalizing</dd></div>
        </dl>
      </section>

      <section class="surface surface-pad">
        <h2 class="section-title">关于</h2>
        <dl class="fact-list">
          <div><dt>版本</dt><dd>AIAS 8.0</dd></div>
          <div><dt>界面</dt><dd>Apple-inspired · light-first</dd></div>
          <div><dt>运行模式</dt><dd>本地 / Docker</dd></div>
        </dl>
      </section>
    </div>
  </section>
</template>

<script setup>
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { useUserStore } from '@/store/user'
import { applyTheme } from '@/utils/theme'

const router = useRouter()
const userStore = useUserStore()
const themeChoice = ref(localStorage.getItem('aias-theme') || 'system')

function changeTheme(value) {
  if (value === 'system') {
    const system = window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
    applyTheme(system)
    localStorage.removeItem('aias-theme')
    return
  }
  applyTheme(value)
}

function logout() {
  userStore.logout()
  router.push('/welcome')
}
</script>

<style scoped>
.settings-layout {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}
.settings-layout > .surface:first-child {
  grid-column: 1 / -1;
}
.theme-choices {
  margin-top: 16px;
}
.fact-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin: 16px 0 0;
}
.fact-list > div {
  display: flex;
  justify-content: space-between;
  gap: 12px;
}
.fact-list dt {
  color: var(--text-3);
  font-size: 12px;
}
.fact-list dd {
  margin: 0;
  color: var(--text);
  font-size: 12px;
  text-align: right;
}
@media (max-width: 800px) {
  .settings-layout { grid-template-columns: 1fr; }
}
</style>
