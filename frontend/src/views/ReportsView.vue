<template>
  <section>
    <header class="page-head">
      <div class="page-head__main">
        <p class="page-kicker">工作区</p>
        <h1 class="page-title">报告</h1>
        <p class="page-sub">任务生成的报告，按时间倒序排列。</p>
      </div>
      <div class="page-head__actions">
        <el-button :icon="Refresh" :loading="loading" @click="load">刷新</el-button>
      </div>
    </header>

    <section class="surface surface-pad">
      <div class="toolbar">
        <el-input
          v-model="keyword"
          placeholder="搜索报告名称"
          clearable
          :prefix-icon="Search"
          style="width: 260px"
          @keyup.enter="search"
          @clear="search"
        />
        <el-button @click="search">搜索</el-button>
        <span class="toolbar__count">{{ total }} 份报告</span>
      </div>

      <div v-if="error" class="inline-error">{{ error }}</div>
      <div v-if="loading" class="skeleton-list">
        <div v-for="i in 5" :key="i" class="skeleton-row"></div>
      </div>
      <div v-else-if="!rows.length" class="empty-state">
        <span class="empty-state__icon"><el-icon><Document /></el-icon></span>
        <p class="empty-state__title">还没有报告</p>
        <p class="empty-state__text">任务完成或停止后，报告会出现在这里。</p>
        <div class="empty-state__actions">
          <el-button @click="$router.push('/tasks')">查看任务</el-button>
        </div>
      </div>
      <el-table v-else :data="rows" style="width: 100%" row-key="id" @row-click="openReport">
        <el-table-column prop="reportName" label="报告" min-width="260">
          <template #default="{ row }">
            <div class="cell-main">{{ row.reportName || row.title || '未命名报告' }}</div>
            <div class="cell-sub">任务 #{{ row.taskId || '—' }}</div>
          </template>
        </el-table-column>
        <el-table-column prop="createTime" label="生成时间" width="160">
          <template #default="{ row }">{{ formatTime(row.createTime || row.createdAt) }}</template>
        </el-table-column>
        <el-table-column label="" width="48">
          <template #default><el-icon class="muted"><ArrowRight /></el-icon></template>
        </el-table-column>
      </el-table>
      <div v-if="total > pageSize" class="pager">
        <el-pagination v-model:current-page="pageNum" :page-size="pageSize" :total="total" layout="prev, pager, next" background @current-change="load" />
      </div>
    </section>

    <el-drawer v-model="drawerOpen" title="报告" size="720px">
      <div class="report-head">
        <h2 class="report-title">{{ reportTitle }}</h2>
        <el-button size="small" :icon="Printer" @click="printReport">打印</el-button>
      </div>
      <iframe
        v-if="reportHtml"
        class="report-frame"
        :srcdoc="reportHtml"
        sandbox="allow-same-origin"
        title="报告内容"
      ></iframe>
      <div v-else class="empty-state">
        <p class="empty-state__text">报告内容为空</p>
      </div>
    </el-drawer>
  </section>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { ArrowRight, Document, Printer, Refresh, Search } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import request from '@/utils/request'
import { formatTime } from '@/utils/taskState'

const rows = ref([])
const total = ref(0)
const pageNum = ref(1)
const pageSize = 20
const keyword = ref('')
const loading = ref(false)
const error = ref('')
const drawerOpen = ref(false)
const reportHtml = ref('')
const reportTitle = ref('')

async function load() {
  loading.value = true
  error.value = ''
  try {
    const res = await request.get('/reports', {
      params: { pageNum: pageNum.value, pageSize, keyword: keyword.value || undefined }
    })
    rows.value = res.data?.records || []
    total.value = Number(res.data?.total || 0)
  } catch (e) {
    rows.value = []
    error.value = e?.message || '报告加载失败'
  } finally {
    loading.value = false
  }
}

function search() {
  pageNum.value = 1
  load()
}

async function openReport(row) {
  reportTitle.value = row.reportName || row.title || '报告'
  reportHtml.value = ''
  drawerOpen.value = true
  try {
    const res = await request.get(`/reports/${row.id}/content`, { responseType: 'text' })
    reportHtml.value = typeof res === 'string' ? res : res?.data || ''
  } catch (e) {
    ElMessage.error(e?.message || '报告内容加载失败')
  }
}

function printReport() {
  const frame = document.querySelector('.report-frame')
  frame?.contentWindow?.print?.()
}

onMounted(load)
</script>

<style scoped>
.toolbar { display: flex; align-items: center; gap: 8px; margin-bottom: 14px; flex-wrap: wrap; }
.toolbar__count { margin-left: auto; color: var(--text-3); font-size: 12px; }
.cell-main { color: var(--text); font-size: 13px; font-weight: 550; }
.cell-sub { margin-top: 2px; color: var(--text-3); font-size: 11px; }
.pager { display: flex; justify-content: flex-end; margin-top: 14px; }
.inline-error { padding: 10px 12px; margin-bottom: 12px; border: 1px solid rgba(215, 0, 21, 0.18); border-radius: 8px; background: rgba(215, 0, 21, 0.05); color: var(--red); font-size: 12.5px; }
.skeleton-list { display: flex; flex-direction: column; gap: 10px; }
.skeleton-row { height: 52px; border-radius: 8px; background: var(--fill); animation: pulse 1.4s ease-in-out infinite; }
@keyframes pulse { 50% { opacity: 0.55; } }
.report-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; margin-bottom: 14px; }
.report-title { margin: 0; font-size: 22px; font-weight: 700; letter-spacing: -0.03em; }
.report-frame { width: 100%; height: calc(100vh - 180px); border: 1px solid var(--line); border-radius: 8px; background: #fff; }
:deep(.el-table__row) { cursor: pointer; }
</style>
