<template>
  <!-- 数据流分析面板（模块三）：捕获请求 → 关键词标注 → AI 数据流推理 -->
  <div class="dataflow-panel">
    <!-- 扫描任务自动捕获的数据流与 AI 推理结果（优先展示，人工可粘贴补充） -->
    <template v-if="autoResult">
      <el-divider content-position="left">
        扫描任务自动分析
        <el-tag size="small" type="success" effect="dark" style="margin-left: 8px;">
          {{ autoResult.capture_enabled ? 'Playwright 已捕获' : '离线注入捕获' }}
        </el-tag>
      </el-divider>
      <el-table v-if="autoFindings.length" :data="autoFindings" size="small" max-height="260">
        <el-table-column prop="endpoint" label="接口" min-width="180" />
        <el-table-column prop="risk_type" label="风险类型" width="130">
          <template #default="{ row }">
            <el-tag size="small" effect="dark" type="danger">{{ row.risk_type }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="param" label="参数" width="110" />
        <el-table-column label="置信度" width="90">
          <template #default="{ row }">
            <el-tag size="small" type="warning">{{ Math.round((row.confidence || 0) * 100) }}%</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="reasoning" label="AI 推理" min-width="220" show-overflow-tooltip />
        <el-table-column prop="test_suggestion" label="测试建议" min-width="180" show-overflow-tooltip />
      </el-table>
      <el-empty v-else description="扫描任务自动推理未发现数据流风险" :image-size="50" />
      <div class="auto-hint">以上为扫描任务自动捕获（{{ autoResult.keywords_count ?? 0 }} 个业务关键词标注）与 AI 数据流推理结果；下方可人工粘贴请求补充分析。</div>
    </template>

    <el-form v-if="!readonly" label-width="90px" size="small">
      <el-form-item label="捕获请求">
        <el-input v-model="requestsText" type="textarea" :rows="8"
                  placeholder="粘贴浏览器捕获的 Fetch/XHR 请求列表（JSON 数组）。每条包含 url/method/params/response_body_sample/trigger_page" />
        <div class="hint-row">
          <el-button size="small" plain @click="fillSample">填入示例</el-button>
          <span class="hint">{{ requestCount }} 条请求 · {{ pageSummary }}</span>
        </div>
      </el-form-item>
      <el-form-item label="页面 HTML">
        <el-input v-model="pageHtml" type="textarea" :rows="3" placeholder="可选：页面 HTML 片段，辅助 AI 提取业务关键词" />
      </el-form-item>
      <el-form-item>
        <el-button type="primary" :loading="kwLoading" @click="handleExtractKeywords">1. 提取关键词标注</el-button>
        <el-button type="warning" :loading="aiLoading" :disabled="!keywords.length" @click="handleAnalyzeDataflow">
          2. AI 数据流推理
        </el-button>
      </el-form-item>
    </el-form>

    <!-- 简化版数据流图：页面 → 接口 边列表 -->
    <el-divider content-position="left">数据流图（页面 → 接口）</el-divider>
    <el-table :data="flowEdges" size="small" empty-text="粘贴捕获请求后自动构建" max-height="240">
      <el-table-column prop="from" label="触发页面" width="180" />
      <el-table-column prop="to" label="接口" min-width="220" />
      <el-table-column label="参数" min-width="160">
        <template #default="{ row }">
          <el-tag v-for="(v, k) in row.params" :key="k" size="small" class="param-tag"
                  :type="isResourceId(k) ? 'danger' : 'info'">{{ k }}={{ v }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="status" label="状态" width="70" />
    </el-table>

    <!-- 关键词标注 -->
    <el-divider content-position="left">业务关键词标注</el-divider>
    <el-table v-if="keywords.length" :data="keywords" size="small" max-height="200">
      <el-table-column prop="name" label="关键词" width="140" />
      <el-table-column prop="type" label="类型" width="150">
        <template #default="{ row }">
          <el-tag size="small" :type="keywordTagType(row.type)">{{ keywordTypeLabel(row.type) }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="risk_level" label="风险" width="90">
        <template #default="{ row }">
          <el-tag size="small" effect="dark" :type="riskTagType(row.risk_level)">{{ row.risk_level }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column prop="evidence" label="判定依据" min-width="220" />
    </el-table>
    <el-empty v-else description="点击「提取关键词标注」，AI 将识别资源 ID / 会话凭证等关键参数" :image-size="60" />

    <!-- AI 推理结果 -->
    <template v-if="riskFindings.length">
      <el-divider content-position="left">AI 越权风险推理</el-divider>
      <div v-for="(f, idx) in riskFindings" :key="idx" class="risk-finding">
        <div class="finding-header">
          <el-tag size="small" effect="dark" type="danger">{{ f.risk_type }}</el-tag>
          <span class="finding-endpoint">{{ f.endpoint }}</span>
          <el-tag size="small" type="warning">置信度 {{ Math.round((f.confidence || 0) * 100) }}%</el-tag>
          <el-tag size="small" type="info">参数 {{ f.param }}</el-tag>
        </div>
        <div class="finding-reasoning">{{ f.reasoning }}</div>
        <div class="finding-suggestion">建议：{{ f.test_suggestion }}</div>
      </div>
    </template>
  </div>
</template>

<script setup>
// 数据流分析面板：直接对接后端 AI 代理 /ai/extract-keywords 与 /ai/analyze-dataflow，
// 前端本地先做简化版数据流图（页面 → 接口边表），AI 推理结果附测试建议供黑盒执行。
import { ref, computed } from 'vue'
import { ElMessage } from 'element-plus'
import request from '@/utils/request'

const props = defineProps({
  vulnId: { type: Number, default: null },
  // 扫描任务自动数据流分析结果（vuln_evidence 中 AI_DATAFLOW_FINDING 证据）：
  // { findings: [...risk_findings], keywords_count, capture_enabled }
  autoResult: { type: Object, default: null },
  readonly: { type: Boolean, default: false },
})

const autoFindings = computed(() => (props.autoResult && props.autoResult.findings) || [])

const SAMPLE = JSON.stringify([
  { url: 'http://target.example/api/order/detail?order_id=102', method: 'GET',
    params: { order_id: '102' }, response_status: 200,
    response_body_sample: '{"data":{"order_id":"102","phone":"138****1234"}}', trigger_page: '/order/list' },
  { url: 'http://target.example/api/user/me', method: 'GET',
    params: {}, response_status: 200,
    response_body_sample: '{"data":{"id":9,"token":"***"}}', trigger_page: '/home' },
  { url: 'http://target.example/api/bill/pay?bill_no=B2024001&user_id=9', method: 'POST',
    params: { bill_no: 'B2024001', user_id: '9' }, response_status: 200,
    response_body_sample: '{"ok":true}', trigger_page: '/order/list' },
], null, 2)

const requestsText = ref('')
const pageHtml = ref('')
const kwLoading = ref(false)
const aiLoading = ref(false)
const keywords = ref([])
const riskFindings = ref([])

const parsedRequests = computed(() => {
  try {
    const arr = JSON.parse(requestsText.value || '[]')
    return Array.isArray(arr) ? arr : []
  } catch (e) {
    return []
  }
})
const requestCount = computed(() => parsedRequests.value.length)

// 简化数据流图：按 trigger_page 分组 → 接口（页面 → 接口的有向边）
const flowEdges = computed(() =>
  parsedRequests.value.map((r) => {
    let path = r.url || ''
    try { path = new URL(r.url).pathname } catch (e) { /* 保持原样 */ }
    return {
      from: r.trigger_page || '/',
      to: `${(r.method || 'GET').toUpperCase()} ${path}`,
      params: r.params || {},
      status: r.response_status || '-',
    }
  })
)
const pageSummary = computed(() => {
  const pages = new Set(flowEdges.value.map((e) => e.from))
  return `${pages.size} 个页面`
})

function isResourceId(name) {
  return /(^|_)(id|uid|user_?id|order_?id|no|sn)$/i.test(String(name))
}
function keywordTypeLabel(t) {
  return {
    resource_id: '资源 ID', session_credential: '会话凭证', business_ref: '业务引用',
    state_field: '状态字段', pii: '个人敏感信息', identity_field: '身份字段', other: '其他',
  }[t] || t
}
function keywordTagType(t) {
  return { resource_id: 'danger', session_credential: 'warning', pii: 'danger' }[t] || 'info'
}
function riskTagType(r) {
  return { high: 'danger', medium: 'warning', low: 'info', none: 'info' }[r] || 'info'
}

function fillSample() {
  requestsText.value = SAMPLE
}

async function handleExtractKeywords() {
  if (!parsedRequests.value.length && !pageHtml.value) {
    ElMessage.warning('请先粘贴捕获的请求或页面 HTML')
    return
  }
  kwLoading.value = true
  try {
    const res = await request.post('/ai/extract-keywords', {
      vulnId: props.vulnId || undefined,
      page_html: pageHtml.value,
      js_snippets: [],
      requests: parsedRequests.value,
    }, { timeout: 120000 })
    if (res.code === 200) {
      keywords.value = res.data.keywords || []
      ElMessage.success(`已标注 ${keywords.value.length} 个关键词`)
    }
  } finally {
    kwLoading.value = false
  }
}

async function handleAnalyzeDataflow() {
  if (!parsedRequests.value.length) return
  aiLoading.value = true
  try {
    const res = await request.post('/ai/analyze-dataflow', {
      vulnId: props.vulnId || undefined,
      nodes: [],
      requests: parsedRequests.value,
      keywords: keywords.value,
    }, { timeout: 120000 })
    if (res.code === 200) {
      riskFindings.value = res.data.risk_findings || []
      ElMessage.success(riskFindings.value.length
        ? `AI 推理出 ${riskFindings.value.length} 个风险发现`
        : 'AI 未发现明显风险')
    }
  } finally {
    aiLoading.value = false
  }
}
</script>

<style scoped>
.dataflow-panel { padding: 4px; }
.hint-row { display: flex; align-items: center; gap: 10px; margin-top: 6px; }
.hint { color: var(--el-text-color-secondary); font-size: 12px; }
.param-tag { margin-right: 4px; }
.risk-finding { margin-bottom: 12px; padding: 8px 10px; border: 1px solid rgba(255, 255, 255, 0.08); border-radius: 6px; }
.finding-header { display: flex; align-items: center; gap: 8px; }
.finding-endpoint { font-weight: 600; }
.finding-reasoning { margin-top: 6px; font-size: 12px; line-height: 1.6; }
.finding-suggestion { margin-top: 4px; font-size: 12px; color: var(--el-color-warning); }
.auto-hint { margin: 8px 0 4px; font-size: 12px; color: #94a3b8; line-height: 1.6; }
</style>
