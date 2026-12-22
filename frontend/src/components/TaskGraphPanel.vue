<template>
  <section class="task-graph" data-test="graph-panel">
    <div class="tg-head">
      <div class="tg-head__main">
        <h3 class="tg-title">任务黑板</h3>
        <p class="tg-desc">节点与关系来自任务账本的图投影：谁负责什么、观测了哪些资产、产出了哪些证据。</p>
      </div>
      <span class="tg-total" data-test="graph-total">节点 {{ nodes.length }} · 关系边 {{ edges.length }}</span>
    </div>

    <p v-if="isEmpty" class="tg-empty" data-test="graph-empty">暂无任务黑板节点</p>

    <template v-else>
      <div class="tg-counts" data-test="graph-type-counts">
        <span
          v-for="item in typeCounts"
          :key="item.type"
          class="tg-count"
          data-test="graph-type-count"
          :data-type="item.type"
        >
          <span>{{ item.label }}</span>
          <b>{{ item.count }}</b>
        </span>
      </div>

      <section class="tg-section" data-test="graph-status-section">
        <h4 class="tg-subhead">当前执行单元与意图状态</h4>
        <p v-if="!statusRows.length" class="tg-empty-inline" data-test="graph-status-empty">暂无执行单元或意图节点。</p>
        <ul v-else class="tg-list">
          <li
            v-for="row in statusRows"
            :key="row.rowKey"
            class="tg-status-row"
            :class="{ 'is-active': row.active }"
            data-test="graph-status-row"
            :data-type="row.type"
            :data-status="row.rawStatus"
          >
            <span class="tag">{{ row.typeLabel }}</span>
            <strong class="tg-label">{{ row.label }}</strong>
            <span class="status" :class="`status--${row.statusKind}`">
              <i class="status__dot"></i>{{ row.statusText }}
            </span>
            <span v-if="row.active" class="tag tag--active" data-test="graph-status-current">当前</span>
            <span v-if="row.detail" class="tg-detail">{{ row.detail }}</span>
          </li>
        </ul>
      </section>

      <section class="tg-section" data-test="graph-assets-section">
        <h4 class="tg-subhead">资产</h4>
        <p v-if="!assets.length" class="tg-empty-inline" data-test="graph-assets-empty">暂无资产节点。</p>
        <ul v-else class="tg-list">
          <li
            v-for="node in assets"
            :key="node.rowKey"
            class="tg-asset-row"
            data-test="graph-asset-row"
            :data-status="node.rawStatus"
          >
            <strong class="tg-label">{{ node.label }}</strong>
            <span class="status" :class="`status--${node.statusKind}`">
              <i class="status__dot"></i>{{ node.statusText }}
            </span>
            <span v-if="node.assetTool" class="tg-meta">最近工具：{{ node.assetTool }}</span>
            <span v-if="node.assetTarget && node.assetTarget !== node.label" class="tg-meta tg-mono">目标：{{ node.assetTarget }}</span>
          </li>
        </ul>
      </section>

      <section class="tg-section" data-test="graph-nodes-section">
        <h4 class="tg-subhead">节点</h4>
        <p v-if="!nodes.length" class="tg-empty-inline" data-test="graph-nodes-empty">暂无节点。</p>
        <div v-else class="tg-groups">
          <div
            v-for="group in groups"
            :key="group.type"
            class="tg-group"
            data-test="graph-node-group"
            :data-type="group.type"
          >
            <div class="tg-group__head">
              <span class="tg-group__title">{{ group.label }}</span>
              <span class="tag">{{ group.nodes.length }}</span>
            </div>
            <div class="tg-node-list">
              <article
                v-for="node in group.nodes"
                :key="node.rowKey"
                class="tg-node"
                data-test="graph-node-card"
                :data-type="node.type"
                :data-status="node.rawStatus"
              >
                <header class="tg-node__head">
                  <strong class="tg-label" data-test="graph-node-label">{{ node.label }}</strong>
                  <span class="tag" data-test="graph-node-type">{{ node.typeLabel }}</span>
                  <span class="status" data-test="graph-node-status" :class="`status--${node.statusKind}`">
                    <i class="status__dot"></i>{{ node.statusText }}
                  </span>
                </header>
                <dl v-if="node.facts.length" class="tg-facts">
                  <div v-for="fact in node.facts" :key="fact.label">
                    <dt>{{ fact.label }}</dt>
                    <dd :class="{ 'tg-mono': fact.mono }" :title="fact.value">{{ fact.value }}</dd>
                  </div>
                </dl>
              </article>
            </div>
          </div>
        </div>
      </section>

      <section class="tg-section" data-test="graph-edges-section">
        <h4 class="tg-subhead">关系边</h4>
        <p v-if="!edges.length" class="tg-empty-inline" data-test="graph-edges-empty">暂无关系边。</p>
        <ul v-else class="tg-list">
          <li
            v-for="edge in edges"
            :key="edge.rowKey"
            class="tg-edge"
            data-test="graph-edge"
            :data-relation="edge.relation"
            :data-unresolved="edge.unresolved ? 'true' : 'false'"
          >
            <span class="tg-edge__end" :class="{ 'is-unresolved': edge.source.unresolved }">
              <span class="tag">{{ edge.source.typeLabel }}</span>
              <strong>{{ edge.source.label }}</strong>
            </span>
            <span class="tg-edge__rel">
              <span class="tg-edge__arrow" aria-hidden="true">→</span>
              <span class="tag tag--rel">{{ edge.relationLabel }}</span>
              <span class="tg-edge__code tg-mono">{{ edge.relation }}</span>
            </span>
            <span class="tg-edge__end" :class="{ 'is-unresolved': edge.target.unresolved }">
              <span class="tag">{{ edge.target.typeLabel }}</span>
              <strong>{{ edge.target.label }}</strong>
            </span>
          </li>
        </ul>
      </section>
    </template>
  </section>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  graph: { type: Object, default: () => ({ nodes: [], edges: [] }) }
})

