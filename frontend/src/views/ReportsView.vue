<template>
  <section>
    <header class="page-head">
      <div class="page-head__main">
        <p class="page-kicker">工作区</p>
        <h1 class="page-title">报告</h1>
        <p class="page-sub">{{ pageSub }}</p>
      </div>
      <div class="page-head__actions">
        <el-button :icon="Refresh" :loading="activeTab === 'scan' ? loading : ai.loading" @click="refreshActive">刷新</el-button>
        <!-- 「生成报告」只属于扫描报告：AI 任务报告由任务 finalize 自动生成，不允许手工补。 -->
        <el-button
          v-if="activeTab === 'scan'"
          type="primary"
          :icon="DocumentAdd"
          data-test="open-generate"
          @click="openGenerate"
        >
          生成报告
        </el-button>
      </div>
    </header>

    <!-- 报告面 A：两个 tab，各自独立的载/错/空三态 -->
    <div class="report-switch">
      <el-radio-group v-model="activeTab" size="small" data-test="report-tab-group">
        <el-radio-button value="scan" data-test="report-tab-scan">扫描报告</el-radio-button>
        <el-radio-button value="ai" data-test="report-tab-ai">AI 任务报告</el-radio-button>
      </el-radio-group>
    </div>

    <section v-if="activeTab === 'scan'" class="surface surface-pad" data-test="scan-report-panel">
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
        <span class="toolbar__count">{{ loading && !rows.length ? '…' : error ? '—' : `${total} 份报告` }}</span>
      </div>

      <!-- P9/N-28：载态 / 错态 / 空态 / 列表 四选一（v-if / v-else-if 互斥）。 -->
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

    <section v-else class="surface surface-pad" data-test="ai-report-panel">
      <div class="toolbar">
        <el-input
          v-model="ai.keyword"
          placeholder="搜索任务目标或报告标题"
          clearable
          :prefix-icon="Search"
          style="width: 260px"
          @keyup.enter="searchAi"
          @clear="searchAi"
        />
        <el-button @click="searchAi">搜索</el-button>
        <span class="toolbar__count">{{ ai.loading && !ai.items.length ? '…' : ai.error ? '—' : `${ai.total} 份 AI 任务报告` }}</span>
      </div>

      <!-- 与扫描 tab 完全独立的一组三态：AI 接口挂掉不影响扫描报告，反之亦然。 -->
      <div v-if="ai.loading" class="skeleton-list" data-test="ai-report-loading">
        <div v-for="i in 5" :key="i" class="skeleton-row"></div>
      </div>
      <div v-else-if="ai.error" class="state-notice" role="alert" data-test="ai-report-error">
        <div class="state-notice__body">
          <strong class="state-notice__title">AI 任务报告加载失败</strong>
          <p class="state-notice__text" data-test="ai-report-error-text">{{ ai.error }}</p>
        </div>
        <el-button type="primary" size="small" :loading="ai.loading" data-test="ai-report-retry" @click="loadAiReports(true)">重试</el-button>
      </div>
      <div v-else-if="!ai.items.length" class="empty-state" data-test="ai-report-empty">
        <span class="empty-state__icon"><el-icon><Document /></el-icon></span>
        <p class="empty-state__title">还没有 AI 任务报告</p>
        <p class="empty-state__text">任务结束后由后端自动生成，不需要手工补生成。</p>
        <div class="empty-state__actions">
          <el-button type="primary" @click="$router.push('/ai-scan')">去发起 AI 扫描</el-button>
          <el-button @click="$router.push('/tasks')">查看任务</el-button>
        </div>
      </div>
      <el-table v-else :data="ai.items" style="width: 100%" row-key="reportId" @row-click="openAiReport">
        <el-table-column label="报告类型" width="150">
          <template #default="{ row }">
            <span class="ai-kind">{{ reportKindLabel(row.kind) }}</span>
            <span v-if="isIncompleteKind(row.kind) && (row.finalReason || row.final_reason)" class="cell-sub">
              {{ row.finalReason || row.final_reason }}
            </span>
          </template>
        </el-table-column>
        <el-table-column label="任务" min-width="240">
          <template #default="{ row }">
            <div class="cell-main">{{ row.title || row.targetUrl || '未命名任务' }}</div>
            <div class="cell-sub">任务 #{{ row.taskId || '—' }} · {{ shortId(row.reportId) }}</div>
          </template>
        </el-table-column>
        <el-table-column label="生成时间" width="170">
          <template #default="{ row }">{{ formatTime(row.createdAt) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="230">
          <template #default="{ row }">
            <el-button link type="primary" data-test="ai-report-preview" @click.stop="openAiReport(row)">预览</el-button>
            <el-button link data-test="ai-report-md" @click.stop="downloadAiReport(row)">下载 md</el-button>
            <el-button link data-test="ai-report-pdf" @click.stop="exportAiPdf(row)">PDF</el-button>
          </template>
        </el-table-column>
      </el-table>
      <div v-if="ai.total > ai.size" class="pager">
        <el-pagination
          :current-page="ai.page"
          :page-size="ai.size"
          :total="ai.total"
          layout="prev, pager, next"
          background
          @current-change="aiPageChange"
        />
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

    <!-- AI 任务报告预览：正文渲染复用 TaskReportPanel（markdown + DOMPurify），不写第二套。 -->
    <el-drawer v-model="aiDrawerOpen" :with-header="false" size="920px" class="report-drawer" data-test="ai-report-drawer">
      <div class="report-head">
        <div class="report-head__main">
          <p class="report-eyebrow">AI 任务报告</p>
          <h2 class="report-title">{{ aiCenter.title || '任务报告' }}</h2>
          <p v-if="aiMeta" class="report-meta">{{ aiMeta }}</p>
        </div>
        <div class="row report-actions">
          <el-button size="small" type="primary" data-test="ai-drawer-md" @click="downloadAiReport(aiCenter)">下载 md</el-button>
          <el-button size="small" data-test="ai-drawer-pdf" @click="exportAiPdf(aiCenter)">导出 PDF</el-button>
          <el-button size="small" text :icon="Close" aria-label="关闭" @click="aiDrawerOpen = false" />
        </div>
      </div>
      <div v-if="aiCurrentDegraded" class="report-degraded" data-test="ai-report-degraded">
        PDF 由降级路径生成：AI 服务当时不可用，正文可能不含 AI 摘要，请以证据为准。
      </div>
      <div class="ai-report-body">
        <TaskReportPanel
          :report="aiPanelReport"
          :loading="aiContentLoading"
          :error="aiContentError"
          :task-id="aiCurrentTaskId"
          @retry="loadAiContent"
          @refresh="loadAiContent"
        />
      </div>
    </el-drawer>

    <el-dialog v-model="generateOpen" title="生成报告" width="560px" :close-on-click-modal="false">
      <el-form label-position="top">
        <el-form-item label="扫描任务">
          <el-select
            v-model="selectedTaskId"
            remote
            filterable
            :remote-method="searchScanTasks"
            :loading="tasksLoading"
            placeholder="输入任务名或目标搜索，或从最近的任务中选择"
            style="width: 100%"
            popper-class="generate-task-dropdown"
            data-test="generate-task"
            @visible-change="bindTaskScroll"
          >
            <el-option
              v-for="task in scanTasks"
              :key="task.id"
              :label="taskOptionLabel(task)"
              :value="task.id"
              :disabled="isTaskBlocked(task)"
              data-test="generate-task-option"
            >
              <span class="option-main">{{ taskOptionLabel(task) }}</span>
              <span v-if="isTaskBlocked(task)" class="option-note" data-test="generate-task-option-note">
                已停止且没有产生结果，等引擎回执后再试
              </span>
            </el-option>
            <template #empty>
              <p class="select-empty" data-test="generate-task-empty">
                {{ tasksLoading ? '加载中…' : '没有匹配的扫描任务' }}
              </p>
            </template>
          </el-select>
          <!-- N-28 / A1-9：下拉失败不再吞成空数组，给 inline-error + 重试 -->
          <div v-if="taskError" class="inline-error" role="alert" data-test="generate-task-error">
            <span>{{ taskError }}</span>
            <el-button link type="primary" data-test="generate-task-retry" @click="loadScanTasks(true)">重试</el-button>
          </div>
          <div v-else-if="hasMoreTasks" class="task-more">
            <el-button link type="primary" data-test="generate-task-more" @click="loadMoreScanTasks">
              加载更多任务（已载 {{ scanTasks.length }} / {{ tasksTotal }}）
            </el-button>
          </div>
          <p v-if="blockedCount" class="field-help field-help--warn" data-test="generate-task-hint">
            已停止且没有产生结果的任务已置灰（{{ blockedCount }} 个）：等引擎回执后再试。
          </p>
          <div v-if="selectedTask" class="field-help" data-test="generate-task-selected">已选：{{ taskOptionLabel(selectedTask) }}</div>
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
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { ArrowRight, Close, Document, DocumentAdd, Download, Printer, Refresh, Search } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import request from '@/utils/request'
import { listScanTasks } from '@/api/scan'
import { content as fetchTaskReportContent, download as downloadTaskReport, list as listTaskReports, pdf as fetchTaskReportPdf } from '@/api/taskReports'
import { formatTime } from '@/utils/taskState'
import TaskReportPanel from '@/components/TaskReportPanel.vue'

