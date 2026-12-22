<template>
  <section class="investigation-panel" data-test="investigation-panel">
    <div v-if="error" class="inline-error" role="alert" data-test="investigation-error">
      <span>{{ error }}</span>
      <el-button link type="primary" data-test="investigation-retry" @click="$emit('retry')">重试</el-button>
    </div>

    <div v-else-if="loading && !hasAny" class="skeleton-list" data-test="investigation-loading">
      <div v-for="i in 3" :key="i" class="skeleton-row"></div>
    </div>

    <template v-else>
      <TaskGraphPanel :graph="investigation?.graph" />

      <section class="inv-section" data-test="hypotheses-section">
        <h3 class="subhead">假设</h3>
        <p v-if="!hypotheses.length" class="empty-inline" data-test="hypotheses-empty">暂无假设记录。</p>
        <ul v-else class="inv-list">
          <li v-for="(item, index) in hypotheses" :key="item.id || `hypothesis-${index}`" class="inv-item" data-test="hypothesis-row">
            <div class="inv-item__head">
              <strong>{{ item.claim || item.title || item.id || '未命名假设' }}</strong>
              <span class="tag">{{ hypothesisStatusLabel(item.status) }}</span>
            </div>
            <div class="inv-item__meta">
              <span v-if="item.dimension">维度：{{ item.dimension }}</span>
              <span>置信度：{{ scoreText(item.confidence) }}</span>
              <span>证据：{{ evidenceIdsOf(item).length ? evidenceIdsOf(item).join(', ') : '无' }}</span>
              <span v-if="item.source">来源：{{ item.source }}</span>
            </div>
          </li>
        </ul>
      </section>

      <section class="inv-section" data-test="attempts-section">
        <h3 class="subhead">工具调用记录</h3>
        <p v-if="!attempts.length" class="empty-inline" data-test="attempts-empty">暂无工具调用记录。</p>
        <ul v-else class="inv-list">
          <li v-for="(item, index) in attempts" :key="item.id || `attempt-${index}`" class="inv-item" data-test="attempt-row">
            <div class="inv-item__head">
              <strong>{{ item.tool || '工具未记录' }}</strong>
              <span class="status" :class="`status--${attemptStatus(item.status).kind}`">
                <i class="status__dot"></i>{{ attemptStatus(item.status).text }}
              </span>
            </div>
            <div class="inv-item__meta">
              <span>目标：{{ item.target || '目标未记录' }}</span>
              <span v-if="item.agent_id">执行单元：{{ item.agent_id }}</span>
              <span>evidence_id：{{ evidenceIdsOf(item).length ? evidenceIdsOf(item).join(', ') : '未关联' }}</span>
              <span>时间：{{ formatTime(item.created_at ?? item.createdAt) }}</span>
              <span v-if="item.content_sha256" class="mono">sha256：{{ shortHash(item.content_sha256) }}</span>
            </div>
            <p v-if="item.error" class="inv-error" data-test="attempt-error">错误：{{ item.error }}</p>
          </li>
        </ul>
      </section>

      <section class="inv-section" data-test="investigation-evidence-section">
        <h3 class="subhead">证据记录</h3>
        <p v-if="!evidence.length" class="empty-inline" data-test="investigation-evidence-empty">暂无证据记录。</p>
        <ul v-else class="inv-list">
          <li v-for="(item, index) in evidence" :key="item.evidence_id || item.id || `evidence-${index}`" class="inv-item" data-test="investigation-evidence-row">
            <div class="inv-item__head">
              <strong>{{ item.type || '证据' }}</strong>
              <span class="mono small">{{ item.evidence_id || item.id || '证据 ID 缺失' }}</span>
            </div>
            <div class="inv-item__meta">
              <span v-if="item.source">来源：{{ item.source }}</span>
              <span v-if="item.agent_id">执行单元：{{ item.agent_id }}</span>
              <span v-if="item.tool_call_id">调用：{{ item.tool_call_id }}</span>
              <span v-if="item.content_sha256" class="mono">sha256：{{ shortHash(item.content_sha256) }}</span>
              <span>时间：{{ formatTime(item.created_at ?? item.createdAt) }}</span>
            </div>
            <p class="inv-summary">{{ item.summary || '（无摘要）' }}</p>
          </li>
        </ul>
      </section>

      <section class="inv-section" data-test="investigation-findings-section">
        <h3 class="subhead">发现</h3>
        <p v-if="!findings.length" class="empty-inline" data-test="investigation-findings-empty">暂无发现记录。</p>
        <ul v-else class="inv-list">
          <li v-for="(item, index) in findings" :key="item.id || `finding-${index}`" class="inv-item" data-test="investigation-finding-row">
            <div class="inv-item__head">
              <strong>{{ item.title || '未命名发现' }}</strong>
              <span class="tag">{{ severityLabel(item.severity) }}</span>
            </div>
            <div class="inv-item__meta">
              <span>AI 结论：{{ aiVerdictLabel(item) }}</span>
              <span>验证级别：{{ verificationLabel(item.verification_level) }}</span>
              <span>证据引用：{{ findingEvidenceIds(item).length ? findingEvidenceIds(item).join(', ') : '无' }}</span>
            </div>
          </li>
        </ul>
      </section>
    </template>
  </section>
</template>

<script setup>
import { computed } from 'vue'
import { formatTime } from '@/utils/taskState'
import TaskGraphPanel from '@/components/TaskGraphPanel.vue'

