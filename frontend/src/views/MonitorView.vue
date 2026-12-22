<template>
  <section>
    <header class="page-head">
      <div class="page-head__main">
        <p class="page-kicker">系统</p>
        <h1 class="page-title">运行状态</h1>
        <p class="page-sub">扫描引擎心跳、队列深度和最近失败。每 10 秒自动刷新，页面不可见时暂停。</p>
      </div>
      <div class="page-head__actions">
        <span class="refresh-note">上次刷新 {{ lastLoadedLabel }}</span>
        <el-button :icon="Refresh" :loading="loading" @click="load()">刷新</el-button>
      </div>
    </header>

    <div class="stat-grid">
      <article class="surface surface-pad stat">
        <p class="stat__label">在线引擎</p>
        <p class="stat__value" data-test="stat-online">{{ statNumber(summary.onlineCount) }}</p>
        <p class="stat__sub">活跃任务 {{ statNumber(summary.activeTasks) }} / 容量 {{ statNumber(summary.totalCapacity) }}</p>
      </article>
      <article class="surface surface-pad stat">
        <p class="stat__label">平均 CPU</p>
        <p class="stat__value" data-test="stat-cpu">{{ error ? '—' : percent(summary.avgCpuPercent) }}</p>
        <el-progress v-if="!error && hasNumber(summary.avgCpuPercent)" :percentage="bar(summary.avgCpuPercent)" :stroke-width="5" :show-text="false" />
      </article>
      <article class="surface surface-pad stat">
        <p class="stat__label">平均内存</p>
        <p class="stat__value" data-test="stat-memory">{{ error ? '—' : percent(summary.avgMemoryPercent) }}</p>
        <el-progress v-if="!error && hasNumber(summary.avgMemoryPercent)" :percentage="bar(summary.avgMemoryPercent)" :stroke-width="5" :show-text="false" />
      </article>
      <article class="surface surface-pad stat">
        <p class="stat__label">任务队列</p>
        <p class="stat__value" data-test="stat-queue">{{ statNumber(queueDepth.taskQueueDepth) }}</p>
        <p class="stat__sub">结果队列 {{ statNumber(queueDepth.resultQueueDepth) }} · 死信 {{ statNumber(queueDepth.deadLetterQueueDepth) }}</p>
      </article>
    </div>

    <div v-if="error" class="inline-error" role="alert" data-test="monitor-error">
      <span>{{ error }}</span>
      <el-button link type="primary" @click="load()">重试</el-button>
    </div>

    <div v-if="loading && !loaded" class="skeleton-list" data-test="monitor-loading">
      <div v-for="i in 3" :key="i" class="skeleton-row"></div>
    </div>

    <template v-else-if="loaded">
    <section class="surface surface-pad">
      <div class="section-head">
        <div>
          <h2 class="section-title">引擎</h2>
          <p class="section-sub">心跳在 30 秒内视为在线；离线引擎不在此列出。</p>
        </div>
      </div>

      <div v-if="!error && !engines.length" class="empty-state" data-test="engine-empty">
        <span class="empty-state__icon"><el-icon><Cpu /></el-icon></span>
        <p class="empty-state__title">当前没有在线引擎</p>
        <p class="empty-state__text">启动扫描引擎后，心跳会写入 Redis 并出现在这里。</p>
      </div>
      <div v-else-if="engines.length" class="engine-grid">
        <article v-for="engine in engines" :key="engine.engineId" class="engine-card" data-test="engine-card">
          <div class="engine-card__head">
            <span class="engine-card__id mono">{{ shortId(engine.engineId) }}</span>
            <span class="status" :class="`status--${engineStatus(engine).kind}`" data-test="engine-status">
              <i class="status__dot"></i>{{ engineStatus(engine).label }}
            </span>
          </div>
          <dl class="fact-list">
            <div><dt>CPU</dt><dd>{{ percent(engine.cpuPercent) }}</dd></div>
            <div><dt>内存</dt><dd>{{ percent(engine.memoryPercent) }}</dd></div>
            <div><dt>活跃任务</dt><dd>{{ engine.activeTasks ?? 0 }} / {{ engine.maxWorkers ?? 0 }}</dd></div>
            <div><dt>心跳</dt><dd>{{ heartbeatLabel(engine.timestamp) }}</dd></div>
          </dl>
        </article>
      </div>
    </section>

    <section class="surface surface-pad">
      <div class="section-head">
        <div>
          <h2 class="section-title">队列深度</h2>
          <p class="section-sub">队列服务返回的当前数据；缺失字段显示「未知」。</p>
        </div>
      </div>

      <div class="status-chips">
        <span
          v-for="row in taskStatRows"
          :key="row.key"
          class="chip"
          data-test="task-stat"
          :data-status="row.key"
        >
          {{ row.label }}<b>{{ numberOr(row.value) }}</b>
        </span>
      </div>

      <el-table :data="queues" style="width: 100%" row-key="name">
        <el-table-column prop="name" label="队列" min-width="220">
          <template #default="{ row }"><span class="mono">{{ row.name }}</span></template>
        </el-table-column>
        <el-table-column prop="messages" label="消息数" width="120">
          <template #default="{ row }">{{ numberOr(row.messages) }}</template>
        </el-table-column>
        <el-table-column prop="consumers" label="消费者" width="120">
          <template #default="{ row }">{{ numberOr(row.consumers) }}</template>
        </el-table-column>
        <el-table-column prop="ok" label="状态" width="120">
          <template #default="{ row }">
            <span class="status" :class="row.ok ? 'status--done' : 'status--failed'">
              <i class="status__dot"></i>{{ row.ok ? '可用' : '未知' }}
            </span>
          </template>
        </el-table-column>
        <template #empty>
          <div class="empty-state">
            <p class="empty-state__text">{{ error ? '队列数据不可用' : '没有队列数据' }}</p>
          </div>
        </template>
      </el-table>
    </section>

    <section class="surface surface-pad">
      <div class="section-head">
        <div>
          <h2 class="section-title">最近失败</h2>
          <p class="section-sub">最近 5 条失败的扫描任务，点击可查看详情。</p>
        </div>
      </div>

      <div v-if="!error && !recentFailed.length" class="empty-state" data-test="failed-empty">
        <span class="empty-state__icon"><el-icon><CircleCheck /></el-icon></span>
        <p class="empty-state__title">没有失败任务</p>
        <p class="empty-state__text">最近没有扫描任务进入 FAILED 状态。</p>
      </div>
      <el-table v-else-if="recentFailed.length" :data="recentFailed" style="width: 100%" row-key="id" @row-click="openTask">
        <el-table-column prop="taskName" label="任务" min-width="220">
          <template #default="{ row }">
            <div class="cell-main">{{ row.taskName || '未命名任务' }}</div>
            <div class="cell-sub">{{ row.target || '—' }}</div>
          </template>
        </el-table-column>
        <el-table-column prop="updateTime" label="时间" width="160">
          <template #default="{ row }">{{ formatTime(row.updateTime) }}</template>
        </el-table-column>
        <el-table-column label="" width="48">
          <template #default><el-icon class="muted"><ArrowRight /></el-icon></template>
        </el-table-column>
      </el-table>
    </section>
    </template>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ArrowRight, CircleCheck, Cpu, Refresh } from '@element-plus/icons-vue'
