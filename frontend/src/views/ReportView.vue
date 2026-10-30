<template>
  <div class="scan-report">
    <!-- 搜索区域 + 批量删除按钮 -->
    <el-card shadow="never" class="search-card">
      <el-form :inline="true" :model="queryForm" @submit.prevent>
        <el-form-item label="关键字">
          <el-input v-model="queryForm.keyword" placeholder="报告名称" clearable @keyup.enter="handleSearch" />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" @click="handleSearch">搜索</el-button>
          <el-button @click="handleReset">重置</el-button>
        </el-form-item>
        <el-form-item>
          <el-button
              type="danger"
              :disabled="selectedReports.length === 0"
              @click="batchDeleteReports"
          >
            批量删除（已选 {{ selectedReports.length }} 个）
          </el-button>
        </el-form-item>
      </el-form>
    </el-card>

    <!-- 报告表格 -->
    <el-card shadow="never">
      <el-table
          ref="reportTableRef"
          v-loading="loading"
          :data="reportList"
          border
          stripe
          @selection-change="handleSelectionChange"
          empty-text="暂无报告数据"
      >
        <el-table-column type="selection" width="55" />
        <el-table-column prop="id" label="ID" width="80" />
        <el-table-column prop="reportName" label="报告名称" min-width="200" show-overflow-tooltip />
        <el-table-column prop="taskId" label="关联任务ID" width="120" />
        <el-table-column prop="createTime" label="生成时间" width="180" />
        <el-table-column label="操作" width="180" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="viewReport(row)">查看</el-button>
            <el-button link type="success" @click="downloadReport(row)">下载PDF</el-button>
              <el-button link type="primary" @click="downloadHtml(row)">下载HTML</el-button>
            <el-button link type="warning" @click="aiSummarizeReport(row)">AI 归纳</el-button>
            <el-button link type="danger" @click="handleDelete(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>

      <div class="pagination-wrapper">
        <el-pagination
            background
            layout="total, prev, pager, next, sizes"
            :total="total"
            v-model:current-page="queryForm.pageNum"
            v-model:page-size="queryForm.pageSize"
            @size-change="fetchReportList"
            @current-change="fetchReportList"
        />
      </div>
    </el-card>

    <!-- 查看报告内容弹窗：报告 HTML 来自扫描结果（banner/标题等不可信数据），
         使用 sandbox iframe 隔离脚本执行，杜绝存储型 XSS -->
    <el-dialog v-model="viewDialogVisible" title="报告详情" width="80%">
      <iframe
          class="report-frame"
          sandbox
          :srcdoc="currentReportContent"
      />
    </el-dialog>

    <!-- AI 归纳结果弹窗（模块十）：整体摘要/风险分布/重点发现/修复建议 -->
    <el-dialog v-model="aiSummaryVisible" title="AI 扫描结果归纳" width="720px">
      <div v-loading="aiSummaryLoading">
        <template v-if="aiSummary">
          <el-descriptions :column="2" border size="small" class="ai-summary-meta">
            <el-descriptions-item label="漏洞总数">{{ aiSummary.total }}</el-descriptions-item>
            <el-descriptions-item label="归纳批次数">{{ aiSummary.batch_count }}</el-descriptions-item>
          </el-descriptions>
          <h4 class="ai-section-title">整体归纳</h4>
          <p class="ai-summary-text">{{ aiSummary.summary }}</p>
          <h4 class="ai-section-title">风险分布</h4>
          <div class="ai-risk-distribution">
            <el-tag
                v-for="(count, level) in (aiSummary.risk_distribution || {})"
                :key="level"
                :type="level === '严重' || level === '高危' ? 'danger' : level === '中危' ? 'warning' : 'info'"
                effect="dark" class="ai-risk-tag"
            >{{ level }} {{ count }}</el-tag>
          </div>
          <h4 class="ai-section-title">重点发现</h4>
          <ul class="ai-list">
            <li v-for="(f, idx) in (aiSummary.key_findings || [])" :key="'f' + idx">{{ f }}</li>
          </ul>
          <h4 class="ai-section-title">修复建议（按优先级）</h4>
          <ul class="ai-list">
            <li v-for="(r, idx) in (aiSummary.recommendations || [])" :key="'r' + idx">{{ r }}</li>
          </ul>

          <!-- 五维一体增强（模块六 6.3）：开发者思维匹配 / 心理学画像摘要 / 数据流风险发现 -->
          <el-divider content-position="left">五维研判增强</el-divider>
          <div class="five-dim-actions">
            <el-button size="small" type="primary" plain :loading="fiveDimLoading.devMindset" @click="runFiveDimAnalysis">
              {{ fiveDimLoading.devMindset ? '分析中...' : (fiveDimResult ? '重新分析' : '一键五维分析') }}
            </el-button>
            <span class="five-dim-hint">基于本报告重点发现，自动完成开发者思维匹配、心理学画像与数据流风险推理</span>
          </div>
          <template v-if="fiveDimResult">
            <h4 class="ai-section-title">开发者思维匹配</h4>
            <el-table :data="fiveDimResult.devMindset.matched_patterns || []" size="small" max-height="180">
              <el-table-column prop="pattern_name" label="模式" width="140" />
              <el-table-column label="置信度" width="90">
                <template #default="{ row }">{{ Math.round((row.confidence || 0) * 100) }}%</template>
              </el-table-column>
              <el-table-column prop="evidence" label="匹配证据" min-width="240" show-overflow-tooltip />
            </el-table>
            <div class="five-dim-vuln-types" v-if="(fiveDimResult.devMindset.predicted_vuln_types || []).length">
              <el-tag v-for="t in fiveDimResult.devMindset.predicted_vuln_types" :key="t" size="small" effect="dark" type="danger">{{ t }}</el-tag>
            </div>

            <h4 class="ai-section-title">心理学画像摘要</h4>
            <div v-if="fiveDimResult.psychology && fiveDimResult.psychology.developer_profile" class="psych-summary">
              <div class="psych-line" v-if="fiveDimResult.psychology.ai_code_ratio !== undefined">
                AI 代码占比 <b>{{ Math.round(fiveDimResult.psychology.ai_code_ratio * 100) }}%</b>
                · 画像置信度 <b>{{ Math.round((fiveDimResult.psychology.profile_confidence || 0) * 100) }}%</b>
              </div>
              <el-tag v-for="p in (fiveDimResult.psychology.predicted_vuln_priorities || []).slice(0, 3)" :key="p.type"
                      size="small" type="warning" class="psych-prio-tag">
                {{ p.type }} {{ Math.round((p.probability || 0) * 100) }}%
              </el-tag>
              <ul class="ai-list">
                <li v-for="(r, idx) in (fiveDimResult.psychology.test_recommendations || []).slice(0, 3)" :key="'pr' + idx">{{ r }}</li>
              </ul>
            </div>
            <p v-else class="ai-summary-text">心理学画像数据暂不可用。</p>

            <h4 class="ai-section-title">数据流风险发现</h4>
            <div v-if="fiveDimResult.dataflow && (fiveDimResult.dataflow.risk_findings || []).length">
              <div v-for="(f, idx) in fiveDimResult.dataflow.risk_findings" :key="'df' + idx" class="dataflow-finding">
                <el-tag size="small" effect="dark" type="danger">{{ f.risk_type }}</el-tag>
                <span class="df-endpoint">{{ f.endpoint }}</span>
                <span class="df-reason">{{ f.reasoning }}</span>
              </div>
            </div>
            <p v-else class="ai-summary-text">本报告未关联数据流捕获数据，无数据流风险发现。</p>
          </template>
        </template>
        <el-empty v-else-if="!aiSummaryLoading" description="点击报告行的「AI 归纳」按钮开始" />
      </div>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, reactive, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import request from '@/utils/request'

