<template>
  <Transition name="drawer">
    <aside
      v-if="open && node"
      class="evidence-drawer"
      role="complementary"
      aria-label="证据抽屉"
      data-test="evidence-drawer"
      tabindex="-1"
      @keydown.esc="$emit('close')"
    >
      <header class="drawer-head">
        <div class="drawer-head__main">
          <p class="page-kicker">证据详情</p>
          <h2 class="section-title">{{ title }}</h2>
          <div class="drawer-head__meta">
            <span class="status" :class="`status--${statusKind}`">
              <i class="status__dot"></i>{{ statusLabel }}
            </span>
            <span class="tag">{{ node.dimension || 'hypothesis' }}</span>
            <span class="small">证据 {{ evidenceIds.length }} 条</span>
          </div>
        </div>
        <button type="button" class="drawer-close" aria-label="关闭证据抽屉" @click="$emit('close')">
          <el-icon><Close /></el-icon>
        </button>
      </header>

      <dl class="drawer-facts">
        <div>
          <dt>置信度</dt>
          <dd>{{ confidenceText }}</dd>
        </div>
        <div>
          <dt>状态</dt>
          <dd>{{ statusLabel }}</dd>
        </div>
        <div>
          <dt>节点 ID</dt>
          <dd class="mono">{{ shortId(node.id) }}</dd>
        </div>
      </dl>

      <h3 class="subhead">证据</h3>
      <p v-if="!evidenceIds.length" class="small drawer-empty">
        该节点还没有证据。
      </p>
      <article v-for="id in evidenceIds" :key="id" class="evidence-item" data-test="evidence-item">
        <div class="row-between">
          <strong>{{ detailOf(id)?.data?.type || '证据' }}</strong>
          <span class="mono small">{{ shortId(id) }}</span>
        </div>
        <div v-if="detailOf(id)?.loading" class="evidence-loading">读取证据详情…</div>
        <template v-else-if="detailOf(id)?.data">
          <p v-if="detailOf(id).data.source" class="small evidence-source">
            来源 <span class="mono">{{ detailOf(id).data.source }}</span>
          </p>
          <p class="evidence-summary">{{ detailOf(id).data.summary || '（无摘要）' }}</p>
          <pre v-if="payloadText(detailOf(id).data)" class="evidence-payload">{{ payloadText(detailOf(id).data) }}</pre>
        </template>
        <div v-else class="evidence-error">
          <span>{{ detailOf(id)?.error || '证据详情不可用' }}</span>
          <el-button link type="primary" @click="loadEvidence(id)">重试</el-button>
        </div>
      </article>

      <h3 class="subhead">关联攻击链</h3>
      <p v-if="!relatedEdges.length" class="small drawer-empty">没有关联 edge。</p>
      <ul v-else class="edge-list" data-test="edge-summary">
        <li v-for="(edge, index) in relatedEdges" :key="`${edge.from}-${edge.to}-${index}`" class="edge-item">
          <span class="edge-item__path mono">{{ nodeLabel(edge.from) }} → {{ nodeLabel(edge.to) }}</span>
          <span class="tag">{{ edge.type || 'hypothesis' }}</span>
          <span class="edge-item__status" :class="`is-${edge.status || 'candidate'}`">{{ edge.status || 'candidate' }}</span>
          <span class="small">{{ (edge.evidence_ids || []).length }} 证据</span>
        </li>
      </ul>
    </aside>
  </Transition>
</template>

<script setup>
import { computed, reactive, watch } from 'vue'
import { Close } from '@element-plus/icons-vue'
import { getTaskEvidenceItem } from '@/api/tasks'

const props = defineProps({
  open: { type: Boolean, default: false },
  node: { type: Object, default: null },
  taskId: { type: String, default: '' },
  edges: { type: Array, default: () => [] },
  nodes: { type: Array, default: () => [] },
  prefetched: { type: Object, default: () => ({}) }
})
defineEmits(['close'])

const details = reactive({})

const evidenceIds = computed(() => {
  const ids = props.node?.evidence_ids
  return Array.isArray(ids) ? ids.filter(Boolean) : []
})

const title = computed(() => props.node?.claim || props.node?.label || props.node?.id || '决策节点')

const statusLabel = computed(() => {
  const status = props.node?.status
  return {
    open: '候选',
    candidate: '候选',
    verifying: '验证中',
    verified: '已确认',
    confirmed: '已确认',
    dead: '已排除',
    rejected: '已排除',
    evidence: '证据'
  }[status] || status || '未知'
})

const statusKind = computed(() => {
  const status = props.node?.status
  if (status === 'verified' || status === 'confirmed') return 'done'
  if (status === 'verifying') return 'running'
  if (status === 'dead' || status === 'rejected') return 'stopped'
  return 'waiting'
})