const props = defineProps({
  investigation: { type: Object, default: () => ({}) },
  loading: { type: Boolean, default: false },
  error: { type: String, default: '' }
})
defineEmits(['retry'])

function listOf(value) {
  return Array.isArray(value) ? value : []
}

const hypotheses = computed(() => listOf(props.investigation?.hypotheses))
const attempts = computed(() => listOf(props.investigation?.attempts))
const evidence = computed(() => listOf(props.investigation?.evidence))
const findings = computed(() => listOf(props.investigation?.findings))
const graphSize = computed(() => {
  const graph = props.investigation?.graph
  if (!graph || typeof graph !== 'object' || Array.isArray(graph)) return 0
  return listOf(graph.nodes).length + listOf(graph.edges).length
})
const hasAny = computed(() =>
  hypotheses.value.length + attempts.value.length + evidence.value.length + findings.value.length + graphSize.value > 0
)

function evidenceIdsOf(item) {
  if (Array.isArray(item?.evidence_ids)) return item.evidence_ids.filter(Boolean).map(String)
  if (typeof item?.evidence_ids === 'string' && item.evidence_ids.trim()) {
    try {
      const parsed = JSON.parse(item.evidence_ids)
      if (Array.isArray(parsed)) return parsed.filter(Boolean).map(String)
    } catch {
      return [item.evidence_ids]
    }
  }
  if (Array.isArray(item?.evidenceIds)) return item.evidenceIds.filter(Boolean).map(String)
  return []
}

function scoreText(value) {
  if (value === null || value === undefined || String(value).trim() === '') return '—'
  const number = Number(value)
  return Number.isFinite(number) ? String(value) : '—'
}

function shortHash(value) {
  const text = String(value || '')
  return text.length > 16 ? `${text.slice(0, 16)}…` : text
}

function hypothesisStatusLabel(status) {
  return {
    open: '假设（待验证）',
    pending: '假设（待验证）',
    verifying: '验证中',
    exhausted: '已穷尽',
    rejected: '已排除',
    dead: '已排除',
    verified: '假设（未独立确认）',
    confirmed: '假设（未独立确认）'
  }[status] || (status ? String(status) : '未知')
}

function attemptStatus(status) {
  const key = String(status || '').trim().toLowerCase()
  if (['success', 'ok', 'succeeded', 'done', 'completed'].includes(key)) return { text: '成功', kind: 'done' }
  if (['error', 'failed', 'failure', 'timeout', 'blocked', 'denied'].includes(key)) return { text: '失败', kind: 'failed' }
  if (['running', 'in_progress', 'pending', 'queued'].includes(key)) return { text: '执行中', kind: 'running' }
  return { text: status ? String(status) : '未知', kind: 'stopped' }
}

function severityLabel(value) {
  const key = String(value || '').trim().toUpperCase()
  return { CRITICAL: '严重', HIGH: '高危', MEDIUM: '中危', LOW: '低危', INFO: '信息' }[key] || '未知'
}

function aiVerdictLabel(item) {
  const value = item?.ai_verdict ?? item?.status
  return value ? String(value) : '未知'
}

function verificationLabel(level) {
  const key = String(level || '').trim().toLowerCase()
  if (key === 'independent_verified') return '独立验证'
  if (key === 'ai_confirmed') return 'AI 结论（未独立验证）'
  if (key === 'critic_only') return '仅 critic 预检'
  if (key === 'candidate') return '候选（未验证）'
  return '未知'
}

function findingEvidenceIds(item) {
  const ids = evidenceIdsOf(item)
  if (ids.length) return ids
  const ref = item?.verification_evidence_ref
  return ref ? [String(ref)] : []
}
</script>

<style scoped>
.investigation-panel {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.inv-section {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.subhead {
  margin: 0;
  font-size: 13px;
  font-weight: 600;
}
.inv-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin: 0;
  padding: 0;
  list-style: none;
}
.inv-item {
  padding: 10px 12px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-2);
}
.inv-item__head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.inv-item__head strong {
  font-size: 12.5px;
  font-weight: 600;
  word-break: break-word;
}
.inv-item__meta {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 14px;
  margin-top: 6px;
  color: var(--text-2);
  font-size: 11.5px;
  line-height: 1.55;
  word-break: break-word;
}
.inv-summary {
  margin: 6px 0 0;
  color: var(--text-2);
  font-size: 12px;
  line-height: 1.55;
  white-space: pre-wrap;
  word-break: break-word;
}
.inv-error {
  margin: 6px 0 0;
  color: var(--red);
  font-size: 11.5px;
  line-height: 1.55;
  white-space: pre-wrap;
  word-break: break-word;
}
.tag {
  padding: 1px 7px;
  border: 1px solid var(--line);
  border-radius: 5px;
  color: var(--text-2);
  font-size: 10.5px;
}
.empty-inline {
  margin: 0;
  padding: 8px 0;
  color: var(--text-3);
  font-size: 12px;
}
.inline-error {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  padding: 9px 11px;
  border: 1px solid rgba(215, 0, 21, 0.18);
  border-radius: var(--radius-sm);
  background: rgba(215, 0, 21, 0.05);
  color: var(--red);
  font-size: 12px;
}
.skeleton-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.skeleton-row {
  height: 44px;
  border-radius: var(--radius-sm);
  background: var(--fill);
  animation: pulse 1.4s ease-in-out infinite;
}
@keyframes pulse {
  50% { opacity: 0.55; }
}
</style>