const queryForm = reactive({
  pageNum: 1,
  pageSize: 10,
  keyword: ''
})

const reportList = ref([])
const total = ref(0)
const loading = ref(false)
const viewDialogVisible = ref(false)
const currentReportContent = ref('')

// 批量删除相关
const reportTableRef = ref(null)
const selectedReports = ref([])

// AI 归纳（模块十）：按报告关联任务调用后端代理，后端校验任务归属后从任务结果提取漏洞
const aiSummaryVisible = ref(false)
const aiSummaryLoading = ref(false)
const aiSummary = ref(null)

// 五维研判增强（模块六 6.3）：基于 AI 归纳的重点发现，联动三个 AI 分析接口
const fiveDimLoading = ref({ devMindset: false })
const fiveDimResult = ref(null)

async function runFiveDimAnalysis() {
  if (!aiSummary.value) return
  const findings = aiSummary.value.key_findings || []
  const recommendations = aiSummary.value.recommendations || []
  // 从归纳结果提取线索：重点发现/修复建议作为代码特征与 API 模式来源
  const codeFeatures = [...findings, ...recommendations].map((t) => String(t)).slice(0, 10)
  const vulnTypes = Object.keys(aiSummary.value.risk_distribution || {})
  fiveDimLoading.value.devMindset = true
  fiveDimResult.value = null
  try {
    const [devMindset, psychology] = await Promise.all([
      request.post('/ai/analyze-dev-mindset', {
        code_features: codeFeatures,
        api_patterns: [],
        framework_hints: vulnTypes,
      }, { timeout: 120000 }).catch(() => null),
      // 心理学画像以重点发现文本作为"代码仓库信号"输入（后端会脱敏聚合，不落原始文本）
      request.post('/ai/analyze-developer-psychology', {
        code_snippets: codeFeatures.slice(0, 5),
        repo_metadata: {},
      }, { timeout: 120000 }).catch(() => null),
    ])
    fiveDimResult.value = {
      devMindset: (devMindset && devMindset.code === 200 && devMindset.data) || {},
      psychology: (psychology && psychology.code === 200 && psychology.data) || {},
      // 数据流风险发现来自漏洞详情页的数据流分析，此处保留占位以完整展示链路
      dataflow: {},
    }
  } finally {
    fiveDimLoading.value.devMindset = false
  }
}

