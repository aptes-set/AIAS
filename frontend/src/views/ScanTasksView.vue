<template>
  <section>
    <header class="page-head">
      <div class="page-head__main">
        <p class="page-kicker">扫描</p>
        <h1 class="page-title">扫描任务</h1>
        <p class="page-sub">引擎扫描任务台账。执行中的任务每 5 秒刷新进度，页面不可见时暂停。</p>
      </div>
      <div class="page-head__actions">
        <el-button :icon="Refresh" :loading="loading" @click="load">刷新</el-button>
        <el-button type="primary" :icon="Plus" data-test="new-scan" @click="$router.push('/scans/new')">新建扫描</el-button>
      </div>
    </header>

    <section class="surface surface-pad">
      <div class="toolbar">
        <el-input
          v-model="keyword"
          placeholder="任务名或目标"
          clearable
          :prefix-icon="Search"
          style="width: 240px"
          @keyup.enter="search"
          @clear="search"
        />
        <el-select v-model="status" placeholder="状态" clearable style="width: 140px" @change="search">
          <el-option v-for="item in statusOptions" :key="item.value" :label="item.label" :value="item.value" />
        </el-select>
        <el-button @click="search">筛选</el-button>
        <span class="toolbar__count" data-test="scan-tasks-count">{{ loading && !loaded ? '…' : error ? '—' : `${total} 个任务` }}</span>
      </div>

      <div v-if="error" class="inline-error" data-test="scan-error">
        <span>{{ error }}</span>
        <el-button link type="primary" @click="load">重试</el-button>
      </div>

      <div v-if="loading && !rows.length" class="skeleton-list">
        <div v-for="i in 5" :key="i" class="skeleton-row"></div>
      </div>

      <div v-else-if="!error && !rows.length" class="empty-state" data-test="scan-empty">
        <span class="empty-state__icon"><el-icon><Aim /></el-icon></span>
        <p class="empty-state__title">{{ keyword || status ? '没有匹配的扫描任务' : '还没有扫描任务' }}</p>
        <p class="empty-state__text">新建扫描后，进度、结果和漏洞入库都从这里进入。</p>
        <div class="empty-state__actions">
          <el-button type="primary" @click="$router.push('/scans/new')">新建扫描</el-button>
        </div>
      </div>

      <el-table v-else-if="rows.length" :data="rows" style="width: 100%" row-key="id" @row-click="openTask">
        <el-table-column label="任务" min-width="220">
          <template #default="{ row }">
            <div class="cell-main">{{ row.taskName || '未命名任务' }}</div>
            <div class="cell-sub mono">#{{ row.id }} · {{ row.target || '—' }}</div>
            <div v-if="row.status === 'FAILED' && row.errorMsg" class="cell-error" data-test="scan-error-msg">
              {{ row.errorMsg }}
            </div>
          </template>
        </el-table-column>
        <el-table-column label="类型" width="150">
          <template #default="{ row }">{{ scanTypeLabel(row.scanType) }}</template>
        </el-table-column>
        <el-table-column label="状态" width="120">
          <template #default="{ row }">
            <span class="status" :class="`status--${statusKind(row.status)}`">
              <i class="status__dot"></i>{{ statusLabel(row.status) }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="进度" width="160">
          <template #default="{ row }">
            <el-progress
              :percentage="progressOf(row)"
              :status="row.status === 'FAILED' ? 'exception' : undefined"
              :stroke-width="6"
            />
          </template>
        </el-table-column>
        <el-table-column label="创建时间" width="160">
          <template #default="{ row }">{{ formatTime(row.createTime) }}</template>
        </el-table-column>
        <el-table-column label="" width="48">
          <template #default><el-icon class="muted"><ArrowRight /></el-icon></template>
        </el-table-column>
      </el-table>

      <div v-if="total > pageSize" class="pager">
        <el-pagination
          v-model:current-page="pageNum"
          :page-size="pageSize"
          :total="total"
          layout="prev, pager, next"
          background
          @current-change="load"
        />
      </div>
    </section>
  </section>
</template>

<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { Aim, ArrowRight, Plus, Refresh, Search } from '@element-plus/icons-vue'
import { listScanTasks, scanTypeLabel } from '@/api/scan'
import { formatTime } from '@/utils/taskState'

const POLL_MS = 5000

const router = useRouter()
const rows = ref([])
const total = ref(0)
const pageNum = ref(1)
const pageSize = 20
const keyword = ref('')
const status = ref('')
const loading = ref(false)
const loaded = ref(false)
const error = ref('')

const statusOptions = [
  { value: 'RUNNING', label: '执行中' },
  { value: 'WAITING', label: '等待中' },
  { value: 'FINISHED', label: '已完成' },
  { value: 'FAILED', label: '失败' },
  { value: 'STOPPED', label: '已停止' }
]

let timer = null

function statusLabel(value) {
  return statusOptions.find((item) => item.value === value)?.label || value || '—'
}

function statusKind(value) {
  if (value === 'RUNNING' || value === 'WAITING') return 'running'
  if (value === 'FINISHED') return 'done'
  if (value === 'FAILED') return 'failed'
  if (value === 'STOPPED') return 'stopped'
  return 'stopped'
}

function progressOf(row) {
  const n = Number(row?.progress)
  if (!Number.isFinite(n)) return 0
  return Math.max(0, Math.min(100, Math.round(n)))
}

async function load(silent = false) {
  if (!silent) loading.value = true
  error.value = ''
  try {
    const res = await listScanTasks(
      {
        pageNum: pageNum.value,
        pageSize,
        status: status.value || undefined,
        keyword: keyword.value || undefined
      },
      silent ? { silent: true } : {}
    )
    rows.value = res.data?.records || []
    total.value = Number(res.data?.total || 0)
    loaded.value = true
  } catch (e) {
    if (!silent) {
      rows.value = []
      total.value = 0
      loaded.value = false
      error.value = e?.message || '扫描任务加载失败'
    }
  } finally {
    loading.value = false
  }
}

function search() {
  pageNum.value = 1
  load()
}

function shouldPoll() {
  return rows.value.some((row) => row.status === 'RUNNING' || row.status === 'WAITING')
}

function startPolling() {
  stopPolling()
  timer = setInterval(() => {
    if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return
    if (!shouldPoll()) return
    load(true)
  }, POLL_MS)
}

function stopPolling() {
  if (timer) clearInterval(timer)
  timer = null
}

function openTask(row) {
  if (row?.id) router.push(`/scans/${row.id}`)
}

onMounted(async () => {
  await load()
  startPolling()
})

onBeforeUnmount(stopPolling)
</script>

<style scoped>
.toolbar { display: flex; align-items: center; gap: 8px; margin-bottom: 14px; flex-wrap: wrap; }
.toolbar__count { margin-left: auto; color: var(--text-3); font-size: 12px; }
.cell-main { color: var(--text); font-size: 13px; font-weight: 550; }
.cell-sub { margin-top: 2px; color: var(--text-3); font-size: 11px; }
.cell-error {
  margin-top: 5px;
  color: var(--red);
  font-size: 11.5px;
  max-width: 460px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.pager { display: flex; justify-content: flex-end; margin-top: 14px; }
.inline-error {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 10px 12px;
  margin-bottom: 12px;
  border: 1px solid rgba(215, 0, 21, 0.18);
  border-radius: 8px;
  background: rgba(215, 0, 21, 0.05);
  color: var(--red);
  font-size: 12.5px;
}
.skeleton-list { display: flex; flex-direction: column; gap: 10px; }
.skeleton-row { height: 56px; border-radius: 8px; background: var(--fill); animation: pulse 1.4s ease-in-out infinite; }
@keyframes pulse { 50% { opacity: 0.55; } }
:deep(.el-table__row) { cursor: pointer; }
</style>
