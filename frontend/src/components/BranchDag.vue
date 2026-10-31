<template>
  <div class="dag-wrap">
    <div v-if="!nodes.length" class="dag-empty">
      {{ graph && graph.reason ? `暂无 DAG：${graph.reason}` : '暂无 DAG 数据（任务运行后自动刷新）' }}
    </div>
    <template v-else>
      <div class="dag-head">
        <span class="source" :class="graph.source">{{ sourceText }}</span>
        <span class="stat">
          节点 {{ stats.total }} · 分支 {{ branchStats.total }}
          <em class="ok">✓{{ branchStats.success }}</em>
          <em class="bad">✗{{ branchStats.fail }}</em>
          <em class="warn">?{{ branchStats.uncertain }}</em>
        </span>
        <span class="dag-actions">
          <button title="向左移动" @click="scrollCanvas(-360)">←</button>
          <button title="向右移动" @click="scrollCanvas(360)">→</button>
          <button title="回到开头" @click="scrollCanvas(-999999)">⤒</button>
        </span>
      </div>
      <div v-if="chain && chain.summary" class="chain">
        <span class="chain-label">攻击链</span>
        <span class="chain-text">{{ chain.summary }}</span>
        <span v-if="chain.confidence != null" class="chain-conf">
          置信度 {{ Math.round(chain.confidence * 100) }}%
        </span>
      </div>
      <div ref="canvasWrap" class="canvas-wrap">
        <svg :width="width" :height="height" class="canvas">
          <path v-for="e in edgePaths" :key="e.key" :d="e.d" class="edge" />
          <g
            v-for="n in positioned"
            :key="n.nodeId"
            class="node"
            :class="n.status"
            @click="select(n)"
          >
            <rect :x="n.x" :y="n.y" rx="8" :width="NODE_W" :height="NODE_H" />
            <text :x="n.x + 10" :y="n.y + 20" class="title">
              {{ n.nodeType }} · {{ clip(n.nodeId, 14) }}
            </text>
            <text :x="n.x + 10" :y="n.y + 40" class="sub">{{ clip(n.contentPreview, 24) }}</text>
            <text :x="n.x + 10" :y="n.y + 58" class="badge">
              {{ statusText(n.status) }}<template v-if="n.branchSummary && n.branchSummary.total">
                · 分支 {{ n.branchSummary.success }}/{{ n.branchSummary.total }}</template>
            </text>
          </g>
        </svg>
      </div>
      <div v-if="selected" class="detail">
        <div class="detail-head">
          <span>{{ selected.nodeType }} · {{ selected.nodeId }}</span>
          <span class="conf" v-if="selected.confidence != null">
            置信度 {{ Math.round(selected.confidence * 100) }}%
          </span>
          <el-button link size="small" @click="selected = null">收起</el-button>
        </div>
        <div v-if="selected.findingIds && selected.findingIds.length" class="finding-ids">
          Finding: {{ selected.findingIds.join(', ') }}
        </div>
        <div v-if="!selected.branches || !selected.branches.length" class="no-branch">该节点没有验证分支</div>
        <div v-for="b in selected.branches" :key="b.branch_id" class="branch">
          <div class="branch-top">
            <el-tag size="small" :type="verdictType(b.local_verdict)" effect="dark">
              {{ b.local_verdict }}
            </el-tag>
            <span class="btype">{{ b.branch_type }}</span>
            <span class="bconf" v-if="b.confidence != null">{{ Math.round(b.confidence * 100) }}%</span>
            <span class="bevidence" v-if="b.evidence_ref">evidence: {{ b.evidence_ref }}</span>
          </div>
          <div class="bhyp">{{ b.hypothesis || '(无假设文本)' }}</div>
          <div class="bnote" v-if="b.notes">{{ b.notes }}</div>
          <div class="bsteps" v-if="b.steps && b.steps.length">
            {{ b.steps.length }} 步：{{ b.steps.map((s) => s.args && s.args.label).filter(Boolean).join(' → ') }}
          </div>
        </div>
      </div>
    </template>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'

const props = defineProps({
  graph: { type: Object, default: () => ({}) },
})
const emit = defineEmits(['select'])

const NODE_W = 200
const NODE_H = 72
const X_GAP = 250
const Y_GAP = 26
const PAD = 20

const nodes = computed(() => (props.graph && props.graph.nodes) || [])
const edges = computed(() => (props.graph && props.graph.edges) || [])
const stats = computed(() => (props.graph && props.graph.stats) || { total: 0 })
const branchStats = computed(
  () => (props.graph && props.graph.branch_stats) || { total: 0, success: 0, fail: 0, uncertain: 0 }
)
const chain = computed(() => (props.graph && props.graph.attack_chain) || null)
const selected = ref(null)
const canvasWrap = ref(null)

function scrollCanvas(dx) {
  const el = canvasWrap.value
  if (!el) return
  el.scrollBy({ left: dx, behavior: 'smooth' })
}

const sourceText = computed(() => {
  const s = props.graph && props.graph.source
  if (s === 'persisted') return '已落库'
  if (s === 'memory') return '内存'
  return '离线/降级'
})

const layers = computed(() => {
  const map = new Map()
  for (const n of nodes.value) {
    const d = Number(n.depth || 0)
    if (!map.has(d)) map.set(d, [])
    map.get(d).push(n)
  }
  return [...map.entries()].sort((a, b) => a[0] - b[0]).map(([d, list]) => ({ d, list }))
})

