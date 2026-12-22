<template>
  <div class="welcome">
    <header class="welcome-nav">
      <router-link class="welcome-brand" to="/welcome">
        <span class="welcome-brand__mark">A</span>
        <span>AIAS</span>
      </router-link>
      <nav class="welcome-actions" aria-label="快捷入口">
        <router-link class="welcome-link" to="/ai-scan">新建扫描</router-link>
        <router-link class="welcome-link" to="/tasks">任务列表</router-link>
        <router-link v-if="!authed" class="welcome-cta" to="/login">登录</router-link>
        <router-link v-else class="welcome-cta" to="/">打开工作台</router-link>
      </nav>
    </header>

    <main class="welcome-main">
      <section class="welcome-entry surface surface-pad" data-test="welcome-entry">
        <h1>任务入口</h1>
        <p class="welcome-text">选择目标并创建扫描任务，或查看已有任务。</p>
        <div class="welcome-entry__actions">
          <router-link class="welcome-cta welcome-cta--large" to="/ai-scan">开始扫描</router-link>
          <router-link class="welcome-secondary" to="/tasks">全部任务</router-link>
          <router-link class="welcome-secondary" to="/reports">报告</router-link>
        </div>
      </section>

      <section class="welcome-recent surface surface-pad" data-test="welcome-recent">
        <div class="welcome-recent__head">
          <h2>最近任务</h2>
          <button v-if="authed" type="button" class="welcome-refresh" :disabled="loading" @click="loadRecent">
            {{ loading ? '加载中…' : '刷新' }}
          </button>
        </div>

        <p v-if="!authed" class="welcome-state" data-test="welcome-need-login">
          <router-link to="/login">登录</router-link>后查看最近任务。
        </p>
        <div v-else-if="loading && !loaded" class="welcome-skeleton" data-test="welcome-loading">
          <div v-for="i in 3" :key="i" class="welcome-skeleton__row"></div>
        </div>
        <div v-else-if="error" class="welcome-error" role="alert" data-test="welcome-error">
          <span>{{ error }}</span>
          <button type="button" class="welcome-refresh" @click="loadRecent">重试</button>
        </div>
        <p v-else-if="!recent.length" class="welcome-state" data-test="welcome-empty">
          还没有任务，<router-link to="/ai-scan">新建扫描</router-link>。
        </p>
        <ul v-else class="recent-list" data-test="welcome-list">
          <li v-for="task in recent" :key="task.taskId" class="recent-row">
            <router-link class="recent-row__main" :to="`/tasks/${task.taskId}`">
              <strong>{{ task.target || '未命名目标' }}</strong>
              <span class="mono">{{ shortId(task.taskId) }} · {{ task.mode || 'auto' }}</span>
            </router-link>
            <span class="recent-row__state" :class="`is-${stateKind(task.state)}`">{{ stateLabel(task.state) }}</span>
            <span class="recent-row__time">{{ relativeTime(task.updatedAt || task.createdAt) }}</span>
          </li>
        </ul>
      </section>
    </main>

    <footer class="welcome-footer">
      <span>AIAS</span>
      <span data-test="welcome-version">版本 v{{ appVersion }} · 构建 {{ buildDate }}</span>
    </footer>
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import pkg from '../../package.json'
import { listTasks } from '@/api/tasks'
import { getAccessToken } from '@/utils/auth'
import { normalizeTaskPage, relativeTime, stateKind, stateLabel } from '@/utils/taskState'

const appVersion = pkg?.version || 'dev'
const injectedBuildDate = typeof __AIAS_BUILD_DATE__ === 'string' ? __AIAS_BUILD_DATE__ : ''
const buildDate = injectedBuildDate || localDate()

const authed = ref(hasSession())
const recent = ref([])
const loading = ref(false)
const loaded = ref(false)
const error = ref('')

function hasSession() {
  try {
    return Boolean(getAccessToken())
  } catch {
    return false
  }
}

function localDate() {
  const now = new Date()
  const month = String(now.getMonth() + 1).padStart(2, '0')
  const day = String(now.getDate()).padStart(2, '0')
  return `${now.getFullYear()}-${month}-${day}`
}

function shortId(id) {
  return String(id || '').slice(0, 8)
}