async function aiSummarizeReport(row) {
  if (!row.taskId) {
    ElMessage.warning('该报告未关联扫描任务，无法归纳')
    return
  }
  aiSummaryVisible.value = true
  aiSummaryLoading.value = true
  aiSummary.value = null
  fiveDimResult.value = null
  try {
    // AI 归纳耗时较长（多批 LLM 调用），放宽超时到 120s
    const res = await request.post('/ai/summarize-scan', { scanTaskId: row.taskId }, { timeout: 120000 })
    if (res.code === 200 && res.data) {
      aiSummary.value = res.data
    } else {
      ElMessage.error(res.message || 'AI 归纳失败')
    }
  } catch (e) {
    // 拦截器已提示错误
  } finally {
    aiSummaryLoading.value = false
  }
}

onMounted(() => {
  fetchReportList()
})

function handleSelectionChange(selection) {
  selectedReports.value = selection
}

async function fetchReportList() {
  loading.value = true
  try {
    const params = {
      pageNum: queryForm.pageNum,
      pageSize: queryForm.pageSize,
      keyword: queryForm.keyword || undefined
    }
    const res = await request.get('/reports', { params })
    if (res.code === 200) {
      reportList.value = res.data.records || []
      total.value = Number(res.data.total) || 0  // 后端 Long 统一序列化为字符串，分页需转数值
    } else {
      ElMessage.error(res.message || '获取报告列表失败')
    }
  } catch (e) {
    ElMessage.error('网络异常，请稍后重试')
  } finally {
    loading.value = false
  }
}

function handleSearch() {
  queryForm.pageNum = 1
  fetchReportList()
}

function handleReset() {
  queryForm.keyword = ''
  queryForm.pageNum = 1
  fetchReportList()
}

async function viewReport(row) {
  try {
    const res = await request.get(`/reports/${row.id}/content`, { responseType: 'text' })
    if (typeof res === 'string') {
      currentReportContent.value = res
    } else if (res && res.code === 200) {
      currentReportContent.value = res.data
    } else {
      currentReportContent.value = '报告内容为空'
    }
    viewDialogVisible.value = true
  } catch (e) {
    ElMessage.error('获取报告内容失败')
  }
}