const TYPE_ORDER = ['agent', 'intent', 'asset', 'hypothesis', 'evidence', 'finding']

const TYPE_LABELS = {
  agent: '执行单元',
  intent: '意图',
  asset: '资产',
  hypothesis: '假设',
  evidence: '证据',
  finding: '发现'
}

const RELATION_LABELS = {
  spawned: '派生',
  assigned_to: '指派给',
  produced: '产出',
  observed_by: '被观测'
}

const STATUS = {
  running: { text: '运行中', kind: 'running' },
  in_progress: { text: '运行中', kind: 'running' },
  working: { text: '运行中', kind: 'running' },
  verifying: { text: '验证中', kind: 'running' },
  queued: { text: '排队中', kind: 'waiting' },
  pending: { text: '排队中', kind: 'waiting' },
  paused: { text: '已暂停', kind: 'waiting' },
  waiting: { text: '等待中', kind: 'waiting' },
  waiting_user: { text: '等待输入', kind: 'waiting' },
  open: { text: '待验证', kind: 'waiting' },
  candidate: { text: '候选', kind: 'waiting' },
  done: { text: '已完成', kind: 'done' },
  completed: { text: '已完成', kind: 'done' },
  success: { text: '已完成', kind: 'done' },
  ok: { text: '成功', kind: 'done' },
  observed: { text: '已观测', kind: 'done' },
  spawned: { text: '已派生', kind: 'done' },
  assigned: { text: '已指派', kind: 'done' },
  verified: { text: '已验证', kind: 'done' },
  confirmed: { text: '已确认', kind: 'done' },
  exploited: { text: '已利用', kind: 'done' },
  fixed: { text: '已修复', kind: 'done' },
  partial: { text: '部分完成', kind: 'waiting' },
  failed: { text: '失败', kind: 'failed' },
  failure: { text: '失败', kind: 'failed' },
  error: { text: '失败', kind: 'failed' },
  cancelled: { text: '已取消', kind: 'stopped' },
  canceled: { text: '已取消', kind: 'stopped' },
  interrupted: { text: '已中断', kind: 'stopped' },
  stopped: { text: '已停止', kind: 'stopped' },
  exhausted: { text: '已穷尽', kind: 'stopped' },
  rejected: { text: '已排除', kind: 'stopped' },
  dead: { text: '已排除', kind: 'stopped' }
}

const ACTIVE_STATUSES = new Set(['running', 'in_progress', 'working'])

