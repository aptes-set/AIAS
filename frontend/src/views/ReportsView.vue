<template>
  <section>
    <header class="page-head">
      <div class="page-head__main">
        <p class="page-kicker">工作区</p>
        <h1 class="page-title">报告</h1>
        <p class="page-sub">扫描任务的报告，按时间倒序排列。可以预览、下载 HTML 或导出 PDF。</p>
      </div>
      <div class="page-head__actions">
        <el-button :icon="Refresh" :loading="loading" @click="load">刷新</el-button>
        <el-button type="primary" :icon="DocumentAdd" data-test="open-generate" @click="openGenerate">生成报告</el-button>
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
        <span v-if="defaultTemplate" class="toolbar__hint">默认模板：{{ defaultTemplate.templateName }}</span>
        <span class="toolbar__count">{{ total }} 份报告</span>
      </div>

      <!-- P9/N-28：载态 / 错态 / 空态 / 列表 四选一（v-if / v-else-if 互斥，不靠 CSS 隐藏）。
           错态下绝不能再渲染"还没有报告"，否则用户以为真的没数据。 -->
      <div v-if="loading" class="skeleton-list" data-test="report-loading">
        <div v-for="i in 5" :key="i" class="skeleton-row"></div>
      </div>
      <div v-else-if="error" class="state-notice" role="alert" data-test="report-error">
        <div class="state-notice__body">
          <strong class="state-notice__title">报告加载失败</strong>
          <p class="state-notice__text" data-test="report-error-text">{{ error }}</p>
        </div>
        <el-button type="primary" size="small" :loading="loading" data-test="report-retry" @click="load">重试</el-button>
      </div>
      <div v-else-if="!rows.length" class="empty-state" data-test="report-empty">
        <span class="empty-state__icon"><el-icon><Document /></el-icon></span>
        <p class="empty-state__title">还没有报告</p>
        <p class="empty-state__text">选一个已完成的扫描任务生成报告，或等任务自动生成。</p>
        <div class="empty-state__actions">
          <el-button type="primary" @click="openGenerate">生成报告</el-button>
          <el-button @click="$router.push('/scans')">查看扫描任务</el-button>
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
        <el-table-column label="操作" width="220">
          <template #default="{ row }">
            <el-button link type="primary" @click.stop="openReport(row)">预览</el-button>
            <el-button link @click.stop="downloadReport(row)">下载</el-button>
            <el-button link @click.stop="exportPdf(row)">PDF</el-button>
          </template>
        </el-table-column>
        <el-table-column label="" width="48">
          <template #default><el-icon class="muted"><ArrowRight /></el-icon></template>
        </el-table-column>
      </el-table>
      <div v-if="total > pageSize" class="pager">
        <el-pagination v-model:current-page="pageNum" :page-size="pageSize" :total="total" layout="prev, pager, next" background @current-change="load" />
      </div>
    </section>

    <el-drawer v-model="drawerOpen" :with-header="false" size="920px" class="report-drawer">
      <div class="report-head">
        <div class="report-head__main">
          <p class="report-eyebrow">扫描报告</p>
          <h2 class="report-title">{{ reportTitle }}</h2>
          <p v-if="reportMeta" class="report-meta">{{ reportMeta }}</p>
        </div>
        <div class="row report-actions">
          <el-button size="small" :icon="Printer" @click="printReport">打印</el-button>
          <el-button size="small" :icon="Download" @click="downloadCurrent">下载</el-button>
          <el-button size="small" :icon="Document" @click="exportCurrentPdf">导出 PDF</el-button>
          <el-button size="small" text :icon="Close" aria-label="关闭" @click="drawerOpen = false" />
        </div>
      </div>
      <div v-if="reportError" class="report-error" data-test="report-drawer-error">
        <span>{{ reportError }}</span>
        <el-button link type="primary" @click="reloadCurrent">重试</el-button>
      </div>
      <div class="report-viewport" data-test="report-paper">
        <iframe
          v-if="reportHtml"
          class="report-frame"
          :srcdoc="reportHtml"
          sandbox="allow-same-origin"
          title="报告内容"
          data-test="report-frame"
        ></iframe>
        <div v-else-if="reportLoading" class="report-skeleton" data-test="report-loading">
          <div class="skeleton-line" style="width: 46%"></div>
          <div class="skeleton-line" style="width: 88%"></div>
          <div class="skeleton-line" style="width: 76%"></div>
        </div>
        <div v-else class="report-empty" data-test="report-empty-paper">
          <p class="empty-state__title">报告内容为空</p>
          <p class="empty-state__text">后端返回了空正文；可以下载 HTML 或导出 PDF 再确认。</p>
        </div>
      </div>
    </el-drawer>

    <el-dialog v-model="generateOpen" title="生成报告" width="560px" :close-on-click-modal="false">
      <el-form label-position="top">
        <el-form-item label="扫描任务">
          <el-select
            v-model="selectedTaskId"
            filterable
            placeholder="选择已完成的扫描任务"
            style="width: 100%"
            :loading="tasksLoading"
            data-test="generate-task"
          >
            <el-option
              v-for="task in scanTasks"
              :key="task.id"
              :label="`#${task.id} · ${task.taskName || task.target || '未命名任务'}（${task.status}）`"
              :value="task.id"
            />
          </el-select>
          <div class="field-help">报告正文由后端按任务结果渲染；任务不存在结果时内容为空。</div>
        </el-form-item>
        <el-form-item label="报告模板">
          <el-select v-model="selectedTemplateId" clearable placeholder="使用当前默认模板" style="width: 100%">
            <el-option v-for="tpl in templates" :key="tpl.id" :label="tpl.templateName" :value="tpl.id" />
          </el-select>
          <div class="field-help">选择其它模板会先把它设为默认模板，再生成报告。</div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="generateOpen = false">取消</el-button>
        <el-button type="primary" :loading="generating" data-test="generate-submit" @click="generate">生成</el-button>
      </template>
    </el-dialog>
  </section>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { ArrowRight, Close, Document, DocumentAdd, Download, Printer, Refresh, Search } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import request from '@/utils/request'