const TASK_PAGE_SIZE = 20

/* ---------------- 扫描报告（原有逻辑，行为不变） ---------------- */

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

/* ---------------- 两个 tab ---------------- */

const activeTab = ref('scan')
const pageSub = computed(() =>
  activeTab.value === 'scan'
    ? '扫描任务的报告，按时间倒序排列。可以预览、下载 HTML 或导出 PDF。'
    : 'AI 任务在任务结束后自动生成的报告。可以预览 markdown、下载 md 或导出 PDF。'
)

/* ---------------- AI 任务报告（task_report） ---------------- */

const ai = reactive({
  loaded: false,
  loading: false,
  error: '',
  items: [],
  total: 0,
  page: 1,
  size: 20,
  keyword: ''
})

const aiDrawerOpen = ref(false)
const aiCenter = ref(null)
const aiContent = ref('')
const aiContentLoading = ref(false)
const aiContentError = ref('')
const aiDegraded = ref({})

const aiMeta = computed(() => {
  const row = aiCenter.value
  if (!row) return ''
  const bits = []
  if (row.taskId) bits.push(`任务 #${row.taskId}`)
  if (row.kind) bits.push(reportKindLabel(row.kind))
  if (row.createdAt) bits.push(formatTime(row.createdAt))
  return bits.join(' · ')
})

