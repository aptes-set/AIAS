<template>
  <section class="agent-panel" data-test="agent-panel">
    <div class="section-head">
      <div>
        <h3 class="subhead">执行单元</h3>
        <p class="small muted">来自任务账本的 agent 记录。</p>
      </div>
      <el-button size="small" :loading="loading" data-test="agents-refresh" @click="$emit('retry')">刷新</el-button>
    </div>

    <div v-if="error" class="inline-error" role="alert" data-test="agents-error">
      <span>{{ error }}</span>
      <el-button link type="primary" @click="$emit('retry')">重试</el-button>
    </div>

    <div v-if="loading && !agents.length" class="skeleton-list" data-test="agents-loading">
      <div v-for="i in 2" :key="i" class="skeleton-row"></div>
    </div>

    <div v-else-if="!error && !agents.length" class="empty-inline" data-test="agents-empty">
      暂无执行单元记录。
    </div>

    <div v-else-if="!error" class="agent-list">
      <article
        v-for="agent in rows"
        :key="agent.key"
        class="agent-card"
        data-test="agent-card"
        :data-status="agent.rawStatus"
      >
        <header class="agent-card__head">
          <strong data-test="agent-name">{{ agent.name }}</strong>
          <span class="tag" data-test="agent-role">{{ agent.role }}</span>
          <span class="status" :class="`status--${agent.kind}`" data-test="agent-status">
            <i class="status__dot"></i>{{ agent.statusText }}
          </span>
        </header>
        <dl class="agent-facts">
          <div><dt>执行单元 ID</dt><dd class="mono">{{ agent.id }}</dd></div>
          <div v-if="agent.parentId"><dt>父执行单元</dt><dd class="mono">{{ agent.parentId }}</dd></div>
          <div><dt>创建时间</dt><dd>{{ agent.createdText }}</dd></div>
          <div><dt>结束时间</dt><dd>{{ agent.finishedText }}</dd></div>
          <div v-if="agent.brief"><dt>任务说明</dt><dd>{{ agent.brief }}</dd></div>
          <div><dt>结果摘要</dt><dd data-test="agent-result">{{ agent.resultText }}</dd></div>
          <div v-if="agent.evidenceCount"><dt>证据数</dt><dd>{{ agent.evidenceCount }}</dd></div>
        </dl>
      </article>
    </div>
  </section>
</template>

<script setup>
import { computed } from 'vue'
import { formatTime } from '@/utils/taskState'

const props = defineProps({
  agents: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false },
  error: { type: String, default: '' }
})
defineEmits(['retry'])

const STATUS = {
  queued: { text: '排队中', kind: 'waiting' },
  pending: { text: '排队中', kind: 'waiting' },
  running: { text: '运行中', kind: 'running' },
  partial: { text: '部分完成', kind: 'waiting' },
  paused: { text: '已暂停', kind: 'waiting' },
  waiting_user: { text: '等待输入', kind: 'waiting' },
  done: { text: '已完成', kind: 'done' },
  completed: { text: '已完成', kind: 'done' },
  success: { text: '已完成', kind: 'done' },
  failed: { text: '失败', kind: 'failed' },
  error: { text: '失败', kind: 'failed' },
  cancelled: { text: '已取消', kind: 'stopped' },
  canceled: { text: '已取消', kind: 'stopped' },
  interrupted: { text: '已中断', kind: 'stopped' },
  stopped: { text: '已停止', kind: 'stopped' }
}

function statusOf(raw) {
  const key = String(raw || '').trim().toLowerCase()
  return STATUS[key] || { text: raw ? String(raw) : '未知', kind: 'stopped' }
}

function truncate(text, max = 260) {
  const value = String(text || '').trim()
  if (value.length <= max) return value
  return `${value.slice(0, max)}…`
}

function resultSummary(result) {
  if (result === null || result === undefined || result === '') return '暂无结果摘要'
  let value = result
  if (typeof value === 'string') {
    const trimmed = value.trim()
    if (!trimmed) return '暂无结果摘要'
    if (trimmed.startsWith('{') || trimmed.startsWith('[')) {
      try {
        value = JSON.parse(trimmed)
      } catch {
        return truncate(trimmed)
      }
    } else {
      return truncate(trimmed)
    }
  }
  if (Array.isArray(value)) {
    return value.length ? truncate(value.map((item) => resultSummary(item)).join('；')) : '暂无结果摘要'
  }
  if (typeof value === 'object') {
    const preferred = value.summary ?? value.message ?? value.result ?? value.text ?? value.output
    if (preferred !== undefined && preferred !== null && String(preferred).trim() !== '') {
      return truncate(typeof preferred === 'string' ? preferred : JSON.stringify(preferred))
    }
    const errors = Array.isArray(value.errors) ? value.errors : []
    if (errors.length) return truncate(`错误：${errors.map(String).join('；')}`)
    const text = JSON.stringify(value)
    return text && text !== '{}' ? truncate(text) : '暂无结果摘要'
  }
  return truncate(String(value)) || '暂无结果摘要'
}

function evidenceCountOf(result) {
  if (!result || typeof result !== 'object') return 0
  const ids = result.evidence_ids ?? result.evidenceIds
  return Array.isArray(ids) ? ids.length : 0
}

const rows = computed(() =>
  (Array.isArray(props.agents) ? props.agents : []).map((agent, index) => {
    const rawStatus = agent?.status === null || agent?.status === undefined ? '' : String(agent.status)
    const status = statusOf(rawStatus)
    const result = agent?.result ?? agent?.result_json ?? agent?.resultJson ?? null
    return {
      key: agent?.id || `agent-${index}`,
      id: agent?.id || '执行单元 ID 缺失',
      name: agent?.name || agent?.id || '未命名执行单元',
      role: agent?.role || '未知角色',
      parentId: agent?.parent_agent_id ?? agent?.parentAgentId ?? '',
      brief: agent?.brief || '',
      rawStatus,
      kind: status.kind,
      statusText: status.text,
      createdText: formatTime(agent?.created_at ?? agent?.createdAt),
      finishedText: formatTime(agent?.finished_at ?? agent?.finishedAt),
      resultText: resultSummary(result),
      evidenceCount: evidenceCountOf(result)
    }
  })
)
</script>

<style scoped>
.agent-panel {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.agent-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.agent-card {
  padding: 12px 14px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-2);
}
.agent-card__head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.agent-card__head strong {
  font-size: 13px;
  font-weight: 600;
}
.tag {
  padding: 1px 7px;
  border: 1px solid var(--line);
  border-radius: 5px;
  color: var(--text-2);
  font-size: 10.5px;
}
.agent-facts {
  display: flex;
  flex-direction: column;
  gap: 5px;
  margin: 10px 0 0;
}
.agent-facts > div {
  display: flex;
  gap: 10px;
  align-items: baseline;
}
.agent-facts dt {
  flex: none;
  min-width: 78px;
  color: var(--text-3);
  font-size: 11.5px;
}
.agent-facts dd {
  margin: 0;
  color: var(--text-2);
  font-size: 12px;
  line-height: 1.55;
  white-space: pre-wrap;
  word-break: break-word;
}
.empty-inline {
  padding: 12px 0;
  color: var(--text-3);
  font-size: 12px;
}
.inline-error {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  padding: 8px 10px;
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
  height: 48px;
  border-radius: var(--radius-sm);
  background: var(--fill);
  animation: pulse 1.4s ease-in-out infinite;
}
@keyframes pulse {
  50% { opacity: 0.55; }
}
</style>