const FACT_FIELDS = {
  agent: [
    { key: 'agent_id', label: '执行单元 ID', mono: true },
    { key: 'role', label: '角色' },
    { key: 'parent_agent_id', label: '父执行单元', mono: true }
  ],
  intent: [
    { key: 'name', label: '执行单元' },
    { key: 'role', label: '角色' },
    { key: 'agent_id', label: '执行单元 ID', mono: true },
    { key: 'brief', label: '任务说明' }
  ],
  asset: [
    { key: 'target', label: '目标', mono: true },
    { key: 'last_tool', label: '最近工具' }
  ],
  evidence: [
    { key: 'tool', label: '工具' },
    { key: 'evidence_id', label: '证据 ID', mono: true },
    { key: 'agent_id', label: '执行单元', mono: true },
    { key: 'target', label: '目标', mono: true },
    { key: 'ok', label: '工具结果' },
    { key: 'error', label: '错误' }
  ],
  hypothesis: [
    { key: 'claim', label: '假设' },
    { key: 'title', label: '标题' },
    { key: 'dimension', label: '维度' },
    { key: 'confidence', label: '置信度' },
    { key: 'evidence_ids', label: '证据 ID' }
  ],
  finding: [
    { key: 'title', label: '标题' },
    { key: 'severity', label: '严重级别' },
    { key: 'verification_level', label: '验证级别' },
    { key: 'evidence_ids', label: '证据 ID' }
  ]
}

function normalizeGraph(raw) {
  let value = raw
  if (typeof value === 'string' && value.trim()) {
    try {
      value = JSON.parse(value)
    } catch {
      value = null
    }
  }
  if (!value || typeof value !== 'object' || Array.isArray(value)) return { nodes: [], edges: [] }
  return {
    nodes: Array.isArray(value.nodes) ? value.nodes.filter((item) => item && typeof item === 'object' && !Array.isArray(item)) : [],
    edges: Array.isArray(value.edges) ? value.edges.filter((item) => item && typeof item === 'object' && !Array.isArray(item)) : []
  }
}

function parseData(raw) {
  if (raw && typeof raw === 'object' && !Array.isArray(raw)) return raw
  if (typeof raw === 'string' && raw.trim()) {
    try {
      const parsed = JSON.parse(raw)
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) return parsed
    } catch {
      return {}
    }
  }
  return {}
}

function truncate(text, max = 240) {
  const value = String(text ?? '')
  return value.length > max ? `${value.slice(0, max)}…` : value
}

function summaryOf(value) {
  if (value === null || value === undefined) return ''
  let current = value
  if (typeof current === 'string') {
    const text = current.trim()
    if (!text) return ''
    if (text.startsWith('{') || text.startsWith('[')) {
      try {
        current = JSON.parse(text)
      } catch {
        return truncate(text)
      }
    } else {
      return truncate(text)
    }
  }
  if (Array.isArray(current)) {
    if (!current.length) return ''
    return truncate(current.map((item) => (item && typeof item === 'object' ? JSON.stringify(item) : String(item))).join('；'))
  }
  if (typeof current === 'object') {
    const preferred = current.summary ?? current.message ?? current.result ?? current.text ?? current.output
    if (preferred !== undefined && preferred !== null && String(preferred).trim() !== '') {
      return truncate(typeof preferred === 'string' ? preferred : JSON.stringify(preferred))
    }
    const errors = Array.isArray(current.errors) ? current.errors : []
    if (errors.length) return truncate(`错误：${errors.map(String).join('；')}`)
    try {
      const text = JSON.stringify(current)
      return text && text !== '{}' ? truncate(text) : ''
    } catch {
      return ''
    }
  }
  return truncate(String(current))
}

function displayValue(value) {
  if (value === null || value === undefined) return ''
  if (typeof value === 'boolean') return value ? '是' : '否'
  if (Array.isArray(value)) {
    return value.map((item) => (item && typeof item === 'object' ? JSON.stringify(item) : String(item))).join(', ')
  }
  if (typeof value === 'object') return summaryOf(value)
  return truncate(String(value))
}

function statusOf(raw) {
  const key = String(raw ?? '').trim().toLowerCase()
  if (!key) return { text: '状态未记录', kind: 'stopped' }
  return STATUS[key] || { text: String(raw), kind: 'stopped' }
}

function factsOf(type, data) {
  const facts = []
  for (const field of FACT_FIELDS[type] || []) {
    let value = ''
    if (field.key === 'ok') {
      if (data.ok === true) value = '成功'
      else if (data.ok === false) value = '失败'
    } else if (field.key === 'error') {
      value = data.error === null || data.error === undefined ? '' : summaryOf(data.error)
    } else {
      value = displayValue(data[field.key])
    }
    if (!value) continue
    facts.push({ label: field.label, value, mono: Boolean(field.mono) })
  }
  if (type === 'agent' || type === 'intent') {
    const resultText = data.result === undefined ? '' : summaryOf(data.result)
    if (resultText) facts.push({ label: '结果摘要', value: resultText, mono: false })
  }
  return facts
}

function fallbackLabel(type, data, key) {
  if (type === 'asset') return displayValue(data.target)
  if (type === 'evidence') return displayValue(data.evidence_id || data.summary || data.tool)
  if (type === 'hypothesis') return displayValue(data.claim || data.title)
  if (type === 'finding') return displayValue(data.title || data.name)
  return displayValue(data.name || data.agent_id || key)
}