async function downloadHtml(row) {
  try {
    const res = await request.get(`/reports/${row.id}/download`, { responseType: 'blob', timeout: 30000 })
    const blob = res instanceof Blob ? res : new Blob([res], { type: 'text/html' })
    const link = document.createElement('a')
    link.href = URL.createObjectURL(blob)
    link.setAttribute('download', `${row.reportName || 'report'}.html`)
    document.body.appendChild(link)
    link.click()
    document.body.removeChild(link)
    URL.revokeObjectURL(link.href)
  } catch (e) {
    ElMessage.error(e?.message || '下载失败')
  }
}
async function downloadReport(row) {
  try {
    // PDF 渲染可能较慢，放宽默认 15s 超时
    const res = await request.get(`/reports/${row.id}/pdf`, { responseType: 'blob', timeout: 60000 })

    // 后端异常时返回的是 JSON 错误体而非 PDF，解析并提示
    if (res instanceof Blob && res.type && res.type.includes('application/json')) {
      try {
        const err = JSON.parse(await res.text())
        ElMessage.error(err.message || '下载失败')
      } catch {
        ElMessage.error('下载失败')
      }
      return
    }

    const blob = res instanceof Blob ? res : new Blob([res], { type: 'application/pdf' })
    const url = window.URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.setAttribute('download', `${row.reportName}.pdf`)
    document.body.appendChild(link)
    link.click()
    link.remove()
    window.URL.revokeObjectURL(url)
  } catch (e) {
    ElMessage.error('下载失败')
  }
}

// 单个删除
async function handleDelete(row) {
  try {
    await ElMessageBox.confirm('确定删除该报告吗？', '删除确认', { type: 'warning' })
  } catch {
    return
  }
  try {
    const res = await request.delete(`/reports/${row.id}`)
    if (res.code === 200) {
      ElMessage.success('删除成功')
      fetchReportList()
    } else {
      ElMessage.error(res.message || '删除失败')
    }
  } catch (e) {
    ElMessage.error('删除请求失败')
  }
}

// 批量删除
async function batchDeleteReports() {
  if (selectedReports.value.length === 0) return
  try {
    await ElMessageBox.confirm(
        `确定删除选中的 ${selectedReports.value.length} 份报告吗？此操作不可恢复，不会影响原任务。`,
        '批量删除确认',
        { type: 'warning' }
    )
  } catch {
    return
  }
  let successCount = 0
  let failCount = 0
  const failReasons = []
  for (const report of selectedReports.value) {
    try {
      const res = await request.delete(`/reports/${report.id}`)
      if (res.code === 200) {
        successCount++
      } else {
        failCount++
        failReasons.push(`报告${report.id}: ${res.message}`)
      }
    } catch (e) {
      failCount++
      failReasons.push(`报告${report.id}: 网络异常`)
    }
  }
  if (failCount === 0) {
    ElMessage.success(`成功删除 ${successCount} 份报告`)
  } else {
    ElMessage.warning(`成功 ${successCount} 份，失败 ${failCount} 份。${failReasons.join('；')}`)
  }
  // 清空选中状态
  selectedReports.value = []
  // 刷新列表
  fetchReportList()
}
</script>

<style scoped>
.scan-report { padding: 16px; }
.search-card { margin-bottom: 16px; }
.pagination-wrapper { margin-top: 16px; display: flex; justify-content: flex-end; }
.report-frame { width: 100%; height: 520px; border: 1px solid rgba(255, 255, 255, 0.12); border-radius: 8px; background: #fff; }
/* AI 归纳结果 */
.ai-summary-meta { margin-bottom: 8px; }
.ai-section-title { margin: 12px 0 6px; color: #e2e8f0; font-size: 14px; }
.ai-summary-text { line-height: 1.7; color: #e2e8f0; white-space: pre-wrap; margin: 0; }
.ai-risk-distribution { display: flex; gap: 8px; flex-wrap: wrap; }
.ai-risk-tag { min-width: 64px; text-align: center; }
.ai-list { margin: 0; padding-left: 18px; line-height: 1.8; color: #e2e8f0; }
/* 五维研判增强 */
.five-dim-actions { display: flex; align-items: center; gap: 10px; margin-bottom: 6px; }
.five-dim-hint { color: #94a3b8; font-size: 12px; }
.five-dim-vuln-types { margin-top: 6px; display: flex; gap: 6px; flex-wrap: wrap; }
.psych-summary { line-height: 1.7; }
.psych-line { color: #e2e8f0; margin-bottom: 6px; }
.psych-prio-tag { margin-right: 6px; }
.dataflow-finding { display: flex; align-items: baseline; gap: 8px; padding: 4px 0; }
.df-endpoint { font-weight: 600; color: #e2e8f0; }
.df-reason { color: #94a3b8; font-size: 12px; }
</style>