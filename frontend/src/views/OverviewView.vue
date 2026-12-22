<template>
  <section>
    <header class="page-head">
      <div class="page-head__main">
        <p class="page-kicker">工作区</p>
        <h1 class="page-title">概览</h1>
      </div>
      <div class="page-head__actions">
        <el-button :icon="Refresh" :loading="loading" @click="load">刷新</el-button>
        <el-button type="primary" :icon="MagicStick" @click="$router.push('/ai-scan')">开始扫描</el-button>
      </div>
    </header>

    <div v-if="error" class="surface surface-pad" style="margin-bottom: 16px" role="alert" data-test="overview-error">
      <div class="row-between">
        <span class="small">{{ error }}</span>
        <el-button size="small" @click="load">重试</el-button>
      </div>
    </div>

    <section v-if="!error && waiting.length" class="surface surface-pad stack" style="margin-bottom: 16px" data-test="overview-waiting">
      <div class="section-head">
        <div>
          <h2 class="section-title">需要你处理</h2>
          <p class="section-sub">{{ waiting.length }} 个任务暂停，等待人工输入。</p>
        </div>
      </div>

      <button
        v-for="task in waiting"
        :key="task.taskId"
        type="button"
        class="attention-row"
        @click="openTask(task.taskId)"
      >
        <span class="attention-row__icon">
          <el-icon><Warning /></el-icon>
        </span>
        <span class="attention-row__main">
          <strong>{{ waitingTitle(task.state) }}</strong>
          <span>{{ task.target || '未命名目标' }} · {{ task.taskId.slice(0, 8) }}</span>
        </span>
        <span class="status status--waiting"><i class="status__dot"></i>{{ stateLabel(task.state) }}</span>
        <el-icon class="muted"><ArrowRight /></el-icon>
      </button>
    </section>

    <div class="summary-strip" data-test="overview-summary">
      <div class="summary-item" data-test="summary-active">
        <span class="summary-value">{{ summary.active }}</span>
        <span class="summary-label">进行中</span>
      </div>
      <div class="summary-item" data-test="summary-waiting-user">
        <span class="summary-value">{{ summary.waitingUser }}</span>
        <span class="summary-label">等待输入</span>
      </div>
      <div class="summary-item" data-test="summary-done">
        <span class="summary-value">{{ summary.done }}</span>
        <span class="summary-label">已完成</span>
      </div>
      <div class="summary-item" data-test="summary-total">
        <span class="summary-value">{{ summary.total }}</span>
        <span class="summary-label">全部任务</span>
      </div>
    </div>

    <div v-if="!error" class="grid grid-2" style="margin-top: 16px; align-items: start">
      <section class="surface surface-pad">
        <div class="section-head">
          <div>
            <h2 class="section-title">正在运行</h2>
            <p class="section-sub">当前执行中的任务</p>
          </div>
          <div class="section-head__actions">
            <el-button link type="primary" @click="$router.push('/tasks')">全部任务</el-button>
          </div>
        </div>

        <div v-if="loading" class="skeleton-list" data-test="overview-loading">
          <div v-for="i in 3" :key="i" class="skeleton-row"></div>
        </div>
        <div v-else-if="!active.length" class="empty-state" data-test="overview-active-empty">
          <span class="empty-state__icon"><el-icon><List /></el-icon></span>
          <p class="empty-state__title">没有进行中的任务</p>
          <p class="empty-state__text">新建任务后，运行中的任务会显示在这里。</p>
          <div class="empty-state__actions">
            <el-button type="primary" size="small" @click="$router.push('/ai-scan')">开始扫描</el-button>
          </div>
        </div>
        <div v-else class="list">
          <button
            v-for="task in active"
            :key="task.taskId"
            type="button"
            class="list-row task-row"
            data-test="overview-active-row"
            @click="openTask(task.taskId)"
          >
            <span>
              <span class="list-row__title">{{ task.target || '未命名目标' }}</span>
              <span class="list-row__sub">{{ task.mode || 'auto' }} · {{ shortId(task.taskId) }}</span>
            </span>
            <span class="status" :class="`status--${stateKind(task.state)}`">
              <i class="status__dot"></i>{{ stateLabel(task.state) }}
            </span>
            <span class="list-row__meta">{{ relativeTime(task.updatedAt) }}</span>
            <span class="list-row__time">查看 <el-icon><ArrowRight /></el-icon></span>
          </button>
        </div>
      </section>

      <section class="surface surface-pad">
        <div class="section-head">
          <div>
            <h2 class="section-title">最近完成</h2>
            <p class="section-sub">最近完成的任务（仅状态为已完成）</p>
          </div>
          <div class="section-head__actions">
            <el-button link type="primary" @click="$router.push('/reports')">报告</el-button>
          </div>
        </div>

        <div v-if="loading" class="skeleton-list" data-test="overview-done-loading">
          <div v-for="i in 3" :key="i" class="skeleton-row"></div>
        </div>
        <div v-else-if="!done.length" class="empty-state" data-test="overview-done-empty">
          <span class="empty-state__icon"><el-icon><Document /></el-icon></span>
          <p class="empty-state__title">还没有已完成的任务</p>
          <p class="empty-state__text">状态为已完成的任务会显示在这里。</p>
        </div>
        <div v-else class="list">
          <button
            v-for="task in done"
            :key="task.taskId"
            type="button"
            class="list-row task-row"
            data-test="overview-done-row"
            @click="openTask(task.taskId)"
          >
            <span>
              <span class="list-row__title">{{ task.target || '未命名目标' }}</span>
              <span class="list-row__sub">{{ shortId(task.taskId) }}</span>
            </span>
            <span class="status" :class="`status--${stateKind(task.state)}`">
              <i class="status__dot"></i>{{ stateLabel(task.state) }}
            </span>
            <span class="list-row__meta">{{ relativeTime(task.finishedAt || task.updatedAt) }}</span>
            <span class="list-row__time">查看 <el-icon><ArrowRight /></el-icon></span>
          </button>
        </div>
      </section>
    </div>
  </section>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ArrowRight, Document, List, MagicStick, Refresh, Warning } from '@element-plus/icons-vue'