const positioned = computed(() => {
  const out = []
  for (const layer of layers.value) {
    layer.list.forEach((n, i) => {
      out.push({ ...n, x: PAD + layer.d * X_GAP, y: PAD + i * (NODE_H + Y_GAP) })
    })
  }
  return out
})

const width = computed(() => {
  const maxDepth = positioned.value.reduce((m, n) => Math.max(m, n.depth || 0), 0)
  return PAD * 2 + maxDepth * X_GAP + NODE_W
})
const height = computed(() => {
  const rows = Math.max(...layers.value.map((l) => l.list.length), 1)
  return PAD * 2 + rows * (NODE_H + Y_GAP) - Y_GAP
})

const posMap = computed(() => Object.fromEntries(positioned.value.map((n) => [n.nodeId, n])))

const edgePaths = computed(() => {
  const out = []
  for (const e of edges.value) {
    const from = posMap.value[e.from]
    const to = posMap.value[e.to]
    if (!from || !to) continue
    const x1 = from.x + NODE_W
    const y1 = from.y + NODE_H / 2
    const x2 = to.x
    const y2 = to.y + NODE_H / 2
    const mx = (x1 + x2) / 2
    out.push({ key: `${e.from}->${e.to}`, d: `M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}` })
  }
  return out
})

function clip(text, n) {
  const s = String(text || '')
  return s.length > n ? `${s.slice(0, n)}…` : s
}

function statusText(s) {
  return {
    pending: '待处理',
    verifying: '验证中',
    confirmed: '已确认',
    rejected: '已排除',
    needs_human: '待人工',
  }[s] || s
}

function verdictType(v) {
  return { success: 'success', fail: 'danger', uncertain: 'warning' }[v] || 'info'
}

function select(n) {
  selected.value = selected.value && selected.value.nodeId === n.nodeId ? null : n
  emit('select', selected.value)
}
</script>

<style scoped>
.dag-wrap { display: flex; flex-direction: column; gap: 8px; min-height: 0; }
.dag-empty { color: #64748b; font-size: 13px; padding: 28px 8px; text-align: center; }
.dag-head { display: flex; justify-content: space-between; align-items: center; padding: 0 4px; color: #94a3b8; font-size: 12px; }
.source { padding: 1px 6px; border-radius: 4px; background: rgba(148, 163, 184, 0.16); }
.source.persisted { background: rgba(34, 197, 94, 0.16); color: #86efac; }
.source.unavailable { background: rgba(239, 68, 68, 0.16); color: #fca5a5; }
.stat em { font-style: normal; margin-left: 4px; }
.dag-actions { display: flex; gap: 4px; margin-left: auto; }
.dag-actions button {
  border: 1px solid rgba(148, 163, 184, 0.3); background: rgba(15, 23, 42, 0.8);
  color: #cbd5e1; border-radius: 4px; cursor: pointer; padding: 1px 8px;
}
.dag-actions button:hover { border-color: #60a5fa; color: #fff; }
.stat .ok { color: #4ade80; }
.stat .bad { color: #f87171; }
.stat .warn { color: #fbbf24; }
.chain { display: flex; gap: 8px; align-items: center; padding: 5px 8px; border-radius: 6px; background: rgba(59, 130, 246, 0.1); border: 1px solid rgba(96, 165, 250, 0.25); font-size: 12px; }
.chain-label { color: #93c5fd; font-weight: 600; }
.chain-text { color: #cbd5e1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.chain-conf { margin-left: auto; color: #fbbf24; }
.canvas-wrap { overflow: auto; max-height: 60vh; border: 1px solid rgba(148, 163, 184, 0.12); border-radius: 8px; background: rgba(2, 6, 23, 0.35); }
.canvas { display: block; }
.edge { fill: none; stroke: rgba(96, 165, 250, 0.45); stroke-width: 1.4; }
.node { cursor: pointer; }
.node rect { fill: rgba(30, 41, 59, 0.9); stroke: rgba(148, 163, 184, 0.35); }
.node:hover rect { stroke: #60a5fa; }
.node.confirmed rect { stroke: #22c55e; }
.node.rejected rect { stroke: #64748b; }
.node.needs_human rect { stroke: #f59e0b; }
.node.verifying rect { stroke: #3b82f6; }
.node .title { fill: #e2e8f0; font-size: 11px; font-weight: 600; }
.node .sub { fill: #94a3b8; font-size: 10px; }
.node .badge { fill: #93c5fd; font-size: 10px; }
.detail { border: 1px solid rgba(148, 163, 184, 0.16); border-radius: 8px; padding: 8px 10px; background: rgba(15, 23, 42, 0.7); max-height: 40%; overflow: auto; }
.detail-head { display: flex; gap: 10px; align-items: center; color: #e2e8f0; font-size: 12px; }
.detail-head .conf { color: #93c5fd; }
.detail-head .el-button { margin-left: auto; }
.finding-ids { color: #fbbf24; font-size: 11px; margin-top: 4px; }
.no-branch { color: #64748b; font-size: 12px; padding: 6px 0; }
.branch { border-top: 1px dashed rgba(148, 163, 184, 0.14); padding: 6px 0; }
.branch-top { display: flex; gap: 8px; align-items: center; font-size: 11px; color: #94a3b8; }
.btype { color: #cbd5e1; }
.bconf { color: #93c5fd; }
.bevidence { margin-left: auto; color: #64748b; }
.bhyp { color: #cbd5e1; font-size: 12px; margin: 3px 0; }
.bnote { color: #94a3b8; font-size: 11px; }
.bsteps { color: #60a5fa; font-size: 11px; margin-top: 2px; }
</style>
