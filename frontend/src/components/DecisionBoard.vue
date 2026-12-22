<template>
  <div class="decision-board">
    <section class="board-model">
      <div class="board-model__head">
        <span class="board-model__label">目标 / 信任边界</span>
        <span class="board-model__url mono">{{ target.url || '未建立目标模型' }}</span>
      </div>
      <div class="board-model__grid">
        <div class="board-model__group">
          <span class="board-model__key">技术栈</span>
          <div class="tag-row">
            <span v-for="item in target.tech_stack || []" :key="item" class="tag">{{ item }}</span>
            <span v-if="!(target.tech_stack || []).length" class="small">等待侦察证据</span>
          </div>
        </div>
        <div class="board-model__group">
          <span class="board-model__key">角色</span>
          <div class="tag-row">
            <span v-for="item in target.actors || []" :key="item" class="tag">{{ item }}</span>
            <span v-if="!(target.actors || []).length" class="small">未识别</span>
          </div>
        </div>
        <div class="board-model__group">
          <span class="board-model__key">信任边界</span>
          <div class="tag-row">
            <span v-for="item in target.trust_boundaries || []" :key="item" class="tag">{{ item }}</span>
            <span v-if="!(target.trust_boundaries || []).length" class="small">未建模</span>
          </div>
        </div>
        <div class="board-model__group">
          <span class="board-model__key">攻击面</span>
          <div class="tag-row">
            <span v-for="item in (target.attack_surface || []).slice(0, 8)" :key="item" class="tag tag--mono">{{ item }}</span>
            <span v-if="!(target.attack_surface || []).length" class="small">未发现</span>
          </div>
        </div>
      </div>
    </section>

    <div class="board-columns">
      <section
        v-for="column in columns"
        :key="column.key"
        class="board-column"
        :class="`board-column--${column.key}`"
        :data-test="`column-${column.key}`"
      >
        <header class="board-column__head">
          <span class="board-column__title">{{ column.label }}</span>
          <span class="board-column__count">{{ column.items.length }}</span>
        </header>
        <p v-if="!column.items.length" class="small board-empty">{{ column.empty }}</p>
        <button
          v-for="node in column.items"
          :key="node.id"
          type="button"
          class="board-node"
          :class="[column.key === 'candidate' ? 'board-node--candidate' : '', `is-${column.key}`]"
          data-test="board-node"
          @click="select(node)"
        >
          <span class="board-node__dim">{{ node.dimension || 'hypothesis' }}</span>
          <strong class="board-node__claim">{{ node.claim || node.id }}</strong>
          <span class="board-node__meta">
            {{ evidenceCount(node) }} 条证据 · 置信度 {{ percent(node.confidence) }}
          </span>
          <span class="board-node__bar" aria-hidden="true">
            <i :style="{ width: percentWidth(node.confidence) }"></i>
          </span>
        </button>
      </section>
    </div>

    <section class="board-dead">
      <button
        type="button"
        class="dead-toggle"
        :aria-expanded="deadOpen ? 'true' : 'false'"
        data-test="dead-toggle"
        @click="deadOpen = !deadOpen"
      >
        <span class="dead-toggle__label">已排除</span>
        <span class="dead-toggle__count">{{ deadNodes.length }}</span>
        <span class="dead-toggle__chev" :class="{ 'is-open': deadOpen }" aria-hidden="true">⌄</span>
      </button>
      <div v-if="deadOpen" class="dead-body" data-test="dead-body">
        <p v-if="!deadNodes.length" class="small board-empty">没有已排除的假设。</p>
        <button
          v-for="node in deadNodes"
          :key="node.id"
          type="button"
          class="board-node is-dead"
          data-test="board-node"
          @click="select(node)"
        >
          <span class="board-node__dim">{{ node.dimension || 'hypothesis' }}</span>
          <strong class="board-node__claim">{{ node.claim || node.id }}</strong>
          <span class="board-node__meta">{{ evidenceCount(node) }} 条证据 · 置信度 {{ percent(node.confidence) }}</span>
        </button>
      </div>
    </section>

    <section v-if="attempts.length" class="board-attempts">
      <h3 class="subhead">最近尝试</h3>
      <div class="attempt-list">
        <div v-for="item in attempts.slice(-8).reverse()" :key="item.id" class="attempt-row">
          <div class="row-between">
            <strong>{{ item.tool }}</strong>
            <span class="small">{{ item.status }}</span>
          </div>
          <span class="mono small">{{ (item.args_hash || '').slice(0, 12) }} → {{ (item.result_hash || '').slice(0, 12) }}</span>
        </div>
      </div>
    </section>

    <EvidenceDrawer
      :open="drawerOpen"
      :node="selectedNode"
      :task-id="taskId"
      :edges="chainEdges"
      :nodes="allNodes"
      @close="closeDrawer"
    />
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import EvidenceDrawer from '@/components/EvidenceDrawer.vue'