const aiCurrentTaskId = computed(() => (aiCenter.value?.taskId ? String(aiCenter.value.taskId) : ''))
const aiCurrentDegraded = computed(() => Boolean(aiCenter.value && aiDegraded.value[String(aiCenter.value.reportId)]))

/** 交给 TaskReportPanel 的对象：只有 markdown 正文走它的 marked + DOMPurify 渲染。 */
const aiPanelReport = computed(() => {
  const row = aiCenter.value
  if (!row) return null
  return {
    reportId: row.reportId,
    taskId: aiCurrentTaskId.value,
    kind: row.kind,
    finalReason: row.finalReason || row.final_reason || '',
    createdAt: row.createdAt,
    markdown: aiContent.value
  }
})

function isIncompleteKind(kind) {
  return String(kind || '').trim().toLowerCase() === 'incomplete'
}

function reportKindLabel(kind) {
  const value = String(kind || '').trim().toLowerCase()
  if (value === 'final') return '完整报告（final）'
  if (value === 'incomplete') return '未完成报告（incomplete）'
  return value || '类型未知'
}

async function loadAiReports(reset = false) {
  if (reset) ai.page = 1
  ai.loading = true
  ai.error = ''
  try {
    const res = await listTaskReports({ page: ai.page, size: ai.size, keyword: ai.keyword })
    if (res && res.code != null && Number(res.code) !== 200) {
      throw new Error(res.message || res.msg || `AI 报告接口返回 code=${res.code}`)
    }
    ai.items = Array.isArray(res?.data?.items) ? res.data.items : []
    ai.total = Number(res?.data?.total || 0)
    ai.loaded = true
  } catch (e) {
    ai.items = []
    ai.total = 0
    ai.error = e?.message || 'AI 任务报告加载失败'
  } finally {
    ai.loading = false
  }
}

function refreshActive() {
  if (activeTab.value === 'scan') return load()
  return loadAiReports(true)
}

function searchAi() {
  ai.page = 1
  loadAiReports()
}

function aiPageChange(next) {
  const page = Number(next)
  ai.page = Number.isFinite(page) && page > 0 ? page : 1
  loadAiReports()
}

function shortId(id) {
  return String(id || '').slice(0, 12)
}

async function openAiReport(row) {
  aiCenter.value = row || null
  aiContent.value = ''
  aiContentError.value = ''
  aiDrawerOpen.value = true
  await loadAiContent()
}

async function loadAiContent() {
  const row = aiCenter.value
  if (!row?.reportId) {
    aiContentError.value = '报告 ID 缺失，无法加载正文'
    return
  }
  aiContentLoading.value = true
  aiContentError.value = ''
  try {
    const res = await fetchTaskReportContent(row.reportId)
    aiContent.value = typeof res === 'string' ? res : res?.data || ''
  } catch (e) {
    aiContent.value = ''
    aiContentError.value = e?.message || '报告内容加载失败'
  } finally {
    aiContentLoading.value = false
  }
}

