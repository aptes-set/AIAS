<template>
  <div class="finding-page">
    <div class="page-header">
      <h2>Finding 管理</h2>
      <p class="subtitle">AI 发现的漏洞（candidate → confirmed / needs_human / false_positive）</p>
    </div>

    <el-card class="filter-card">
      <el-form :inline="true">
        <el-form-item label="任务 ID">
          <el-input v-model.number="filters.taskId" placeholder="如 1001" style="width: 140px" @keyup.enter="loadList" />
        </el-form-item>
        <el-form-item label="严重性">
          <el-select v-model="filters.severity" placeholder="全部" clearable style="width: 130px">
            <el-option label="critical" value="critical" />
            <el-option label="high" value="high" />
            <el-option label="medium" value="medium" />
            <el-option label="low" value="low" />
            <el-option label="info" value="info" />
          </el-select>
        </el-form-item>
        <el-form-item label="状态">
          <el-select v-model="filters.status" placeholder="全部" clearable style="width: 150px">
            <el-option label="candidate" value="candidate" />
            <el-option label="confirmed" value="confirmed" />
            <el-option label="needs_human" value="needs_human" />
            <el-option label="false_positive" value="false_positive" />
          </el-select>
        </el-form-item>
        <el-form-item label="漏洞类型">
          <el-input v-model="filters.vulnType" placeholder="ssti / idor / ..." clearable style="width: 160px" />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" @click="loadList" :loading="loading">查询</el-button>
          <el-button @click="resetFilters">重置</el-button>
        </el-form-item>
      </el-form>
    </el-card>

    <el-card class="table-card">
      <el-table :data="rows" v-loading="loading" stripe style="width: 100%">
        <el-table-column prop="id" label="ID" width="80" />
        <el-table-column prop="vulnType" label="类型" width="120" />
        <el-table-column label="严重性" width="100">
          <template #default="{ row }">
            <el-tag :type="severityType(row.severity)" effect="dark">{{ row.severity }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="title" label="标题" min-width="200" show-overflow-tooltip />
        <el-table-column label="状态" width="130">
          <template #default="{ row }">
            <el-tag :type="statusType(row.status)">{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <!-- 专家视图：置信度 / 位置 / 注入点 / 验证方 / 证据 -->
        <template v-if="isExpert">
          <el-table-column prop="confidence" label="置信度" width="90">
            <template #default="{ row }">{{ row.confidence == null ? '-' : (row.confidence * 100).toFixed(0) + '%' }}</template>
          </el-table-column>
          <el-table-column prop="locationMethod" label="方法" width="80" />
          <el-table-column prop="locationUrl" label="URL" min-width="200" show-overflow-tooltip />
          <el-table-column prop="injectionPoint" label="注入点" width="140" show-overflow-tooltip />
          <el-table-column prop="verifiedBy" label="验证方" width="85" />
          <el-table-column label="证据" width="80">
            <template #default="{ row }">{{ evidenceCount(row.evidenceIds) }}</template>
          </el-table-column>
        </template>
        <el-table-column prop="createTime" label="时间" width="180" />
        <el-table-column label="操作" width="220" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="openDetail(row)">详情</el-button>
            <el-dropdown v-if="row.status === 'candidate' || row.status === 'needs_human'" trigger="click">
              <el-button link type="warning">转换状态</el-button>
              <template #dropdown>
                <el-dropdown-menu>
                  <el-dropdown-item @click="doTransition(row, 'confirmed')">标记已确认</el-dropdown-item>
                  <el-dropdown-item @click="doTransition(row, 'needs_human')" v-if="row.status === 'candidate'">需人工复核</el-dropdown-item>
                  <el-dropdown-item @click="doTransition(row, 'false_positive')" divided>误报</el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
          </template>
        </el-table-column>
      </el-table>
      <el-empty v-if="!loading && rows.length === 0" description="没有 finding" />
      <div class="pager" v-if="page.total > 0">
        <el-pagination
          background
          layout="total, sizes, prev, pager, next"
          :total="page.total"
          v-model:current-page="page.pageNum"
          v-model:page-size="page.pageSize"
          :page-sizes="[10, 20, 50, 100]"
          @current-change="loadList"
          @size-change="onPageSizeChange"
        />
      </div>
    </el-card>

    <el-dialog v-model="detailVisible" :title="isExpert ? 'Finding 详情（专家视图）' : 'Finding 详情'" width="70%">
      <el-descriptions v-if="detail" :column="2" border>
        <el-descriptions-item label="ID">{{ detail.id }}</el-descriptions-item>
        <el-descriptions-item label="任务 ID">{{ detail.taskId }}</el-descriptions-item>
        <el-descriptions-item label="类型">{{ detail.vulnType }}</el-descriptions-item>
        <el-descriptions-item label="严重性">
          <el-tag :type="severityType(detail.severity)" effect="dark">{{ detail.severity }}</el-tag>
        </el-descriptions-item>
        <el-descriptions-item label="状态">
          <el-tag :type="statusType(detail.status)">{{ detail.status }}</el-tag>
        </el-descriptions-item>
        <el-descriptions-item label="置信度">{{ detail.confidence == null ? '-' : (detail.confidence * 100).toFixed(0) + '%' }}</el-descriptions-item>
        <el-descriptions-item label="标题" :span="2">{{ detail.title }}</el-descriptions-item>
        <el-descriptions-item label="位置" :span="2">{{ detail.locationMethod }} {{ detail.locationUrl }}</el-descriptions-item>
        <el-descriptions-item label="描述" :span="2">
          <pre class="pre">{{ detail.description }}</pre>
        </el-descriptions-item>
        <el-descriptions-item label="PoC" :span="2" v-if="detail.pocCurl">
          <pre class="pre">{{ detail.pocCurl }}</pre>
        </el-descriptions-item>
        <el-descriptions-item label="修复建议" :span="2" v-if="detail.fixSuggestion">
          <pre class="pre">{{ detail.fixSuggestion }}</pre>
        </el-descriptions-item>
        <!-- 专家视图字段 -->
        <template v-if="isExpert">
          <el-descriptions-item label="参数" v-if="detail.locationParam">{{ detail.locationParam }}</el-descriptions-item>
          <el-descriptions-item label="注入点" v-if="detail.injectionPoint">{{ detail.injectionPoint }}</el-descriptions-item>
          <el-descriptions-item label="验证方">{{ detail.verifiedBy }}</el-descriptions-item>
          <el-descriptions-item label="证据数">{{ evidenceCount(detail.evidenceIds) }}</el-descriptions-item>
          <el-descriptions-item label="攻击链" :span="2" v-if="hasValue(detail.attackChain)">
            <pre class="pre">{{ prettyJson(detail.attackChain) }}</pre>
          </el-descriptions-item>
          <el-descriptions-item label="证据 ID" :span="2" v-if="hasValue(detail.evidenceIds)">
            <pre class="pre">{{ prettyJson(detail.evidenceIds) }}</pre>
          </el-descriptions-item>
          <el-descriptions-item label="参考" :span="2" v-if="hasValue(detail.referenceUrls)">
            <pre class="pre">{{ prettyJson(detail.referenceUrls) }}</pre>
          </el-descriptions-item>
          <el-descriptions-item label="指纹" :span="2">
            <code>{{ detail.fingerprint }}</code>
          </el-descriptions-item>
          <el-descriptions-item label="创建时间">{{ detail.createTime }}</el-descriptions-item>
        </template>
      </el-descriptions>

      <!-- 五维分析：专家默认折叠，简版不渲染 -->
      <el-collapse v-if="isExpert && detail" v-model="expertCollapse" class="five-dim">
        <el-collapse-item name="five-dim" title="五维分析（数据流 / 开发者心智 / 专家信号 / 心理学 / 假设验证）">
          <div v-for="dim in fiveDims" :key="dim.key" class="dim-row">
            <div class="dim-title">{{ dim.label }}</div>
            <pre class="pre">{{ prettyJson(pickFiveDim(detail, dim.key)) }}</pre>
          </div>
        </el-collapse-item>
      </el-collapse>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { pageFindings, getFinding, transitionFinding } from '@/api/finding'
import { useUserStore } from '@/store/user'

const userStore = useUserStore()
const isExpert = computed(() => userStore.viewMode === 'expert')

const filters = reactive({ taskId: null, severity: '', status: '', vulnType: '' })
const rows = ref([])
const page = reactive({ pageNum: 1, pageSize: 20, total: 0 })
const loading = ref(false)
const detailVisible = ref(false)
const detail = ref(null)
const expertCollapse = ref([])

const fiveDims = [
  { key: 'dataflow', label: '数据流' },
  { key: 'devMindset', label: '开发者心智' },
  { key: 'expertSignal', label: '专家信号' },
  { key: 'psychology', label: '心理学' },
  { key: 'hypothesis', label: '假设验证' },
]

async function loadList() {
  if (!filters.taskId) {
    ElMessage.warning('请填写任务 ID')
    return
  }
  sessionStorage.setItem('finding_task_id', String(filters.taskId))
  loading.value = true
  try {
    const r = await pageFindings(filters.taskId, {
      pageNum: page.pageNum,
      pageSize: page.pageSize,
      severity: filters.severity || undefined,
      status: filters.status || undefined,
      vulnType: filters.vulnType || undefined,
    })
    const payload = r.data || {}
    rows.value = payload.records || []
    page.total = Number(payload.total || 0)
  } catch (e) {
    rows.value = []
    page.total = 0
    ElMessage.error('Finding 列表加载失败：' + (e?.message || '网络错误'))
  } finally {
    loading.value = false
  }
}

function onPageSizeChange() {
  page.pageNum = 1
  loadList()
}

function resetFilters() {
  filters.severity = ''
  filters.status = ''
  filters.vulnType = ''
  page.pageNum = 1
  if (filters.taskId) loadList()
}

function evidenceCount(v) {
  if (v == null) return 0
  if (Array.isArray(v)) return v.length
  if (typeof v === 'object') return Object.keys(v).length
  return 1
}

function pickFiveDim(d, key) {
  // 兼容后端可能的多种承载位置：fiveDim.{key} / {key} / five_dim.{key}
  const aliases = {
    dataflow: ['dataflow', 'dataFlow', 'data_flow'],
    devMindset: ['devMindset', 'dev_mindset', 'developerMindset'],
    expertSignal: ['expertSignal', 'expert_signal', 'signal'],
    psychology: ['psychology', 'psych'],
    hypothesis: ['hypothesis', 'hypothesisVerification', 'verification'],
  }
  const pool = [d?.fiveDim, d?.five_dim, d].filter(Boolean)
  for (const src of pool) {
    for (const k of aliases[key] || [key]) {
      if (src[k] != null && src[k] !== '') return src[k]
    }
  }
  return '暂无数据'
}

async function openDetail(row) {
  try {
    const r = await getFinding(row.taskId, row.id)
    detail.value = r.data
    detailVisible.value = true
  } catch (e) {}
}

async function doTransition(row, toStatus) {
  try {
    await ElMessageBox.confirm(
      `将 finding #${row.id} 从 ${row.status} 转为 ${toStatus}？`,
      '确认状态转换',
      { type: 'warning' }
    )
  } catch {
    return
  }
  try {
    await transitionFinding(row.taskId, row.id, toStatus)
    ElMessage.success('状态已更新')
    loadList()
  } catch (e) {}
}

function severityType(s) {
  return { critical: 'danger', high: 'warning', medium: '', low: 'info', info: 'info' }[s] || ''
}
function statusType(s) {
  return { candidate: 'info', confirmed: 'success', needs_human: 'warning', false_positive: 'info' }[s] || ''
}
function hasValue(v) {
  if (v == null) return false
  if (Array.isArray(v)) return v.length > 0
  if (typeof v === 'object') return Object.keys(v).length > 0
  return String(v).length > 0
}
function prettyJson(v) {
  try { return JSON.stringify(v, null, 2) } catch { return String(v) }
}

onMounted(() => {
  const saved = sessionStorage.getItem('finding_task_id')
  if (saved) {
    filters.taskId = Number(saved)
    loadList()
  }
})
</script>

<style scoped>
.finding-page { padding: 20px; }
.page-header { margin-bottom: 20px; }
.page-header h2 { margin: 0 0 4px; color: #e2e8f0; }
.subtitle { margin: 0; color: #94a3b8; font-size: 13px; }
.filter-card { margin-bottom: 16px; }
.table-card { margin-bottom: 16px; }
.pre {
  margin: 0;
  padding: 8px;
  background: rgba(0, 0, 0, 0.2);
  border-radius: 4px;
  font-size: 12px;
  white-space: pre-wrap;
  word-break: break-all;
  max-height: 300px;
  overflow: auto;
}
code {
  background: rgba(0, 0, 0, 0.2);
  padding: 2px 6px;
  border-radius: 3px;
  font-size: 12px;
}
.five-dim { margin-top: 16px; }
.dim-row { margin-bottom: 12px; }
.dim-title { color: #93c5fd; font-size: 13px; margin-bottom: 4px; }
.pager { display: flex; justify-content: flex-end; margin-top: 14px; }
</style>