function normalizeNode(raw, index) {
  const rawType = raw.type === null || raw.type === undefined ? '' : String(raw.type).trim().toLowerCase()
  const type = rawType || 'unknown'
  const data = parseData(raw.data ?? raw.data_json)
  const rawKey = raw.key === null || raw.key === undefined ? '' : String(raw.key)
  const id = raw.id === null || raw.id === undefined ? '' : String(raw.id)
  const rawStatus = raw.status === null || raw.status === undefined ? '' : String(raw.status).trim()
  const status = statusOf(rawStatus)
  const givenLabel = raw.label === null || raw.label === undefined ? '' : String(raw.label).trim()
  const label = givenLabel || fallbackLabel(type, data, rawKey || id) || '未命名节点'
  return {
    rowKey: id || rawKey || `node-${index}`,
    id,
    rawKey,
    type,
    typeLabel: TYPE_LABELS[type] || (type === 'unknown' ? '未分类' : type),
    label,
    rawStatus,
    statusText: status.text,
    statusKind: status.kind,
    data,
    assetTool: type === 'asset' ? displayValue(data.last_tool) : '',
    assetTarget: type === 'asset' ? displayValue(data.target) : '',
    facts: factsOf(type, data)
  }
}

const model = computed(() => normalizeGraph(props.graph))
const nodes = computed(() => model.value.nodes.map((raw, index) => normalizeNode(raw, index)))

const nodeIndex = computed(() => {
  const map = new Map()
  for (const node of nodes.value) {
    if (node.rawKey) map.set(node.rawKey, node)
    if (node.id) map.set(node.id, node)
  }
  return map
})

function resolveEnd(key) {
  const text = key === null || key === undefined ? '' : String(key)
  const node = text ? nodeIndex.value.get(text) : null
  if (node) return { label: node.label, typeLabel: node.typeLabel, type: node.type, unresolved: false, key: text }
  return { label: text || '未记录', typeLabel: '未登记节点', type: '', unresolved: true, key: text }
}

const edges = computed(() =>
  model.value.edges.map((raw, index) => {
    const relation = raw.relation === null || raw.relation === undefined ? '' : String(raw.relation).trim()
    const source = resolveEnd(raw.source ?? raw.src)
    const target = resolveEnd(raw.target ?? raw.dst)
    const relationLabel = RELATION_LABELS[relation.toLowerCase()] || relation || '关系未记录'
    const id = raw.id === null || raw.id === undefined ? '' : String(raw.id)
    return {
      rowKey: id || `${String(raw.source ?? '')}|${relation}|${String(raw.target ?? '')}|${index}`,
      relation,
      relationLabel,
      source,
      target,
      unresolved: source.unresolved || target.unresolved
    }
  })
)

const isEmpty = computed(() => nodes.value.length === 0 && edges.value.length === 0)

const typeCounts = computed(() => {
  const counts = new Map()
  for (const type of TYPE_ORDER) counts.set(type, 0)
  for (const node of nodes.value) counts.set(node.type, (counts.get(node.type) || 0) + 1)
  return [...counts.entries()].map(([type, count]) => ({
    type,
    label: TYPE_LABELS[type] || (type === 'unknown' ? '未分类' : type),
    count
  }))
})

const assets = computed(() => nodes.value.filter((node) => node.type === 'asset'))

const statusRows = computed(() => {
  const rows = []
  nodes.value.forEach((node, index) => {
    if (node.type !== 'agent' && node.type !== 'intent') return
    const active = ACTIVE_STATUSES.has(node.rawStatus.toLowerCase())
    const parts = []
    if (node.type === 'intent') {
      const owner = node.data.name || node.data.agent_id
      if (owner) parts.push(`执行单元：${owner}`)
      if (node.data.role) parts.push(`角色：${node.data.role}`)
    } else {
      if (node.data.agent_id) parts.push(`ID：${node.data.agent_id}`)
      if (node.data.role) parts.push(`角色：${node.data.role}`)
    }
    rows.push({
      rowKey: node.rowKey,
      type: node.type,
      typeLabel: node.typeLabel,
      label: node.label,
      rawStatus: node.rawStatus,
      statusText: node.statusText,
      statusKind: node.statusKind,
      active,
      detail: parts.join(' · '),
      order: index
    })
  })
  return rows.sort((a, b) => Number(b.active) - Number(a.active) || a.order - b.order)
})

