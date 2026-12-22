<template>
  <div class="task-tree">
    <div v-if="!nodes.length" class="empty-state">
      <span class="empty-state__icon"><el-icon><Share /></el-icon></span>
      <p class="empty-state__title">还没有树数据</p>
      <p class="empty-state__text">任务产生假设和验证尝试后，这里会显示决策树。</p>
    </div>
    <div v-else class="task-tree__canvas" role="img" aria-label="任务决策树">
      <svg :width="width" :height="height">
        <path v-for="edge in paths" :key="edge.key" :d="edge.d" class="tree-edge" />
        <g
          v-for="node in positioned"
          :key="node.id"
          class="tree-node"
          :class="node.status"
          tabindex="0"
          role="button"
          @click="$emit('select', node)"
          @keyup.enter="$emit('select', node)"
        >
          <rect :x="node.x" :y="node.y" :width="nodeWidth" :height="nodeHeight" rx="8" />
          <text :x="node.x + 10" :y="node.y + 18" class="tree-node__type">{{ node.type || 'node' }}</text>
          <text :x="node.x + 10" :y="node.y + 34" class="tree-node__title">{{ clip(node.label) }}</text>
          <text :x="node.x + 10" :y="node.y + 50" class="tree-node__status">{{ statusLabel(node.status) }}</text>
        </g>
      </svg>
    </div>
    <div v-if="selected" class="tree-detail">
      <div class="row-between">
        <strong>{{ selected.label }}</strong>
        <span class="status" :class="`status--${kind(selected.status)}`">
          <i class="status__dot"></i>{{ statusLabel(selected.status) }}
        </span>
      </div>
      <p v-if="selected.summary" class="small">{{ selected.summary }}</p>
      <p class="small">证据：{{ selected.evidenceCount === null ? '—' : `${selected.evidenceCount} 条` }} · 置信度：{{ confidenceText(selected.confidence) }}</p>
    </div>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { Share } from '@element-plus/icons-vue'

const props = defineProps({
  graph: { type: Object, default: () => ({}) }
})
defineEmits(['select'])

const nodeWidth = 196
const nodeHeight = 62
const gapX = 236
const gapY = 22
const pad = 16
const selected = ref(null)

const nodes = computed(() => {
  const raw = props.graph?.nodes || []
  return raw.map((n, index) => ({
    id: n.nodeId || n.id || `n-${index}`,
    label: n.label || n.title || n.nodeType || n.id || `节点 ${index + 1}`,
    type: n.nodeType || n.type || 'node',
    status: n.status || 'pending',
    summary: n.summary || n.contentPreview || '',
    confidence: nullableNumber(n.confidence),
    evidenceCount: nullableNumber(n.evidenceCount ?? n.evidence_count),
    depth: Number(n.depth ?? 0)
  }))
})

const edges = computed(() => props.graph?.edges || [])

const layers = computed(() => {
  const map = new Map()
  for (const node of nodes.value) {
    const d = node.depth
    if (!map.has(d)) map.set(d, [])
    map.get(d).push(node)
  }
  return [...map.entries()].sort((a, b) => a[0] - b[0])
})

const positioned = computed(() => {
  const out = []
  for (const [depth, list] of layers.value) {
    list.forEach((node, index) => {
      out.push({
        ...node,
        x: pad + depth * gapX,
        y: pad + index * (nodeHeight + gapY)
      })
    })
  }
  return out
})

const width = computed(() => {
  const maxDepth = Math.max(...nodes.value.map((n) => n.depth), 0)
  return pad * 2 + maxDepth * gapX + nodeWidth
})

const height = computed(() => {
  const rows = Math.max(...layers.value.map(([, list]) => list.length), 1)
  return pad * 2 + rows * (nodeHeight + gapY) - gapY
})

const nodeMap = computed(() => Object.fromEntries(positioned.value.map((n) => [n.id, n])))

const paths = computed(() =>
  edges.value
    .map((edge) => {
      const from = nodeMap.value[edge.from || edge.source]
      const to = nodeMap.value[edge.to || edge.target]
      if (!from || !to) return null
      const x1 = from.x + nodeWidth
      const y1 = from.y + nodeHeight / 2
      const x2 = to.x
      const y2 = to.y + nodeHeight / 2
      const mid = (x1 + x2) / 2
      return { key: `${from.id}-${to.id}`, d: `M${x1},${y1} C${mid},${y1} ${mid},${y2} ${x2},${y2}` }
    })
    .filter(Boolean)
)

function clip(text) {
  const s = String(text || '')
  return s.length > 18 ? `${s.slice(0, 18)}…` : s
}

function nullableNumber(value) {
  if (value === null || value === undefined || String(value).trim() === '') return null
  const number = Number(value)
  return Number.isFinite(number) ? number : null
}

function confidenceText(value) {
  if (!Number.isFinite(value)) return '—'
  return `${Math.round(Math.max(0, Math.min(1, value)) * 100)}%`
}

function statusLabel(status) {
  return {
    pending: '待验证',
    running: '验证中',
    confirmed: '已确认',
    dead: '已排除',
    rejected: '已排除',
    needs_human: '待人工'
  }[status] || status
}

function kind(status) {
  if (status === 'confirmed') return 'done'
  if (status === 'running') return 'running'
  if (status === 'needs_human') return 'waiting'
  if (status === 'dead' || status === 'rejected') return 'stopped'
  return 'running'
}
</script>

<style scoped>
.task-tree__canvas {
  overflow: auto;
  max-height: 480px;
  border: 1px solid var(--line);
  border-radius: var(--radius);
  background: var(--surface-2);
}

.tree-edge {
  fill: none;
  stroke: var(--line-strong);
  stroke-width: 1.2;
}

.tree-node {
  cursor: pointer;
  outline: none;
}

.tree-node rect {
  fill: var(--surface);
  stroke: var(--line-strong);
  stroke-width: 1;
}

.tree-node:hover rect,
.tree-node:focus rect {
  stroke: var(--blue);
}

.tree-node.confirmed rect {
  stroke: var(--green);
}

.tree-node.needs_human rect {
  stroke: var(--orange);
}

.tree-node__type {
  fill: var(--text-3);
  font-size: 9px;
  text-transform: uppercase;
  letter-spacing: 0.04em;
}

.tree-node__title {
  fill: var(--text);
  font-size: 11.5px;
  font-weight: 550;
}

.tree-node__status {
  fill: var(--text-2);
  font-size: 9.5px;
}

.tree-detail {
  margin-top: 12px;
  padding: 12px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface);
}
</style>