import { getMonitorEngines, getMonitorOverview, getMonitorQueue } from '@/api/monitor'
import { formatTime, relativeTime } from '@/utils/taskState'

const POLL_MS = 10000

const router = useRouter()
const overview = ref(null)
const engines = ref([])
const queue = ref(null)
const loading = ref(false)
const loaded = ref(false)
const error = ref('')
const updatedAt = ref(0)

let timer = null

const summary = computed(() => overview.value?.engine || {})
const queueDepth = computed(() => overview.value?.queue || {})
const queues = computed(() => (Array.isArray(queue.value?.queues) ? queue.value.queues : []))
const taskStats = computed(() => queue.value?.taskStats || {})
const recentFailed = computed(() => (Array.isArray(queue.value?.recentFailed) ? queue.value.recentFailed : []))
const lastLoadedLabel = computed(() => (updatedAt.value ? formatTime(updatedAt.value) : '—'))

function numberOr(value) {
  return value === null || value === undefined ? '未知' : value
}

function statNumber(value) {
  if (error.value || !loaded.value) return '—'
  if (value === null || value === undefined || value === '') return '—'
  const number = Number(value)
  return Number.isFinite(number) ? number : '—'
}

function hasNumber(value) {
  if (value === null || value === undefined || value === '') return false
  return Number.isFinite(Number(value))
}