import { listScanTasks } from '@/api/scan'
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
const reportLoading = ref(false)
const reportError = ref('')
const currentReport = ref(null)

const reportMeta = computed(() => {
  const row = currentReport.value
  if (!row) return ''
  const bits = []
  if (row.taskId) bits.push(`任务 #${row.taskId}`)
  if (row.createTime) bits.push(formatTime(row.createTime))
  return bits.join(' · ')
})

const generateOpen = ref(false)
const generating = ref(false)
const tasksLoading = ref(false)
const scanTasks = ref([])
const templates = ref([])
const selectedTaskId = ref(null)
const selectedTemplateId = ref(null)
const defaultTemplate = ref(null)

async function load() {
  loading.value = true
  error.value = ''
  try {
    const res = await request.get('/reports', {
      params: { pageNum: pageNum.value, pageSize, keyword: keyword.value || undefined }
    })
    // 统一 Result 包装：HTTP 200 + code=50000 也算失败（request 拦截器通常已经 reject，
    // 这里再兜一层，避免把错误包装成"空列表 + 空态"骗用户）。
    if (res && res.code != null && Number(res.code) !== 200) {
      throw new Error(res.message || res.msg || `报告接口返回 code=${res.code}`)
    }
    rows.value = res?.data?.records || []
    total.value = Number(res?.data?.total || 0)
  } catch (e) {
    rows.value = []
    total.value = 0
    error.value = e?.message || '报告加载失败'
  } finally {
    loading.value = false
  }
}

function search() {
  pageNum.value = 1
  load()
}