import { listTasks } from '@/api/tasks'
import { isWaiting, normalizeTaskPage, relativeTime, stateKind, stateLabel, waitingPrompt } from '@/utils/taskState'

const router = useRouter()
const tasks = ref([])
const total = ref(null)
const loading = ref(false)
const loaded = ref(false)
const error = ref('')
const PAGE_SIZE = 100

const waiting = computed(() => tasks.value.filter((t) => isWaiting(t.state)))
const waitingUserCount = computed(() => tasks.value.filter((t) => t.state === 'waiting_user').length)
const active = computed(() =>
  tasks.value.filter((t) => ['created', 'planning', 'running', 'finalizing'].includes(t.state))
)
const doneAll = computed(() => {
  const timestamp = (task) => {
    const value = Date.parse(task.finishedAt || task.updatedAt || task.createdAt || '')
    return Number.isFinite(value) ? value : 0
  }
  return tasks.value.filter((t) => t.state === 'done').sort((a, b) => timestamp(b) - timestamp(a))
})
const done = computed(() => doneAll.value.slice(0, 6))
const summary = computed(() => {
  if (loading.value && !loaded.value) {
    return { active: '…', waitingUser: '…', done: '…', total: '…' }
  }
  if (error.value) {
    return { active: '—', waitingUser: '—', done: '—', total: '—' }
  }
  return {
    active: active.value.length,
    waitingUser: waitingUserCount.value,
    done: doneAll.value.length,
    total: total.value ?? '—'
  }
})

function waitingTitle(state) {
  return waitingPrompt(state).title
}

function shortId(id) {
  return String(id || '').slice(0, 8)
}



function openTask(id) {
  router.push(`/tasks/${id}`)
}

async function fetchAllTasks() {
  const first = await listTasks({ page: 1, size: PAGE_SIZE })
  const firstPage = normalizeTaskPage(first?.data, { page: 1, size: PAGE_SIZE })
  const totalCount = Number(firstPage.total)
  if (!Number.isFinite(totalCount) || totalCount < 0) {
    throw new Error('任务总数缺失，无法确认完整列表')
  }
  const items = [...firstPage.items]
  const pages = Math.ceil(totalCount / PAGE_SIZE)
  for (let page = 2; page <= pages; page += 1) {
    const res = await listTasks({ page, size: PAGE_SIZE })
    const pageData = normalizeTaskPage(res?.data, { page, size: PAGE_SIZE })
    items.push(...pageData.items)
  }
  return { items, total: totalCount }
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const result = await fetchAllTasks()
    tasks.value = result.items
    total.value = result.total
    loaded.value = true
  } catch (e) {
    tasks.value = []
    total.value = null
    loaded.value = false
    error.value = e?.message || '任务加载失败，请检查后端服务。'
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>

<style scoped>
.summary-strip {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 1px;
  overflow: hidden;
  border: 1px solid var(--line);
  border-radius: var(--radius);
  background: var(--line);
}

.summary-item {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 16px 18px;
  background: var(--surface);
}

.summary-value {
  font-size: 26px;
  line-height: 1.1;
  font-weight: 650;
  letter-spacing: -0.04em;
}

.summary-label {
  color: var(--text-2);
  font-size: 12px;
}

.attention-row {
  display: flex;
  align-items: center;
  gap: 12px;
  width: 100%;
  padding: 12px 4px;
  border: 0;
  border-top: 1px solid var(--line);
  background: transparent;
  color: var(--text);
  font: inherit;
  text-align: left;
  cursor: pointer;
}

.attention-row:hover {
  background: var(--fill);
}

.attention-row__icon {
  width: 34px;
  height: 34px;
  display: grid;
  place-items: center;
  border-radius: 50%;
  background: rgba(178, 80, 0, 0.1);
  color: var(--orange);
}

.attention-row__main {
  display: flex;
  flex: 1;
  min-width: 0;
  flex-direction: column;
  gap: 2px;
}

.attention-row__main strong {
  font-size: 13px;
  font-weight: 600;
}

.attention-row__main span {
  color: var(--text-2);
  font-size: 12px;
}

.task-row {
  width: 100%;
  border-left: 0;
  border-right: 0;
  border-top: 0;
  background: transparent;
  font: inherit;
  text-align: left;
}

.skeleton-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.skeleton-row {
  height: 48px;
  border-radius: 8px;
  background: var(--fill);
  animation: pulse 1.4s ease-in-out infinite;
}

@keyframes pulse {
  50% { opacity: 0.55; }
}

@media (max-width: 700px) {
  .summary-strip {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .attention-row .status {
    display: none;
  }
}
</style>