function percent(value) {
  const n = Number(value)
  return Number.isFinite(n) ? `${Math.round(n)}%` : '—'
}

function bar(value) {
  const n = Number(value)
  if (!Number.isFinite(n)) return 0
  return Math.max(0, Math.min(100, Math.round(n)))
}

function shortId(id) {
  if (!id) return '—'
  return String(id).slice(0, 8)
}

function engineStatus(engine) {
  if (!engine) return { label: '未知', kind: 'stopped' }
  if (typeof engine.online === 'boolean') {
    return engine.online ? { label: '在线', kind: 'done' } : { label: '离线', kind: 'failed' }
  }
  const raw = String(engine.status || '').trim().toLowerCase()
  if (['online', 'up', 'healthy', 'ok'].includes(raw)) return { label: '在线', kind: 'done' }
  if (['offline', 'down', 'unhealthy', 'failed'].includes(raw)) return { label: '离线', kind: 'failed' }
  let seconds = Number(engine.timestamp ?? engine.lastHeartbeat ?? engine.last_heartbeat)
  if (!Number.isFinite(seconds) || seconds <= 0) return { label: '未知', kind: 'stopped' }
  if (seconds > 1e12) seconds /= 1000
  const age = Date.now() - seconds * 1000
  if (age >= -5000 && age <= 30000) return { label: '在线', kind: 'done' }
  return { label: '离线', kind: 'failed' }
}

function heartbeatLabel(timestamp) {
  const seconds = Number(timestamp)
  if (!seconds) return '—'
  const iso = seconds * 1000
  return `${formatTime(iso)} · ${relativeTime(iso)}`
}

/**
 * 扫描任务实际状态是 WAITING/RUNNING/FINISHED/FAILED/STOPPED；
 * 旧监控接口按 PENDING/SUCCESS 聚合，两套 key 都识别，避免「等待/完成」两列读不到值。
 */
const TASK_STATUS_DEFS = [
  { label: '等待', keys: ['WAITING', 'PENDING'] },
  { label: '运行', keys: ['RUNNING'] },
  { label: '完成', keys: ['FINISHED', 'SUCCESS'] },
  { label: '失败', keys: ['FAILED'] },
  { label: '停止', keys: ['STOPPED'] }
]

const STATUS_LABELS = {
  WAITING: '等待',
  PENDING: '等待',
  RUNNING: '运行',
  FINISHED: '完成',
  SUCCESS: '完成',
  FAILED: '失败',
  STOPPED: '停止'
}

function statusLabel(status) {
  const key = String(status || '').toUpperCase()
  return STATUS_LABELS[key] || status
}

const taskStatRows = computed(() => {
  const stats = taskStats.value
  if (!stats || typeof stats !== 'object') return []
  const rows = []
  const consumed = new Set()
  for (const def of TASK_STATUS_DEFS) {
    const present = def.keys.filter((key) => Object.prototype.hasOwnProperty.call(stats, key))
    if (!present.length) continue
    // 两套 key 同时存在时优先取有真实计数的那个；都无计数则保留第一个可见 key。
    const key = present.find((item) => Number(stats[item]) > 0) || present[0]
    present.forEach((item) => consumed.add(item))
    rows.push({ key, label: def.label, value: stats[key] })
  }
  for (const [key, value] of Object.entries(stats)) {
    if (consumed.has(key)) continue
    rows.push({ key, label: statusLabel(key), value })
  }
  return rows
})