async function loadTemplates() {
  try {
    const res = await request.get('/report-templates', { silent: true })
    templates.value = Array.isArray(res?.data) ? res.data : []
    defaultTemplate.value = templates.value.find((item) => item.isDefault === 1) || null
  } catch {
    templates.value = []
    defaultTemplate.value = null
  }
}

async function openGenerate() {
  generateOpen.value = true
  selectedTemplateId.value = defaultTemplate.value?.id ?? null
  if (!templates.value.length) loadTemplates()
  tasksLoading.value = true
  try {
    const res = await listScanTasks({ pageNum: 1, pageSize: 50 }, { silent: true })
    scanTasks.value = res?.data?.records || []
    selectedTaskId.value = scanTasks.value[0]?.id ?? null
  } catch {
    scanTasks.value = []
  } finally {
    tasksLoading.value = false
  }
}

async function generate() {
  if (!selectedTaskId.value) {
    ElMessage.warning('请选择扫描任务')
    return
  }
  generating.value = true
  try {
    if (selectedTemplateId.value && selectedTemplateId.value !== defaultTemplate.value?.id) {
      try {
        await request.put(`/report-templates/${selectedTemplateId.value}/default`)
        await loadTemplates()
      } catch {
        ElMessage.warning('模板切换失败，按当前默认模板生成')
      }
    }
    const res = await request.post(`/reports/generate/${selectedTaskId.value}`)
    const reportId = res?.data
    generateOpen.value = false
    ElMessage.success('报告已生成')
    await load()
    if (reportId) {
      const created = rows.value.find((item) => String(item.id) === String(reportId))
      await openReport(created || { id: reportId, reportName: '报告' })
    }
  } catch (e) {
    ElMessage.error(e?.message || '报告生成失败')
  } finally {
    generating.value = false
  }
}

async function openReport(row) {
  currentReport.value = row || null
  reportTitle.value = row?.reportName || row?.title || '报告'
  reportHtml.value = ''
  reportError.value = ''
  drawerOpen.value = true
  if (!row?.id) {
    reportError.value = '报告 ID 缺失，无法加载正文'
    return
  }
  reportLoading.value = true
  try {
    const res = await request.get(`/reports/${row.id}/content`, { responseType: 'text' })
    reportHtml.value = typeof res === 'string' ? res : res?.data || ''
  } catch (e) {
    reportHtml.value = ''
    reportError.value = e?.message || '报告内容加载失败'
    ElMessage.error(reportError.value)
  } finally {
    reportLoading.value = false
  }
}

function reloadCurrent() {
  if (currentReport.value?.id) openReport(currentReport.value)
}

async function saveBlob(path, filename) {
  const res = await request.get(path, { responseType: 'blob', silent: true, timeout: 60000 })
  const blob = res instanceof Blob ? res : new Blob([res])
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  link.click()
  URL.revokeObjectURL(url)
}

async function downloadReport(row) {
  try {
    await saveBlob(`/reports/${row.id}/download`, `report_${row.id}.html`)
  } catch (e) {
    ElMessage.error(e?.message || '下载失败')
  }
}

async function exportPdf(row) {
  try {
    await saveBlob(`/reports/${row.id}/pdf`, `report_${row.id}.pdf`)
  } catch (e) {
    ElMessage.error(e?.message || 'PDF 导出失败')
  }
}

function downloadCurrent() {
  if (currentReport.value?.id) downloadReport(currentReport.value)
}

function exportCurrentPdf() {
  if (currentReport.value?.id) exportPdf(currentReport.value)
}

function printReport() {
  const frame = document.querySelector('.report-frame')
  frame?.contentWindow?.print?.()
}

onMounted(async () => {
  await load()
  await loadTemplates()
})
</script>

