<template>
  <div class="attack-chain">
    <div class="chain-columns">
      <section v-for="column in columns" :key="column.key" class="chain-column" :data-test="`chain-column-${column.key}`">
        <div class="chain-head">
          <span class="chain-title">{{ column.label }}</span>
          <span class="small">{{ column.items.length }}</span>
        </div>
        <div v-if="!column.items.length" class="small chain-empty">暂无</div>
        <button
          v-for="item in column.items"
          :key="item.id"
          type="button"
          class="chain-node"
          :class="`is-${column.key}`"
          data-test="chain-node"
          @click="select(item)"
        >
          <span class="chain-node__dim">{{ item.dimension || 'hypothesis' }}</span>
          <strong>{{ item.claim || item.id }}</strong>
          <span class="small">
            {{ evidenceText(item) }} · {{ confidenceText(item.confidence) }}
          </span>
        </button>
      </section>
    </div>

    <div v-if="edgeRows.length" class="chain-edges" data-test="chain-edges">
      <span
        v-for="edge in edgeRows"
        :key="edge.key"
        class="chain-edge"
        :class="`is-${edge.status}`"
        data-test="chain-edge"
      >
        {{ edge.from }} → {{ edge.to }} · {{ edge.status }} · {{ edge.evidence }} 证据
      </span>
    </div>

    <EvidenceDrawer
      :open="drawerOpen"
      :node="selectedNode"
      :task-id="taskId"
      :edges="chain.edges || []"
      :nodes="allNodes"
      @close="drawerOpen = false"
    />
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import EvidenceDrawer from '@/components/EvidenceDrawer.vue'

const props = defineProps({
  chain: { type: Object, default: () => ({}) },
  taskId: { type: String, default: '' }
})
const emit = defineEmits(['select'])

const selectedNode = ref(null)
const drawerOpen = ref(false)

const columns = computed(() => [
  { key: 'candidate', label: '候选', items: props.chain.candidate || [] },
  { key: 'confirmed', label: '已确认', items: props.chain.confirmed || [] },
  { key: 'dead', label: '已排除', items: props.chain.dead || [] }
])

const allNodes = computed(() => [
  ...(props.chain.candidate || []),
  ...(props.chain.confirmed || []),
  ...(props.chain.dead || [])
])

const edgeRows = computed(() => {
  const byId = Object.fromEntries(allNodes.value.map((item) => [item.id, item.claim || item.id?.slice(0, 8)]))
  return (props.chain.edges || []).map((edge, index) => ({
    key: `${edge.from}-${edge.to}-${index}`,
    from: byId[edge.from] || edge.from?.slice(0, 8) || '—',
    to: byId[edge.to] || edge.to?.slice(0, 8) || '—',
    status: edge.status || 'candidate',
    evidence: (edge.evidence_ids || []).length
  }))
})

function select(item) {
  if (!item) return
  selectedNode.value = item
  drawerOpen.value = true
  emit('select', item)
}

function evidenceText(item) {
  if (!Array.isArray(item?.evidence_ids)) return '证据 —'
  return `${item.evidence_ids.length} 条证据`
}

function confidenceText(value) {
  if (value === null || value === undefined || String(value).trim() === '') return '置信度 —'
  const number = Number(value)
  if (!Number.isFinite(number)) return '置信度 —'
  return `${Math.round(Math.max(0, Math.min(1, number)) * 100)}%`
}
</script>

<style scoped>
.attack-chain {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.chain-columns {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

.chain-column {
  min-width: 0;
  padding: 14px;
  border: 1px solid var(--line);
  border-radius: var(--radius);
  background: var(--surface);
}

.chain-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
}

.chain-title {
  color: var(--text-2);
  font-family: var(--mono);
  font-size: 10px;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.chain-empty {
  padding: 12px 0;
}

.chain-node {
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

.chain-node:hover {
  border-color: var(--line-strong);
  background: var(--surface);
}

.chain-node.is-confirmed {
  border-color: color-mix(in srgb, var(--green) 38%, var(--line));
}

.chain-node.is-dead {
  opacity: 0.68;
}

.chain-node__dim {
  color: var(--text-3);
  font-family: var(--mono);
  font-size: 9.5px;
  text-transform: uppercase;
}

.chain-node strong {
  font-size: 12.5px;
  font-weight: 550;
  line-height: 1.42;
}

.chain-node small {
  color: var(--text-3);
}

.chain-edges {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  padding-top: 12px;
  border-top: 1px solid var(--line);
}

.chain-edge {
  padding: 4px 8px;
  border: 1px solid var(--line);
  border-radius: 6px;
  color: var(--text-3);
  font-family: var(--mono);
  font-size: 10px;
  transition: border-color 220ms ease;
}

.chain-edge.is-confirmed {
  border-color: color-mix(in srgb, var(--green) 34%, var(--line));
  color: var(--green);
}

.chain-edge.is-dead {
  opacity: 0.7;
}

@media (max-width: 900px) {
  .chain-columns {
    grid-template-columns: 1fr;
  }
}
</style>