async function load(silent = false) {
  if (!silent) loading.value = true
  error.value = ''
  try {
    const [ov, en, q] = await Promise.all([getMonitorOverview(), getMonitorEngines(), getMonitorQueue()])
    overview.value = ov?.data || null
    engines.value = Array.isArray(en?.data) ? en.data : []
    queue.value = q?.data || null
    loaded.value = true
    updatedAt.value = Date.now()
  } catch (e) {
    error.value = e?.message || '运行状态加载失败'
  } finally {
    loading.value = false
  }
}

function startPolling() {
  stopPolling()
  timer = setInterval(() => {
    // 页面不可见时暂停轮询，避免后台标签页持续打后端
    if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return
    load(true)
  }, POLL_MS)
}

function stopPolling() {
  if (timer) clearInterval(timer)
  timer = null
}

function onVisibilityChange() {
  if (typeof document === 'undefined') return
  if (document.visibilityState === 'visible') load(true)
}

function openTask(row) {
  if (row?.id) router.push(`/scans/${row.id}`)
}

onMounted(async () => {
  await load()
  startPolling()
  document.addEventListener('visibilitychange', onVisibilityChange)
})

onBeforeUnmount(() => {
  stopPolling()
  document.removeEventListener('visibilitychange', onVisibilityChange)
})
</script>

<style scoped>
.refresh-note { color: var(--text-3); font-size: 12px; }
.stat-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 16px;
  margin-bottom: 16px;
}
.stat { display: flex; flex-direction: column; gap: 6px; }
.stat__label { margin: 0; color: var(--text-3); font-size: 12px; }
.stat__value { margin: 0; font-size: 26px; font-weight: 700; letter-spacing: -0.035em; }
.stat__sub { margin: 0; color: var(--text-2); font-size: 12px; }
.engine-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}
.engine-card {
  padding: 14px 16px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-2);
}
.engine-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 10px;
}
.engine-card__id { color: var(--text); font-size: 12px; }
.fact-list { display: flex; flex-direction: column; gap: 7px; margin: 0; }
.fact-list > div { display: flex; justify-content: space-between; gap: 12px; }
.fact-list dt { color: var(--text-3); font-size: 12px; }
.fact-list dd { margin: 0; color: var(--text); font-size: 12px; }
.status-chips { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 14px; }
.chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 9px;
  border-radius: 6px;
  background: var(--fill);
  color: var(--text-2);
  font-size: 12px;
}
.chip b { color: var(--text); font-weight: 600; }
.cell-main { color: var(--text); font-size: 13px; font-weight: 550; }
.cell-sub { margin-top: 2px; color: var(--text-3); font-size: 11px; }
.pager { display: flex; justify-content: flex-end; margin-top: 14px; }
.inline-error {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 10px 12px;
  margin-bottom: 16px;
  border: 1px solid rgba(215, 0, 21, 0.18);
  border-radius: 8px;
  background: rgba(215, 0, 21, 0.05);
  color: var(--red);
  font-size: 12.5px;
}
.skeleton-list { display: flex; flex-direction: column; gap: 10px; }
.skeleton-row { height: 52px; border-radius: 8px; background: var(--fill); animation: pulse 1.4s ease-in-out infinite; }
@keyframes pulse { 50% { opacity: 0.55; } }
:deep(.el-table__row) { cursor: pointer; }
@media (max-width: 1100px) {
  .stat-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .engine-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 760px) {
  .stat-grid, .engine-grid { grid-template-columns: 1fr; }
}
</style>