const confidenceText = computed(() => {
  const raw = props.node?.confidence
  if (raw === null || raw === undefined || String(raw).trim() === '') return '—'
  const value = Number(raw)
  if (!Number.isFinite(value)) return '—'
  return `${Math.round(value * 100)}%`
})

const relatedEdges = computed(() => {
  const id = props.node?.id
  if (!id) return []
  return (props.edges || []).filter((edge) => edge.from === id || edge.to === id)
})

function detailOf(id) {
  return details[id]
}

function shortId(id) {
  return String(id || '').slice(0, 10)
}

function payloadText(data) {
  if (!data || data.payload == null) return ''
  if (typeof data.payload === 'string') return data.payload
  try {
    return JSON.stringify(data.payload, null, 2)
  } catch {
    return String(data.payload)
  }
}

function nodeLabel(id) {
  if (!id) return '—'
  const match = [...(props.nodes || [])].find((item) => item.id === id)
  const label = match?.claim || match?.label
  return label ? String(label).slice(0, 24) : shortId(id)
}

async function loadEvidence(id) {
  if (!id) return
  const preloaded = props.prefetched?.[id]
  if (preloaded) {
    details[id] = { loading: false, data: preloaded, error: '' }
    return
  }
  if (!props.taskId) return
  if (details[id]?.loading) return
  details[id] = { loading: true, data: details[id]?.data || null, error: '' }
  try {
    const res = await getTaskEvidenceItem(props.taskId, id)
    details[id] = { loading: false, data: res?.data || null, error: '' }
  } catch (e) {
    details[id] = { loading: false, data: null, error: e?.message || '证据加载失败' }
  }
}

watch(
  () => [props.open, props.node?.id],
  ([open]) => {
    if (!open) return
    for (const id of evidenceIds.value) loadEvidence(id)
  },
  { immediate: true }
)
</script>

<style scoped>
.evidence-drawer {
  position: fixed;
  top: 0;
  right: 0;
  bottom: 0;
  z-index: 40;
  width: min(440px, 94vw);
  padding: 22px 20px 32px;
  overflow-y: auto;
  border-left: 1px solid var(--line);
  background: var(--surface);
  box-shadow: var(--shadow-float);
  outline: none;
}

.drawer-head {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  justify-content: space-between;
}

.drawer-head__main {
  min-width: 0;
}

.drawer-head__meta {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 8px;
  flex-wrap: wrap;
}

.drawer-close {
  width: 30px;
  height: 30px;
  display: grid;
  place-items: center;
  flex: none;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-2);
  color: var(--text-2);
  cursor: pointer;
}

.drawer-close:hover {
  background: var(--fill);
  color: var(--text);
}

.drawer-facts {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin: 18px 0 4px;
  padding: 12px 14px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-2);
}

.drawer-facts > div {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
}

.drawer-facts dt {
  color: var(--text-3);
  font-size: 11.5px;
}

.drawer-facts dd {
  margin: 0;
  color: var(--text);
  font-size: 12px;
}

.subhead {
  margin: 22px 0 10px;
  font-size: 13px;
  font-weight: 600;
}

.drawer-empty {
  margin: 0;
  padding: 12px;
  border: 1px dashed var(--line);
  border-radius: var(--radius-sm);
  line-height: 1.6;
}

.evidence-item {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 12px;
  margin-bottom: 8px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-2);
}

.evidence-item strong {
  font-size: 12.5px;
  font-weight: 600;
}

.evidence-source,
.evidence-summary,
.evidence-error {
  margin: 0;
  font-size: 12px;
  line-height: 1.55;
}

.evidence-summary {
  color: var(--text);
}

.evidence-error {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--red);
}

.evidence-loading {
  color: var(--text-3);
  font-size: 12px;
}

.evidence-payload {
  max-height: 220px;
  margin: 0;
  padding: 10px;
  overflow: auto;
  border: 1px solid var(--line);
  border-radius: 6px;
  background: var(--surface);
  color: var(--text-2);
  font-size: 11px;
  line-height: 1.55;
  white-space: pre-wrap;
  word-break: break-word;
}

.edge-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.edge-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 10px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-2);
  flex-wrap: wrap;
}

.edge-item__path {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  color: var(--text);
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.edge-item__status {
  color: var(--text-3);
  font-family: var(--mono);
  font-size: 10px;
}

.edge-item__status.is-confirmed {
  color: var(--green);
}

.edge-item__status.is-dead {
  color: var(--text-3);
}

.tag {
  padding: 2px 7px;
  border: 1px solid var(--line);
  border-radius: 5px;
  color: var(--text-2);
  font-size: 10.5px;
}

.drawer-enter-active,
.drawer-leave-active {
  transition: transform 220ms cubic-bezier(0.32, 0.72, 0, 1), opacity 220ms ease;
}

.drawer-enter-from,
.drawer-leave-to {
  opacity: 0;
  transform: translateX(16px);
}

@media (max-width: 600px) {
  .evidence-drawer {
    width: 100%;
    border-left: 0;
  }
}
</style>