async function loadRecent() {
  loading.value = true
  error.value = ''
  try {
    const res = await listTasks({ page: 1, size: 5 })
    recent.value = normalizeTaskPage(res?.data, { page: 1, size: 5 }).items
    loaded.value = true
  } catch (e) {
    recent.value = []
    error.value = e?.message || '最近任务加载失败'
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  if (authed.value) loadRecent()
})
</script>

<style scoped>
.welcome {
  min-height: 100vh;
  display: flex;
  flex-direction: column;
  background: var(--bg);
  color: var(--text);
}
.welcome-nav {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 20px;
  min-height: 56px;
  padding: 0 max(24px, calc((100vw - 960px) / 2));
  border-bottom: 1px solid var(--line);
  background: var(--surface);
}
.welcome-brand {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  color: var(--text);
  font-weight: 650;
}
.welcome-brand__mark {
  width: 26px;
  height: 26px;
  display: grid;
  place-items: center;
  border-radius: 8px;
  background: var(--blue);
  color: #fff;
  font-size: 11px;
  font-weight: 700;
}
.welcome-actions {
  display: flex;
  align-items: center;
  gap: 16px;
  flex-wrap: wrap;
}
.welcome-link {
  color: var(--text-2);
  font-size: 12.5px;
}
.welcome-link:hover {
  color: var(--text);
}
.welcome-cta {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 34px;
  padding: 0 14px;
  border-radius: 8px;
  background: var(--blue);
  color: #fff;
  font-size: 12.5px;
  font-weight: 550;
}
.welcome-cta:hover {
  background: var(--blue-hover);
  color: #fff;
}
.welcome-cta--large {
  min-height: 40px;
  padding: 0 18px;
}
.welcome-main {
  width: min(960px, 100%);
  margin: 0 auto;
  padding: 40px 24px 56px;
  display: flex;
  flex-direction: column;
  gap: 16px;
  flex: 1;
}
.welcome-entry h1 {
  margin: 0;
  font-size: 26px;
  font-weight: 700;
  letter-spacing: -0.03em;
}
.welcome-text {
  margin: 8px 0 18px;
  color: var(--text-2);
  font-size: 13px;
}
.welcome-entry__actions {
  display: flex;
  align-items: center;
  gap: 16px;
  flex-wrap: wrap;
}
.welcome-secondary {
  color: var(--text-2);
  font-size: 13px;
}
.welcome-secondary:hover {
  color: var(--text);
}
.welcome-recent__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
}
.welcome-recent h2 {
  margin: 0;
  font-size: 16px;
  font-weight: 650;
}
.welcome-refresh {
  padding: 3px 10px;
  border: 1px solid var(--line);
  border-radius: 6px;
  background: var(--surface-2);
  color: var(--text-2);
  font: inherit;
  font-size: 12px;
  cursor: pointer;
}
.welcome-state,
.welcome-error {
  margin: 0;
  padding: 14px 0;
  color: var(--text-2);
  font-size: 13px;
}
.welcome-error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  color: var(--red);
}
.welcome-skeleton {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.welcome-skeleton__row {
  height: 48px;
  border-radius: 8px;
  background: var(--fill);
  animation: pulse 1.4s ease-in-out infinite;
}
.recent-list {
  display: flex;
  flex-direction: column;
  margin: 0;
  padding: 0;
  list-style: none;
}
.recent-row {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 11px 0;
  border-top: 1px solid var(--line);
}
.recent-row__main {
  display: flex;
  flex: 1;
  min-width: 0;
  flex-direction: column;
  gap: 2px;
  color: var(--text);
}
.recent-row__main strong {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 13px;
  font-weight: 550;
}
.recent-row__main span {
  color: var(--text-3);
  font-size: 10.5px;
}
.recent-row__state {
  color: var(--text-2);
  font-size: 12px;
}
.recent-row__state.is-done { color: var(--green); }
.recent-row__state.is-failed { color: var(--red); }
.recent-row__state.is-running { color: var(--blue); }
.recent-row__state.is-waiting { color: var(--orange); }
.recent-row__time {
  flex: none;
  color: var(--text-3);
  font-size: 11.5px;
}
.welcome-footer {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  width: min(960px, 100%);
  margin: 0 auto;
  padding: 18px 24px 28px;
  border-top: 1px solid var(--line);
  color: var(--text-3);
  font-size: 11px;
}
@keyframes pulse {
  50% { opacity: 0.55; }
}
@media (max-width: 640px) {
  .recent-row {
    flex-wrap: wrap;
  }
  .recent-row__main {
    flex-basis: 100%;
  }
}
</style>