async function downloadAiReport(row) {
  if (!row?.reportId) return
  try {
    const res = await downloadTaskReport(row.reportId)
    await saveBlobData(toBlob(res), `task-report-${row.reportId}.md`)
  } catch (e) {
    ElMessage.error(e?.message || '下载失败')
  }
}

async function exportAiPdf(row) {
  if (!row?.reportId) return
  try {
    const { blob, degraded } = await fetchTaskReportPdf(row.reportId)
    const data = toBlob(blob, 'application/pdf')
    if (!data.size) {
      ElMessage.error('PDF 内容为空，请稍后重试')
      return
    }
    await saveBlobData(data, `task-report-${row.reportId}.pdf`)
    if (degraded) {
      aiDegraded.value = { ...aiDegraded.value, [String(row.reportId)]: true }
      ElMessage.warning('AI 服务不可用，本次 PDF 为降级生成（可对照页面标注 degraded）')
    } else {
      ElMessage.success('已开始下载 PDF')
    }
  } catch (e) {
    ElMessage.error(e?.message || 'PDF 导出失败')
  }
}

// 只有真正切到 AI tab 才拉数据：扫描报告页不该因为 AI 接口不可用而多一次失败请求。
watch(activeTab, (tab) => {
  if (tab !== 'ai' || ai.loaded || ai.loading) return
  loadAiReports(true)
})

/* ---------------- 生成报告（扫描报告） ---------------- */

const generateOpen = ref(false)
const generating = ref(false)
const tasksLoading = ref(false)
const scanTasks = ref([])
const tasksTotal = ref(0)
const taskPage = ref(1)
const taskKeyword = ref('')
const taskError = ref('')
const templates = ref([])
const selectedTaskId = ref(null)
const selectedTemplateId = ref(null)
const defaultTemplate = ref(null)

/** 扫描任务状态中文文案：与 ScanTasksView 保持同一套口径。 */
const SCAN_STATUS_LABELS = {
  PENDING: '等待',
  WAITING: '等待中',
  RUNNING: '执行中',
  FINISHED: '已完成',
  FAILED: '失败',
  STOPPED: '已停止'
}

function scanStatusLabel(status) {
  return SCAN_STATUS_LABELS[status] || status || '未知状态'
}

function taskOptionLabel(task) {
  if (!task) return ''
  return `#${task.id} · ${task.taskName || task.target || '未命名任务'}（${scanStatusLabel(task.status)}）`
}

/** 任务是否已有可用结果：优先看计数，其次看 result_json 是否为空壳。 */
function taskHasResult(task) {
  if (!task) return false
  if (Number(task.vulnCount) > 0 || Number(task.resultCount) > 0) return true
  const raw = task.resultJson
  if (raw == null || raw === '') return false
  if (typeof raw === 'object') return Object.keys(raw).length > 0
  const text = String(raw).trim()
  if (!text || text === '{}' || text === 'null' || text === '[]') return false
  try {
    const parsed = JSON.parse(text)
    if (parsed && typeof parsed === 'object') return Object.keys(parsed).length > 0
    return parsed != null
  } catch {
    // 不是 JSON 但确实有内容，按"有结果"处理，避免误伤
    return true
  }
}

/** 已停止且没有结果：选择前置灰 + 说明，不让用户点了才报错。 */
function isTaskBlocked(task) {
  return task?.status === 'STOPPED' && !taskHasResult(task)
}

const blockedCount = computed(() => scanTasks.value.filter((task) => isTaskBlocked(task)).length)
const hasMoreTasks = computed(() => scanTasks.value.length < tasksTotal.value)
const selectedTask = computed(() => scanTasks.value.find((task) => String(task.id) === String(selectedTaskId.value)) || null)

let taskScrollWrap = null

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

/** 扫描任务下拉：远程搜索 + 分页（每页 20），失败出 inline-error 而不是空下拉。 */
async function loadScanTasks(reset = false) {
  if (reset) taskPage.value = 1
  tasksLoading.value = true
  taskError.value = ''
  try {
    const res = await listScanTasks(
      { pageNum: taskPage.value, pageSize: TASK_PAGE_SIZE, keyword: taskKeyword.value || undefined },
      { silent: true }
    )
    const records = Array.isArray(res?.data?.records) ? res.data.records : []
    tasksTotal.value = Number(res?.data?.total || 0)
    scanTasks.value = reset ? records : [...scanTasks.value, ...records]
    if (reset) {
      const first = scanTasks.value.find((task) => !isTaskBlocked(task))
      selectedTaskId.value = first?.id ?? null
    }
  } catch (e) {
    if (reset) {
      scanTasks.value = []
      tasksTotal.value = 0
      selectedTaskId.value = null
    }
    taskError.value = e?.message || '扫描任务加载失败，请检查扫描任务接口。'
  } finally {
    tasksLoading.value = false
  }
}

