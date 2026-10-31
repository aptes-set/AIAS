<template>
  <div class="approval-center" v-loading="loading">
    <el-card shadow="never">
      <div class="ac-header">
        <div>
          <h3>待审批</h3>
          <p>AI 执行高风险动作（命令执行 / 写文件 / 云变更）前会挂起，等待你批准。</p>
        </div>
        <div class="ac-actions">
          <el-switch v-model="autoRefresh" active-text="自动刷新" @change="toggleAuto" />
          <el-button :loading="loading" @click="load">刷新</el-button>
        </div>
      </div>

      <div class="ac-summary" aria-label="Approval queue summary">
        <div><span>PENDING QUEUE</span><strong>{{ rows.length }}</strong></div>
        <div><span>DECISION GATE</span><strong>HUMAN</strong></div>
        <div><span>POLICY MODE</span><strong>ONCE / TASK</strong></div>
        <div><span>REFRESH</span><strong>{{ autoRefresh ? 'AUTO 10S' : 'MANUAL' }}</strong></div>
      </div>

      <el-alert v-if="error" type="error" :closable="false" show-icon :title="error" />

      <el-table v-if="rows.length" :data="rows" size="small" border class="ac-table">
        <el-table-column prop="id" label="ID" width="70" />
        <el-table-column prop="taskId" label="任务" width="90" />
        <el-table-column prop="action" label="动作" width="160" />
        <el-table-column prop="riskLevel" label="风险" width="90">
          <template #default="{ row }">
            <el-tag :type="riskType(row.riskLevel)" effect="plain">{{ row.riskLevel }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="phase" label="阶段" width="120" />
        <el-table-column prop="expiresAt" label="到期" min-width="160" />
        <el-table-column label="操作" width="170" fixed="right">
          <template #default="{ row }">
            <el-button type="primary" link @click="open(row, 'approve')">批准</el-button>
            <el-button type="danger" link @click="open(row, 'reject')">拒绝</el-button>
          </template>
        </el-table-column>
      </el-table>

      <el-empty v-else-if="!loading" description="没有待审批的动作" />
    </el-card>

    <el-dialog v-model="dialogVisible" :title="dialogTitle" width="480px">
      <p class="ac-dialog__hint">{{ dialogHint }}</p>
      <el-radio-group v-if="decision === 'approve'" v-model="scope" class="ac-dialog__scope">
        <el-radio value="once">只批这次</el-radio>
        <el-radio value="task">本任务同类都批</el-radio>
      </el-radio-group>
      <el-input
        v-model="reason"
        type="textarea"
        :rows="3"
        maxlength="512"
        show-word-limit
        placeholder="填写原因（拒绝时必填，会写入审计）"
      />
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="submit">确认</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { decideApproval, listPendingApprovals } from '@/api/approvals'

const rows = ref([])
const loading = ref(false)
const error = ref('')
const autoRefresh = ref(true)
const dialogVisible = ref(false)
const submitting = ref(false)
const reason = ref('')
const current = ref(null)
const decision = ref('approve')
const scope = ref('once')
let timer = null

const dialogTitle = computed(() => (decision.value === 'approve' ? '批准动作' : '拒绝动作'))
const dialogHint = computed(() => {
  if (!current.value) return ''
  return `${current.value.action}（${current.value.riskLevel} 风险，任务 ${current.value.taskId}）`
})

function riskType(level) {
  return { critical: 'danger', high: 'warning', medium: 'info', low: 'success' }[level] || 'info'
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const resp = await listPendingApprovals()
    const data = resp?.data ?? resp ?? []
    rows.value = Array.isArray(data) ? data : []
  } catch (e) {
    error.value = `加载失败：${e?.message || e}`
    rows.value = []
  } finally {
    loading.value = false
  }
}

function open(row, kind) {
  current.value = row
  decision.value = kind
  reason.value = ''
  scope.value = 'once'
  dialogVisible.value = true
}

async function submit() {
  if (!current.value) return
  if (decision.value === 'reject' && !reason.value.trim()) {
    ElMessage.warning('拒绝必须填写原因')
    return
  }
  submitting.value = true
  try {
    await decideApproval(current.value.id, decision.value, reason.value.trim(), scope.value)
    ElMessage.success(decision.value === 'approve' ? '已批准' : '已拒绝')
    dialogVisible.value = false
    await load()
  } catch (e) {
    ElMessage.error(`提交失败：${e?.message || e}`)
  } finally {
    submitting.value = false
  }
}

function startTimer() {
  stopTimer()
  timer = setInterval(load, 10000)
}

function stopTimer() {
  if (timer) {
    clearInterval(timer)
    timer = null
  }
}

function toggleAuto(value) {
  if (value) startTimer()
  else stopTimer()
}

onMounted(() => {
  load()
  if (autoRefresh.value) startTimer()
})

onBeforeUnmount(stopTimer)
</script>

<style scoped>
.approval-center {
  padding: 16px;
}
.ac-header {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
  margin-bottom: 12px;
}
.ac-header h3 {
  margin: 0 0 4px;
}
.ac-header p {
  margin: 0;
  color: var(--el-text-color-secondary);
  font-size: 13px;
}
.ac-actions {
  display: flex;
  align-items: center;
  gap: 12px;
}
.ac-table {
  margin-top: 8px;
}
.ac-dialog__hint {
  margin: 0 0 12px;
  color: var(--el-text-color-secondary);
}
</style>
