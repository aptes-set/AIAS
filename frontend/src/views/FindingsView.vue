<template>
  <section>
    <header class="page-head">
      <div class="page-head__main">
        <p class="page-kicker">工作区</p>
        <h1 class="page-title">发现</h1>
        <p class="page-sub">漏洞发现与证据记录，按风险等级展示。</p>
      </div>
      <div class="page-head__actions">
        <el-button :icon="Refresh" :loading="loading" @click="load">刷新</el-button>
      </div>
    </header>

    <section class="surface surface-pad">
      <div class="toolbar">
        <el-input
          v-model="keyword"
          placeholder="搜索漏洞名称"
          clearable
          :prefix-icon="Search"
          style="width: 260px"
          @keyup.enter="search"
          @clear="search"
        />
        <el-select v-model="level" placeholder="等级" clearable style="width: 120px" @change="search">
          <el-option label="严重" value="CRITICAL" />
          <el-option label="高危" value="HIGH" />
          <el-option label="中危" value="MEDIUM" />
          <el-option label="低危" value="LOW" />
        </el-select>
        <el-button @click="search">筛选</el-button>
        <span class="toolbar__count" data-test="findings-count">{{ loading && !loaded ? '…' : error ? '—' : `${total} 条发现` }}</span>
      </div>

      <div v-if="error" class="inline-error" role="alert" data-test="findings-error">
        <span>{{ error }}</span>
        <el-button link type="primary" @click="load">重试</el-button>
      </div>
      <div v-if="loading" class="skeleton-list" data-test="findings-loading">
        <div v-for="i in 5" :key="i" class="skeleton-row"></div>
      </div>
      <div v-else-if="!error && !rows.length" class="empty-state" data-test="findings-empty">
        <span class="empty-state__icon"><el-icon><Warning /></el-icon></span>
        <p class="empty-state__title">{{ keyword || level ? '没有匹配的发现' : '还没有发现' }}</p>
        <p class="empty-state__text">任务确认漏洞后，证据和建议会汇总到这里。</p>
      </div>
      <el-table v-else-if="rows.length" :data="rows" style="width: 100%" row-key="id" @row-click="openDetail">
        <el-table-column prop="vulnName" label="漏洞" min-width="240">
          <template #default="{ row }">
            <div class="cell-main">{{ row.vulnName || '未命名发现' }}</div>
            <div class="cell-sub">任务 #{{ row.taskId || '—' }}</div>
          </template>
        </el-table-column>
        <el-table-column prop="level" label="等级" width="100">
          <template #default="{ row }">
            <span class="level" :class="`level--${(row.level || '').toLowerCase()}`">{{ levelLabel(row.level) }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="status" label="状态" width="110">
          <template #default="{ row }">{{ statusLabel(row.status) }}</template>
        </el-table-column>
        <el-table-column prop="createTime" label="发现时间" width="150">
          <template #default="{ row }">{{ formatTime(row.createTime) }}</template>
        </el-table-column>
        <el-table-column label="" width="48">
          <template #default><el-icon class="muted"><ArrowRight /></el-icon></template>
        </el-table-column>
      </el-table>
      <div v-if="total > pageSize" class="pager">
        <el-pagination v-model:current-page="pageNum" :page-size="pageSize" :total="total" layout="prev, pager, next" background @current-change="load" />
      </div>
    </section>

    <el-drawer v-model="drawerOpen" title="发现详情" size="520px">
      <template v-if="detail">
        <div class="drawer-head">
          <span class="level" :class="`level--${(detail.level || '').toLowerCase()}`">{{ levelLabel(detail.level) }}</span>
          <span class="status status--waiting"><i class="status__dot"></i>{{ statusLabel(detail.status) }}</span>
        </div>
        <h2 class="drawer-title">{{ detail.vulnName || '未命名发现' }}</h2>
        <p class="small">任务 #{{ detail.taskId || '—' }} · 资产 #{{ detail.assetId || '—' }}</p>

        <h3 class="subhead">描述</h3>
        <p class="drawer-text">{{ detail.description || '暂无描述' }}</p>

        <h3 class="subhead">证据</h3>
        <pre class="evidence-block">{{ detail.evidence || '暂无证据' }}</pre>

        <h3 class="subhead">修复建议</h3>
        <p class="drawer-text">{{ detail.fixSuggestion || '暂无修复建议' }}</p>
      </template>
    </el-drawer>
  </section>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { ArrowRight, Refresh, Search, Warning } from '@element-plus/icons-vue'
import request from '@/utils/request'
import { formatTime } from '@/utils/taskState'

const rows = ref([])
const total = ref(0)
const pageNum = ref(1)
const pageSize = 20
const keyword = ref('')
const level = ref('')
const loading = ref(false)
const loaded = ref(false)
const error = ref('')
const drawerOpen = ref(false)
const detail = ref(null)

function levelLabel(v) {
  return { CRITICAL: '严重', HIGH: '高危', MEDIUM: '中危', LOW: '低危' }[v] || v || '—'
}

function statusLabel(v) {
  return { OPEN: '待处理', CONFIRMED: '已确认', FIXED: '已修复', IGNORED: '已忽略' }[v] || v || '—'
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const res = await request.get('/vulns', {
      params: { pageNum: pageNum.value, pageSize, keyword: keyword.value || undefined, level: level.value || undefined }
    })
    rows.value = res.data?.records || []
    total.value = Number(res.data?.total || 0)
    loaded.value = true
  } catch (e) {
    rows.value = []
    loaded.value = false
    error.value = e?.message || '发现加载失败'
  } finally {
    loading.value = false
  }
}