const props = defineProps({
  tree: { type: Object, default: () => ({}) },
  chain: { type: Object, default: () => ({}) },
  taskId: { type: String, default: '' }
})
const emit = defineEmits(['select'])

const selectedNode = ref(null)
const drawerOpen = ref(false)
const deadOpen = ref(false)

const target = computed(() => props.tree?.target || {})
const attempts = computed(() => (Array.isArray(props.tree?.attempts) ? props.tree.attempts : []))
const chainEdges = computed(() => (Array.isArray(props.chain?.edges) ? props.chain.edges : []))

function chainList(key) {
  const value = props.chain ? props.chain[key] : null
  return Array.isArray(value) ? value : []
}

function dedupe(list) {
  const seen = new Set()
  const out = []
  for (const item of list) {
    const id = item?.id || item?.nodeId
    if (!id || seen.has(id)) continue
    seen.add(id)
    out.push(item)
  }
  return out
}

const verifyingNodes = computed(() =>
  dedupe([
    ...chainList('verifying'),
    ...(Array.isArray(props.tree?.hypotheses) ? props.tree.hypotheses : []).filter((h) => h.status === 'verifying')
  ])
)

const candidateNodes = computed(() => {
  const verifying = new Set(verifyingNodes.value.map((node) => node.id))
  return dedupe([
    ...chainList('candidate'),
    ...(Array.isArray(props.tree?.hypotheses) ? props.tree.hypotheses : []).filter((h) =>
      ['open', 'pending', 'candidate'].includes(h.status)
    )
  ]).filter((node) => !verifying.has(node.id))
})

// confirmed 只来自接口的 confirmed，不从 tree 状态推断。
const confirmedNodes = computed(() => dedupe(chainList('confirmed')))

const deadNodes = computed(() =>
  dedupe([
    ...chainList('dead'),
    ...(Array.isArray(props.tree?.hypotheses) ? props.tree.hypotheses : []).filter((h) =>
      ['dead', 'rejected'].includes(h.status)
    )
  ])
)

const columns = computed(() => [
  { key: 'candidate', label: '候选', empty: '暂无候选假设', items: candidateNodes.value },
  { key: 'verifying', label: '验证中', empty: '暂无验证中的假设', items: verifyingNodes.value },
  { key: 'confirmed', label: '已确认', empty: '暂无已确认假设', items: confirmedNodes.value }
])

const allNodes = computed(() =>
  dedupe([
    ...candidateNodes.value,
    ...verifyingNodes.value,
    ...confirmedNodes.value,
    ...deadNodes.value,
    ...chainList('candidate')
  ])
)

function evidenceCount(node) {
  if (Array.isArray(node?.evidence_ids)) return node.evidence_ids.length
  if (node?.evidence_count === null || node?.evidence_count === undefined || node?.evidence_count === '') return '—'
  const count = Number(node?.evidence_count)
  return Number.isFinite(count) ? count : '—'
}

function percent(value) {
  if (value === null || value === undefined || String(value).trim() === '') return '—'
  const number = Number(value)
  if (!Number.isFinite(number)) return '—'
  return `${Math.round(Math.max(0, Math.min(1, number)) * 100)}%`
}

function percentWidth(value) {
  if (value === null || value === undefined || String(value).trim() === '') return '0%'
  const number = Number(value)
  if (!Number.isFinite(number)) return '0%'
  return `${Math.round(Math.max(0, Math.min(1, number)) * 100)}%`
}

function select(node) {
  if (!node) return
  selectedNode.value = node
  drawerOpen.value = true
  emit('select', node)
}

function closeDrawer() {
  drawerOpen.value = false
}

defineExpose({ closeDrawer })
</script>

