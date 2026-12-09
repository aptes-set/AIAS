<template>
  <section>
    <header class="page-head">
      <div class="page-head__main">
        <button type="button" class="back-link" @click="$router.push('/settings')">
          <el-icon><ArrowLeft /></el-icon> 设置
        </button>
        <h1 class="page-title">操作日志</h1>
        <p class="page-sub">审计写入的接口调用记录。按用户、路径和时间筛选，点开行看参数与结果原文。</p>
      </div>
      <div class="page-head__actions">
        <el-button :icon="Refresh" :loading="loading" @click="load">刷新</el-button>
      </div>
    </header>

    <section class="surface surface-pad">
      <div class="toolbar">
        <el-input
          v-model="filters.username"
          placeholder="用户名"
          clearable
          :prefix-icon="User"
          style="width: 150px"
          @keyup.enter="search"
          @clear="search"
        />
        <el-input
          v-model="filters.path"
          placeholder="请求路径"
          clearable
          style="width: 200px"
          @keyup.enter="search"
          @clear="search"
        />
        <el-date-picker
          v-model="filters.range"
          type="datetimerange"
          start-placeholder="开始时间"
          end-placeholder="结束时间"
          value-format="YYYY-MM-DD HH:mm:ss"
          style="width: 340px"
        />
        <el-button @click="search">筛选</el-button>
        <el-button text @click="reset">重置</el-button>
        <span class="toolbar__count">{{ total }} 条日志</span>
      </div>

      <div v-if="error" class="inline-error" data-test="log-error">
        <span>{{ error }}</span>
        <el-button link type="primary" @click="load">重试</el-button>
      </div>

      <div v-if="loading" class="skeleton-list">
        <div v-for="i in 5" :key="i" class="skeleton-row"></div>
      </div>

      <div v-else-if="!rows.length" class="empty-state" data-test="log-empty">
        <span class="empty-state__icon"><el-icon><Document /></el-icon></span>
        <p class="empty-state__title">{{ hasFilter ? '没有匹配的日志' : '还没有操作日志' }}</p>
        <p class="empty-state__text">审计切面会在敏感接口调用后写入记录。</p>
      </div>

      <el-table v-else :data="rows" style="width: 100%" row-key="id" @row-click="openDetail">
        <el-table-column label="时间" width="160">
          <template #default="{ row }">{{ formatTime(row.createTime) }}</template>
        </el-table-column>
        <el-table-column prop="username" label="用户" width="120">
          <template #default="{ row }">{{ row.username || '—' }}</template>
        </el-table-column>
        <el-table-column prop="ip" label="IP" width="140">
          <template #default="{ row }">{{ row.ip || '—' }}</template>
        </el-table-column>
        <el-table-column label="动作" min-width="260">
          <template #default="{ row }">
            <div class="cell-main">{{ row.operation || '未标注操作' }}</div>
            <div class="cell-sub mono">{{ row.method || '' }} {{ row.path || '' }}</div>
          </template>
        </el-table-column>
        <el-table-column label="结果" width="100">
          <template #default="{ row }">
            <span class="status" :class="resultKind(row.result) === 'failed' ? 'status--failed' : 'status--done'">
              <i class="status__dot"></i>{{ resultKind(row.result) === 'failed' ? '失败' : '成功' }}
            </span>
          </template>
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

    <el-drawer v-model="drawerOpen" title="日志详情" size="620px">
      <template v-if="detail">
        <div class="drawer-head">
          <span class="mono small">{{ detail.method || '' }} {{ detail.path || '' }}</span>
          <span class="status" :class="resultKind(detail.result) === 'failed' ? 'status--failed' : 'status--done'">
            <i class="status__dot"></i>{{ resultKind(detail.result) === 'failed' ? '失败' : '成功' }}
          </span>
        </div>
        <h2 class="drawer-title">{{ detail.operation || '未标注操作' }}</h2>

        <dl class="fact-list">
          <div><dt>时间</dt><dd>{{ formatTime(detail.createTime) }}</dd></div>
          <div><dt>用户</dt><dd>{{ detail.username || '—' }}</dd></div>
          <div><dt>IP</dt><dd>{{ detail.ip || '—' }}</dd></div>
          <div><dt>任务</dt><dd>{{ detail.taskId || '—' }}</dd></div>
        </dl>

        <h3 class="subhead">参数</h3>
        <pre class="code-block">{{ pretty(detail.params) }}</pre>

        <h3 class="subhead">结果</h3>
        <pre class="code-block">{{ pretty(detail.result) }}</pre>
      </template>
    </el-drawer>
  </section>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { ArrowLeft, ArrowRight, Document, Refresh, User } from '@element-plus/icons-vue'
