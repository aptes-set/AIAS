<template>
  <el-drawer
    v-model="visible"
    title="证据详情"
    size="60%"
    direction="rtl"
    @close="onClose"
  >
    <div class="evidence-drawer">
      <div class="filters">
        <el-input v-model="filter.sessionId" placeholder="会话 ID（可选）" clearable style="width: 200px" />
        <el-input v-model="filter.label" placeholder="标签（可选）" clearable style="width: 200px" />
        <el-button @click="reload" :loading="loading">刷新</el-button>
      </div>

      <el-table :data="rows" v-loading="loading" size="small" border>
        <el-table-column prop="id" label="ID" width="80" />
        <el-table-column prop="method" label="方法" width="80" />
        <el-table-column prop="url" label="URL" show-overflow-tooltip min-width="220" />
        <el-table-column prop="responseStatus" label="状态" width="80" />
        <el-table-column prop="elapsedMs" label="耗时(ms)" width="100" />
        <el-table-column prop="label" label="标签" width="160" show-overflow-tooltip />
        <el-table-column label="操作" width="100" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="showDetail(row)">查看</el-button>
          </template>
        </el-table-column>
      </el-table>

      <div class="pager">
        <el-pagination
          v-model:current-page="page"
          :page-size="size"
          :total="total"
          layout="prev, pager, next, total"
          @current-change="load"
        />
      </div>

      <el-dialog v-model="detailVisible" :title="`证据 #${currentId}`" width="70%" append-to-body>
        <el-tabs v-model="activeTab">
          <el-tab-pane label="请求" name="req">
            <pre class="pre">{{ pretty(current?.requestHeaders) }}</pre>
            <p v-if="current?.requestBody" class="lbl">Body:</p>
            <pre class="pre">{{ current?.requestBody }}</pre>
          </el-tab-pane>
          <el-tab-pane label="响应" name="resp">
            <pre class="pre">{{ pretty(current?.responseHeaders) }}</pre>
            <p v-if="current?.responseBody" class="lbl">Body:</p>
            <pre class="pre">{{ current?.responseBody }}</pre>
            <p v-if="current?.bodyHash" class="lbl">Hash: {{ current.bodyHash }}</p>
          </el-tab-pane>
          <el-tab-pane v-if="current?.tlsInfo || current?.consoleLog" label="其他" name="other">
            <pre class="pre">{{ pretty(current?.tlsInfo) }}</pre>
            <pre class="pre">{{ current?.consoleLog }}</pre>
          </el-tab-pane>
        </el-tabs>
      </el-dialog>
    </div>
  </el-drawer>
</template>

<script setup>
import { ref, watch, computed } from 'vue'
import { ElMessage } from 'element-plus'
import { listHttpExchange } from '@/api/evidence'

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  taskId: { type: [String, Number], default: null },
})
const emit = defineEmits(['update:modelValue'])

const visible = computed({
  get: () => props.modelValue,
  set: (v) => emit('update:modelValue', v),
})

const filter = ref({ sessionId: '', label: '' })
const rows = ref([])
const total = ref(0)
const page = ref(1)
const size = ref(20)
const loading = ref(false)

const detailVisible = ref(false)
const current = ref(null)
const currentId = ref(null)
const activeTab = ref('req')

function pretty(v) {
  if (v == null) return ''
  if (typeof v === 'string') {
    try { return JSON.stringify(JSON.parse(v), null, 2) } catch { return v }
  }
  try { return JSON.stringify(v, null, 2) } catch { return String(v) }
}

async function load() {
  if (!props.taskId) return
  loading.value = true
  try {
    const data = await listHttpExchange({
      taskId: props.taskId,
      sessionId: filter.value.sessionId || undefined,
      label: filter.value.label || undefined,
      page: page.value,
      size: size.value,
    })
    rows.value = data?.records || []
    total.value = Number(data?.total || 0)
  } catch (e) {
    ElMessage.error(e.message || '加载证据失败')
  } finally {
    loading.value = false
  }
}

function reload() { page.value = 1; load() }

function showDetail(row) {
  current.value = row
  currentId.value = row.id
  activeTab.value = 'req'
  detailVisible.value = true
}

function onClose() { rows.value = []; total.value = 0; page.value = 1 }

watch(() => props.modelValue, (v) => { if (v) reload() })
watch(() => props.taskId, () => { if (visible.value) reload() })
</script>

<style scoped>
.evidence-drawer { padding: 0 4px; }
.filters { display: flex; gap: 10px; margin-bottom: 12px; }
.pager { margin-top: 12px; text-align: right; }
.pre {
  background: rgba(5, 9, 16, 0.72);
  border: 1px solid rgba(148, 163, 184, 0.16);
  border-radius: 8px;
  padding: 10px;
  max-height: 360px;
  overflow: auto;
  font-size: 12px;
  color: #cbd5e1;
  white-space: pre-wrap;
  word-break: break-all;
}
.lbl { margin: 8px 0 4px; font-weight: 600; color: #9aa8bd; }
</style>