function search() {
  pageNum.value = 1
  load()
}

function openDetail(row) {
  detail.value = row
  drawerOpen.value = true
}

onMounted(load)
</script>

<style scoped>
.toolbar { display: flex; align-items: center; gap: 8px; margin-bottom: 14px; flex-wrap: wrap; }
.toolbar__count { margin-left: auto; color: var(--text-3); font-size: 12px; }
.cell-main { color: var(--text); font-size: 13px; font-weight: 550; }
.cell-sub { margin-top: 2px; color: var(--text-3); font-size: 11px; }
.level { display: inline-flex; padding: 2px 7px; border-radius: 5px; font-size: 11px; font-weight: 600; }
.level--critical { background: rgba(215, 0, 21, 0.1); color: var(--red); }
.level--high { background: rgba(178, 80, 0, 0.1); color: var(--orange); }
.level--medium { background: rgba(180, 130, 0, 0.1); color: #8a6100; }
.level--low { background: var(--fill); color: var(--text-2); }
.pager { display: flex; justify-content: flex-end; margin-top: 14px; }
.inline-error { padding: 10px 12px; margin-bottom: 12px; border: 1px solid rgba(215, 0, 21, 0.18); border-radius: 8px; background: rgba(215, 0, 21, 0.05); color: var(--red); font-size: 12.5px; }
.skeleton-list { display: flex; flex-direction: column; gap: 10px; }
.skeleton-row { height: 52px; border-radius: 8px; background: var(--fill); animation: pulse 1.4s ease-in-out infinite; }
@keyframes pulse { 50% { opacity: 0.55; } }
.drawer-head { display: flex; gap: 10px; align-items: center; }
.drawer-title { margin: 14px 0 4px; font-size: 22px; font-weight: 700; letter-spacing: -0.03em; }
.subhead { margin: 22px 0 8px; font-size: 13px; font-weight: 600; }
.drawer-text { margin: 0; color: var(--text-2); font-size: 13px; line-height: 1.7; white-space: pre-wrap; }
.evidence-block { margin: 0; padding: 12px; border: 1px solid var(--line); border-radius: 8px; background: var(--surface-2); color: var(--text-2); font-size: 11px; line-height: 1.6; white-space: pre-wrap; word-break: break-word; }
:deep(.el-table__row) { cursor: pointer; }
</style>