import { getLogDetail, listLogs } from '@/api/admin'
import { formatTime } from '@/utils/taskState'

const rows = ref([])
const total = ref(0)
const pageNum = ref(1)
const pageSize = 20
const loading = ref(false)
const error = ref('')
const drawerOpen = ref(false)
const detail = ref(null)

const filters = reactive({ username: '', path: '', range: null })

const hasFilter = computed(() => Boolean(filters.username || filters.path || filters.range?.length))

function resultKind(result) {
  return String(result || '').startsWith('异常') ? 'failed' : 'success'
}

function pretty(value) {
  if (!value) return '—'
  try {
    return JSON.stringify(JSON.parse(value), null, 2)
  } catch {
    return String(value)
  }
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const res = await listLogs({
      pageNum: pageNum.value,
      pageSize,
      username: filters.username || undefined,
      path: filters.path || undefined,
      startTime: filters.range?.[0] || undefined,
      endTime: filters.range?.[1] || undefined
    })
    rows.value = res.data?.records || []
    total.value = Number(res.data?.total || 0)
  } catch (e) {
    rows.value = []
    total.value = 0
    error.value = e?.message || '操作日志加载失败'
  } finally {
    loading.value = false
  }
}

function search() {
  pageNum.value = 1
  load()
}

function reset() {
  filters.username = ''
  filters.path = ''
  filters.range = null
  search()
}

async function openDetail(row) {
  detail.value = row
  drawerOpen.value = true
  try {
    const res = await getLogDetail(row.id)
    if (res?.data) detail.value = res.data
  } catch {
    // 详情接口失败时保留行内数据，不打断阅读
  }
}

onMounted(load)
</script>

<style scoped>
.back-link {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-bottom: 8px;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--text-2);
  font: inherit;
  font-size: 12px;
  cursor: pointer;
}
.toolbar { display: flex; align-items: center; gap: 8px; margin-bottom: 14px; flex-wrap: wrap; }
.toolbar__count { margin-left: auto; color: var(--text-3); font-size: 12px; }
.cell-main { color: var(--text); font-size: 13px; font-weight: 550; }
.cell-sub { margin-top: 2px; color: var(--text-3); font-size: 11px; }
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
.skeleton-row { height: 52px; border-radius: 8px; background: var(--fill); animation: pulse 1.4s ease-in-out infinite; }
@keyframes pulse { 50% { opacity: 0.55; } }
.drawer-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.drawer-title { margin: 12px 0 16px; font-size: 22px; font-weight: 700; letter-spacing: -0.03em; }
.fact-list { display: flex; flex-direction: column; gap: 9px; margin: 0; }
.fact-list > div { display: flex; justify-content: space-between; gap: 12px; }
.fact-list dt { color: var(--text-3); font-size: 12px; }
.fact-list dd { margin: 0; color: var(--text); font-size: 12px; text-align: right; }
.subhead { margin: 22px 0 8px; font-size: 13px; font-weight: 600; }
.code-block {
  margin: 0;
  padding: 12px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: var(--surface-2);
  color: var(--text-2);
  font-family: var(--mono);
  font-size: 11px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 320px;
  overflow: auto;
}
:deep(.el-table__row) { cursor: pointer; }
</style>