<style scoped>
.toolbar { display: flex; align-items: center; gap: 8px; margin-bottom: 14px; flex-wrap: wrap; }
.toolbar__hint { color: var(--text-3); font-size: 12px; }
.toolbar__count { margin-left: auto; color: var(--text-3); font-size: 12px; }
.cell-main { color: var(--text); font-size: 13px; font-weight: 550; }
.cell-sub { margin-top: 2px; color: var(--text-3); font-size: 11px; }
.pager { display: flex; justify-content: flex-end; margin-top: 14px; }
/* 错态横条：不再横跨整行（限宽 + 内容换行），按钮跟在文字后面而不是被拉到最后。 */
.state-notice {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  max-width: 640px;
  margin-bottom: 12px;
  padding: 11px 13px;
  border: 1px solid rgba(215, 0, 21, 0.18);
  border-radius: 8px;
  background: rgba(215, 0, 21, 0.05);
  color: var(--red);
  font-size: 12.5px;
  flex-wrap: wrap;
}
.state-notice__body { flex: 1 1 220px; min-width: 0; }
.state-notice__title { display: block; font-size: 12.5px; font-weight: 600; }
.state-notice__text {
  margin: 3px 0 0;
  color: var(--text-2);
  line-height: 1.6;
  overflow-wrap: anywhere;
  word-break: break-word;
}
.skeleton-list { display: flex; flex-direction: column; gap: 10px; }
.skeleton-row { height: 52px; border-radius: 8px; background: var(--fill); animation: pulse 1.4s ease-in-out infinite; }
@keyframes pulse { 50% { opacity: 0.55; } }
.report-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 20px; margin-bottom: 16px; }
.report-head__main { min-width: 0; }
.report-eyebrow { margin: 0 0 4px; color: var(--text-3); font-size: 11px; letter-spacing: 0.08em; text-transform: uppercase; }
.report-title { margin: 0; font-size: 20px; font-weight: 600; letter-spacing: -0.02em; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.report-meta { margin: 6px 0 0; color: var(--text-3); font-size: 12px; font-family: var(--mono); }
.report-actions { flex: 0 0 auto; }
.report-viewport {
  height: calc(100vh - 168px);
  border-radius: 16px;
  background: #f5f5f7;
  box-shadow: inset 0 0 0 1px rgba(0, 0, 0, 0.04);
  overflow: hidden;
  padding: 14px;
}
.report-frame { width: 100%; height: 100%; border: 0; border-radius: 12px; background: #fff; box-shadow: 0 1px 3px rgba(0, 0, 0, 0.06); }
.report-skeleton { height: 100%; border-radius: 12px; background: #fff; padding: 32px; box-shadow: 0 1px 3px rgba(0, 0, 0, 0.06); }
.report-empty {
  display: flex;
  height: 100%;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 4px;
  border-radius: 12px;
  background: #fff;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.06);
}
.report-error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
  padding: 9px 12px;
  border: 1px solid rgba(215, 0, 21, 0.18);
  border-radius: 8px;
  background: rgba(215, 0, 21, 0.05);
  color: var(--red);
  font-size: 12.5px;
}
.skeleton-line { height: 12px; border-radius: 6px; background: var(--fill); margin-bottom: 14px; animation: pulse 1.4s ease-in-out infinite; }
:deep(.report-drawer .el-drawer__body) { padding: 22px 26px; }
.field-help { margin-top: 5px; color: var(--text-3); font-size: 11.5px; }
:deep(.el-table__row) { cursor: pointer; }

/* 窄屏：抽屉全宽后，头部（标题 + 工具条）必须上下堆叠，否则标题会被挤成一列 */
@media (max-width: 480px) {
  .report-head {
    flex-direction: column;
    gap: 10px;
  }
  .report-head__main {
    width: 100%;
  }
  .report-title {
    white-space: normal;
    word-break: break-word;
  }
  .report-actions {
    width: 100%;
    flex-wrap: wrap;
    gap: 6px;
  }
  .report-viewport {
    height: calc(100vh - 240px);
    padding: 8px;
  }
  :deep(.report-drawer .el-drawer__body) {
    padding: 16px 14px;
  }
}
</style>