<style scoped>
.decision-board {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.board-model {
  padding: 16px 18px;
  border: 1px solid var(--line);
  border-radius: var(--radius);
  background: var(--surface-2);
}

.board-model__head {
  display: flex;
  align-items: baseline;
  gap: 12px;
  flex-wrap: wrap;
}

.board-model__label {
  color: var(--text-3);
  font-family: var(--mono);
  font-size: 10px;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.board-model__url {
  color: var(--text);
  font-size: 12px;
  word-break: break-all;
}

.board-model__grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 14px;
  margin-top: 14px;
}

.board-model__group {
  min-width: 0;
}

.board-model__key {
  display: block;
  margin-bottom: 6px;
  color: var(--text-3);
  font-size: 11px;
  font-weight: 550;
}

.tag-row {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}

.tag {
  padding: 2px 7px;
  border: 1px solid var(--line);
  border-radius: 5px;
  color: var(--text-2);
  font-size: 10.5px;
}

.tag--mono {
  font-family: var(--mono);
}

.board-columns {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
  align-items: start;
}

.board-column {
  min-width: 0;
  padding: 14px;
  border: 1px solid var(--line);
  border-radius: var(--radius);
  background: var(--surface);
}

.board-column--verifying {
  background: var(--surface-2);
}

.board-column__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
}

.board-column__title {
  color: var(--text-2);
  font-family: var(--mono);
  font-size: 10px;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.board-column__count {
  color: var(--text-3);
  font-family: var(--mono);
  font-size: 10.5px;
}

.board-empty {
  margin: 4px 0 6px;
  padding: 12px 0;
}

.board-node {
  display: flex;
  flex-direction: column;
  gap: 4px;
  width: 100%;
  margin-bottom: 8px;
  padding: 10px 11px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-2);
  color: var(--text);
  font: inherit;
  text-align: left;
  cursor: pointer;
  transition: border-color 220ms ease, background-color 220ms ease;
}

.board-node:hover {
  border-color: var(--line-strong);
  background: var(--surface);
}

.board-node.is-verifying {
  border-color: color-mix(in srgb, var(--blue) 26%, var(--line));
}

.board-node.is-confirmed {
  border-color: color-mix(in srgb, var(--green) 38%, var(--line));
}

.board-node.is-dead {
  opacity: 0.68;
}

.board-node__dim {
  color: var(--text-3);
  font-family: var(--mono);
  font-size: 9.5px;
  letter-spacing: 0.04em;
  text-transform: uppercase;
}

.board-node__claim {
  font-size: 12.5px;
  font-weight: 550;
  line-height: 1.42;
}

.board-node__meta {
  color: var(--text-2);
  font-size: 11px;
}

.board-node__bar {
  display: block;
  height: 3px;
  margin-top: 2px;
  overflow: hidden;
  border-radius: 2px;
  background: var(--fill);
}

.board-node__bar i {
  display: block;
  height: 100%;
  border-radius: 2px;
  background: var(--blue);
  transition: width 220ms ease;
}

.board-node.is-confirmed .board-node__bar i {
  background: var(--green);
}

.board-dead {
  border: 1px solid var(--line);
  border-radius: var(--radius);
  background: var(--surface);
  overflow: hidden;
}

.dead-toggle {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  min-height: 42px;
  padding: 0 14px;
  border: 0;
  background: transparent;
  color: var(--text-2);
  font: inherit;
  font-size: 12px;
  cursor: pointer;
}

.dead-toggle:hover {
  background: var(--fill);
}

.dead-toggle__label {
  font-weight: 550;
}

.dead-toggle__count {
  color: var(--text-3);
  font-family: var(--mono);
  font-size: 10.5px;
}

.dead-toggle__chev {
  margin-left: auto;
  color: var(--text-3);
  transition: transform 220ms cubic-bezier(0.32, 0.72, 0, 1);
}

.dead-toggle__chev.is-open {
  transform: rotate(180deg);
}

.dead-body {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
  padding: 4px 14px 14px;
  animation: dead-in 220ms cubic-bezier(0.32, 0.72, 0, 1);
}

@keyframes dead-in {
  from {
    opacity: 0;
    transform: translateY(-4px);
  }
  to {
    opacity: 1;
    transform: translateY(0);
  }
}

.board-attempts {
  padding: 14px 16px;
  border: 1px solid var(--line);
  border-radius: var(--radius);
  background: var(--surface);
}

.board-attempts .subhead {
  margin: 0 0 8px;
}

.attempt-list {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 4px 16px;
}

.attempt-row {
  padding: 8px 0;
  border-top: 1px solid var(--line);
}

.attempt-row strong {
  font-size: 12px;
  font-weight: 550;
}

.attempt-row .mono {
  display: block;
  margin-top: 2px;
  color: var(--text-3);
  font-size: 10.5px;
  word-break: break-all;
}

@media (max-width: 1100px) {
  .board-model__grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .board-columns {
    grid-template-columns: 1fr;
  }
  .dead-body {
    grid-template-columns: 1fr;
  }
  .attempt-list {
    grid-template-columns: 1fr;
  }
}
</style>
