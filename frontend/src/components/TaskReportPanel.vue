<template>
  <section class="report-panel">
    <header class="report-head">
      <div>
        <h3 class="section-title">报告</h3>
        <p class="section-sub">任务结束后由后端生成，Markdown 预览。</p>
      </div>
      <div class="report-actions">
        <el-button size="small" :loading="loading" @click="$emit('refresh')">刷新</el-button>
        <el-button size="small" type="primary" :disabled="!source" data-test="report-download" @click="download">
          下载 Markdown
        </el-button>
        <el-button
          size="small"
          type="primary"
          :loading="pdfLoading"
          :disabled="!source"
          data-test="report-pdf"
          @click="exportPdf"
        >
          导出 PDF
        </el-button>
      </div>
    </header>

    <div v-if="error" class="inline-error" role="alert" data-test="report-error">
      <span>{{ error }}</span>
      <el-button link type="primary" @click="$emit('retry')">重试</el-button>
    </div>

    <div v-if="loading && !source" class="report-skeleton">
      <div v-for="i in 5" :key="i" class="skeleton-row"></div>
    </div>

    <div v-else-if="!source && !error" class="empty-state" data-test="report-empty">
      <span class="empty-state__icon"><el-icon><Document /></el-icon></span>
      <p class="empty-state__title">报告将在任务结束后生成</p>
      <p class="empty-state__text">任务进入 finalizing 后，报告会在这里以阅读版式显示。</p>
    </div>

    <template v-else-if="source">
      <div class="report-meta">
        <span class="tag" data-test="report-kind">{{ reportKindLabel }}</span>
        <span v-if="isIncomplete" class="small" data-test="report-incomplete-reason">
          {{ report?.finalReason || report?.final_reason || '未完成原因未记录' }}
        </span>
        <span class="mono small">{{ report?.reportId || '—' }}</span>
        <span class="small">{{ formatTime(report?.createdAt) }}</span>
      </div>
      <article class="report-reader" data-test="report-body">
        <div v-if="html" class="markdown-body" v-html="html"></div>
        <pre v-else>{{ source }}</pre>
      </article>
    </template>
  </section>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { Document } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { formatTime } from '@/utils/taskState'
import { getTaskReportPdf } from '@/api/tasks'

const props = defineProps({
  report: { type: Object, default: null },
  loading: { type: Boolean, default: false },
  error: { type: String, default: '' },
  taskId: { type: String, default: '' }
})
defineEmits(['retry', 'refresh'])

const html = ref('')
const pdfLoading = ref(false)

/** P5：报告 PDF 导出（后端渲染，带鉴权与归属校验）；失败时给出明确提示。 */
async function exportPdf() {
  const taskId = props.taskId || props.report?.taskId
  if (!taskId || pdfLoading.value) return
  pdfLoading.value = true
  try {
    const data = await getTaskReportPdf(taskId)
    const blob = data instanceof Blob ? data : new Blob([data], { type: 'application/pdf' })
    if (!blob.size) {
      ElMessage.error('报告 PDF 为空，请先生成报告')
      return
    }
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = `report-${taskId}.pdf`
    document.body.appendChild(link)
    link.click()
    document.body.removeChild(link)
    URL.revokeObjectURL(url)
    ElMessage.success('已开始导出 PDF')
  } catch {
    ElMessage.error('PDF 导出失败：报告可能尚未生成或服务暂不可用')
  } finally {
    pdfLoading.value = false
  }
}

const source = computed(() => {
  if (!props.report) return ''
  return props.report.markdown || props.report.content || ''
})

const reportKindLabel = computed(() => {
  const kind = String(props.report?.kind || '').trim().toLowerCase()
  if (kind === 'final') return '完整报告（final）'
  if (kind === 'incomplete') return '未完成报告（incomplete）'
  return kind ? kind : '类型未知'
})
const isIncomplete = computed(() => String(props.report?.kind || '').trim().toLowerCase() === 'incomplete')

watch(
  () => [props.report?.markdown, props.report?.content],
  async () => {
    html.value = ''
    if (!source.value) return
    try {
      const [{ marked }, { default: DOMPurify }] = await Promise.all([import('marked'), import('dompurify')])
      const raw = typeof marked.parse === 'function' ? marked.parse(source.value) : marked(source.value)
      html.value = DOMPurify.sanitize(raw)
    } catch {
      html.value = ''
    }
  },
  { immediate: true }
)

function download() {
  if (!source.value) return
  try {
    const blob = new Blob([source.value], { type: 'text/markdown;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = `task-${props.taskId || props.report?.taskId || 'report'}.md`
    document.body.appendChild(link)
    link.click()
    document.body.removeChild(link)
    URL.revokeObjectURL(url)
    ElMessage.success('已开始下载报告')
  } catch {
    ElMessage.error('下载失败，请稍后重试')
  }
}
</script>

<style scoped>
.report-panel {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.report-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}

.report-actions {
  display: flex;
  gap: 8px;
}

.report-meta {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.tag {
  padding: 2px 8px;
  border: 1px solid var(--line);
  border-radius: 5px;
  color: var(--text-2);
  font-size: 10.5px;
}

.report-reader {
  padding: 20px 22px;
  border: 1px solid var(--line);
  border-radius: var(--radius);
  background: var(--surface-2);
}

.report-reader pre {
  margin: 0;
  color: var(--text);
  font-family: var(--font);
  font-size: 13px;
  line-height: 1.75;
  white-space: pre-wrap;
  word-break: break-word;
}

.markdown-body {
  color: var(--text);
  font-size: 13.5px;
  line-height: 1.75;
}

.markdown-body :deep(h1),
.markdown-body :deep(h2),
.markdown-body :deep(h3) {
  margin: 22px 0 10px;
  letter-spacing: -0.02em;
}

.markdown-body :deep(h1) { font-size: 20px; }
.markdown-body :deep(h2) { font-size: 16.5px; }
.markdown-body :deep(h3) { font-size: 14.5px; }

.markdown-body :deep(p) {
  margin: 0 0 10px;
}

.markdown-body :deep(ul),
.markdown-body :deep(ol) {
  margin: 0 0 12px;
  padding-left: 20px;
}

.markdown-body :deep(code) {
  padding: 1px 5px;
  border-radius: 4px;
  background: var(--fill);
  font-family: var(--mono);
  font-size: 12px;
}

.markdown-body :deep(pre) {
  padding: 12px;
  overflow-x: auto;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface);
}

.markdown-body :deep(table) {
  width: 100%;
  border-collapse: collapse;
  margin: 0 0 12px;
  font-size: 12.5px;
}

.markdown-body :deep(th),
.markdown-body :deep(td) {
  padding: 7px 10px;
  border: 1px solid var(--line);
  text-align: left;
}

.markdown-body :deep(th) {
  background: var(--surface);
  font-weight: 600;
}

.report-skeleton {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.skeleton-row {
  height: 36px;
  border-radius: var(--radius-sm);
  background: var(--fill);
  animation: pulse 1.4s ease-in-out infinite;
}

.inline-error {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 9px 12px;
  border: 1px solid rgba(215, 0, 21, 0.18);
  border-radius: var(--radius-sm);
  background: rgba(215, 0, 21, 0.05);
  color: var(--red);
  font-size: 12.5px;
}

@keyframes pulse {
  50% { opacity: 0.55; }
}
</style>