const groups = computed(() => {
  const buckets = new Map()
  for (const node of nodes.value) {
    if (!buckets.has(node.type)) buckets.set(node.type, [])
    buckets.get(node.type).push(node)
  }
  const order = TYPE_ORDER.filter((type) => buckets.has(type))
  for (const type of buckets.keys()) {
    if (!order.includes(type)) order.push(type)
  }
  return order.map((type) => ({
    type,
    label: TYPE_LABELS[type] || (type === 'unknown' ? '未分类' : type),
    nodes: buckets.get(type)
  }))
})
</script>

<style scoped>
.task-graph {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 14px;
  border: 1px solid var(--line);
  border-radius: var(--radius);
  background: var(--surface);
}
.tg-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 8px 14px;
  flex-wrap: wrap;
}
.tg-head__main {
  min-width: 0;
}
.tg-title {
  margin: 0;
  color: var(--text);
  font-size: 14px;
  font-weight: 600;
}
.tg-desc {
  margin: 3px 0 0;
  color: var(--text-3);
  font-size: 11.5px;
  line-height: 1.5;
}
.tg-total {
  color: var(--text-3);
  font-size: 11.5px;
  white-space: nowrap;
}
.tg-empty {
  margin: 0;
  padding: 12px 0 4px;
  color: var(--text-3);
  font-size: 12px;
}
.tg-empty-inline {
  margin: 0;
  color: var(--text-3);
  font-size: 12px;
  line-height: 1.5;
}
.tg-counts {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.tg-count {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 9px;
  border: 1px solid var(--line);
  border-radius: 999px;
  background: var(--surface-2);
  color: var(--text-2);
  font-size: 11.5px;
  line-height: 1.4;
}
.tg-count b {
  color: var(--text);
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
.tg-section {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}
.tg-subhead {
  margin: 0;
  color: var(--text);
  font-size: 12.5px;
  font-weight: 600;
}
.tg-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin: 0;
  padding: 0;
  list-style: none;
}
.tg-status-row,
.tg-asset-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px 10px;
  padding: 8px 10px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-2);
  min-width: 0;
}
.tg-status-row.is-active {
  border-color: var(--blue-soft);
}
.tg-label {
  color: var(--text);
  font-size: 12.5px;
  font-weight: 600;
  word-break: break-word;
  overflow-wrap: anywhere;
}
.tg-detail,
.tg-meta {
  color: var(--text-3);
  font-size: 11.5px;
  line-height: 1.5;
  word-break: break-word;
  overflow-wrap: anywhere;
}
.tg-mono {
  font-family: var(--mono);
  font-size: 11px;
}
.tg-groups {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.tg-group {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}
.tg-group__head {
  display: flex;
  align-items: center;
  gap: 6px;
}
.tg-group__title {
  color: var(--text-2);
  font-size: 12px;
  font-weight: 600;
}
.tg-node-list {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(240px, 1fr));
  gap: 8px;
}
.tg-node {
  min-width: 0;
  padding: 10px 12px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-2);
}
.tg-node__head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 8px;
}
.tg-facts {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin: 8px 0 0;
}
.tg-facts > div {
  display: flex;
  align-items: baseline;
  gap: 8px;
  min-width: 0;
}
.tg-facts dt {
  flex: none;
  min-width: 72px;
  color: var(--text-3);
  font-size: 11px;
}
.tg-facts dd {
  margin: 0;
  min-width: 0;
  color: var(--text-2);
  font-size: 11.5px;
  line-height: 1.5;
  white-space: pre-wrap;
  word-break: break-word;
  overflow-wrap: anywhere;
}
.tg-edge {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 8px;
  padding: 8px 10px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-2);
  font-size: 12px;
  min-width: 0;
}
.tg-edge__end {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  min-width: 0;
}
.tg-edge__end strong {
  color: var(--text);
  font-size: 12px;
  font-weight: 600;
  word-break: break-word;
  overflow-wrap: anywhere;
}
.tg-edge__end.is-unresolved strong {
  color: var(--text-3);
  font-weight: 500;
}
.tg-edge__rel {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  white-space: nowrap;
  color: var(--text-2);
}
.tg-edge__arrow {
  color: var(--text-3);
}
.tg-edge__code {
  color: var(--text-3);
}
.tag {
  padding: 1px 7px;
  border: 1px solid var(--line);
  border-radius: 5px;
  color: var(--text-2);
  font-size: 10.5px;
  line-height: 1.6;
  white-space: nowrap;
}
.tag--rel,
.tag--active {
  border-color: var(--blue-soft);
  background: var(--blue-soft);
  color: var(--blue);
}
</style>