function searchScanTasks(query) {
  taskKeyword.value = String(query || '').trim()
  return loadScanTasks(true)
}

function loadMoreScanTasks() {
  if (tasksLoading.value || !hasMoreTasks.value) return
  taskPage.value += 1
  return loadScanTasks(false)
}

function bindTaskScroll(visible) {
  if (!visible) return
  nextTick(() => {
    const wrap = document.querySelector('.generate-task-dropdown .el-select-dropdown__wrap')
    if (!wrap || taskScrollWrap === wrap) return
    unbindTaskScroll()
    taskScrollWrap = wrap
    wrap.addEventListener('scroll', onTaskScroll)
  })
}

function onTaskScroll(event) {
  const el = event?.currentTarget || event?.target
  if (!el) return
  if (el.scrollTop + el.clientHeight >= el.scrollHeight - 12) loadMoreScanTasks()
}

function unbindTaskScroll() {
  if (!taskScrollWrap) return
  taskScrollWrap.removeEventListener('scroll', onTaskScroll)
  taskScrollWrap = null
}

async function openGenerate() {
  generateOpen.value = true
  selectedTemplateId.value = defaultTemplate.value?.id ?? null
  if (!templates.value.length) loadTemplates()
  taskKeyword.value = ''
  await loadScanTasks(true)
}

async function generate() {
  if (!selectedTaskId.value) {
    ElMessage.warning('请选择扫描任务')
    return
  }
  if (isTaskBlocked(selectedTask.value)) {
    ElMessage.warning('已停止且没有产生结果，等引擎回执后再试')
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

/* ---------------- 扫描报告预览 / 下载 ---------------- */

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

function toBlob(data, type) {
  if (data instanceof Blob) return data
  return new Blob([data ?? ''], type ? { type } : undefined)
}

async function saveBlobData(blob, filename) {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  link.click()
  URL.revokeObjectURL(url)
}

async function saveBlob(path, filename) {
  const res = await request.get(path, { responseType: 'blob', silent: true, timeout: 60000 })
  await saveBlobData(toBlob(res), filename)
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

onBeforeUnmount(unbindTaskScroll)
</script>

<style scoped>
.report-switch { margin-bottom: 14px; }
.toolbar { display: flex; align-items: center; gap: 8px; margin-bottom: 14px; flex-wrap: wrap; }
.toolbar__hint { color: var(--text-3); font-size: 12px; }
.toolbar__count { margin-left: auto; color: var(--text-3); font-size: 12px; }
.cell-main { color: var(--text); font-size: 13px; font-weight: 550; }
.cell-sub { margin-top: 2px; color: var(--text-3); font-size: 11px; }
.ai-kind {
  display: inline-block;
  padding: 2px 8px;
  border: 1px solid var(--line);
  border-radius: 5px;
  color: var(--text-2);
  font-size: 11px;
}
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
.report-degraded {
  margin-bottom: 12px;
  padding: 9px 12px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: var(--fill);
  color: var(--text-2);
  font-size: 12.5px;
}
.ai-report-body { padding-bottom: 8px; }
.skeleton-line { height: 12px; border-radius: 6px; background: var(--fill); margin-bottom: 14px; animation: pulse 1.4s ease-in-out infinite; }
:deep(.report-drawer .el-drawer__body) { padding: 22px 26px; }
.field-help { margin-top: 5px; color: var(--text-3); font-size: 11.5px; }
.field-help--warn { color: var(--red); }
.inline-error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  width: 100%;
  margin-top: 6px;
  padding: 8px 11px;
  border: 1px solid rgba(215, 0, 21, 0.18);
  border-radius: 8px;
  background: rgba(215, 0, 21, 0.05);
  color: var(--red);
  font-size: 12.5px;
  flex-wrap: wrap;
}
.task-more { margin-top: 4px; }
.option-main { display: block; }
.option-note { display: block; color: var(--text-3); font-size: 11px; line-height: 1.4; }
.select-empty { margin: 0; padding: 10px 12px; color: var(--text-3); font-size: 12px; }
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
