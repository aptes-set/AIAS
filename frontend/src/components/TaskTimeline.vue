<template>
  <section class="task-timeline">
    <header class="timeline-head">
      <div>
        <h3 class="section-title">时间线</h3>
        <p class="section-sub">状态、工具、证据和发现的统一时间线（来自 /timeline 接口）。</p>
      </div>
      <el-button size="small" :loading="loading" @click="$emit('refresh')">刷新</el-button>
    </header>

    <div v-if="error" class="inline-error" role="alert" data-test="timeline-error">
      <span>{{ error }}</span>
      <el-button link type="primary" @click="$emit('retry')">重试</el-button>
    </div>

    <div v-if="loading && !items.length" class="timeline-skeleton">
      <div v-for="i in 4" :key="i" class="skeleton-row"></div>
    </div>

    <div v-else-if="!items.length && !error" class="empty-state" data-test="timeline-empty">
      <span class="empty-state__icon"><el-icon><Clock /></el-icon></span>
      <p class="empty-state__title">还没有时间线记录</p>
      <p class="empty-state__text">任务状态变化和工具执行后，会在这里汇总。</p>
    </div>

    <ol v-else-if="items.length" class="timeline" data-test="timeline-list">
      <li v-for="(item, index) in items" :key="item.seq ?? index" class="timeline__item">
        <span class="timeline__dot" :class="`is-${tone(item.kind)}`"></span>
        <div class="timeline__body">
          <div class="row-between">
            <strong>{{ item.title || item.kind || '记录' }}</strong>
            <span class="small">{{ time(item.createdAt) }}</span>
          </div>
          <p v-if="item.detail" class="small timeline__detail">{{ item.detail }}</p>
          <div class="timeline__meta">
            <span v-if="item.kind" class="tag">{{ kindLabel(item.kind) }}</span>
            <span v-if="item.refId" class="mono small">ref {{ shortId(item.refId) }}</span>
          </div>
        </div>
      </li>
    </ol>
  </section>
</template>

<script setup>
import { Clock } from '@element-plus/icons-vue'
import { formatTime } from '@/utils/taskState'

const props = defineProps({
  items: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false },
  error: { type: String, default: '' }
})
defineEmits(['retry', 'refresh'])

const KIND_LABELS = {
  state: '状态',
  state_changed: '状态',
  tool: '工具',
  action: '动作',
  evidence: '证据',
  finding: '发现',
  intervention: '人工干预',
  report: '报告',
  error: '错误'
}

function kindLabel(kind) {
  return KIND_LABELS[kind] || kind
}

function tone(kind) {
  if (kind === 'error') return 'failed'
  if (kind === 'finding' || kind === 'evidence') return 'done'
  if (kind === 'tool' || kind === 'action') return 'running'
  if (kind === 'intervention') return 'waiting'
  return 'stopped'
}

function time(value) {
  return formatTime(value)
}

function shortId(id) {
  return String(id || '').slice(0, 8)
}
</script>

<style scoped>
.task-timeline {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.timeline-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}

.timeline {
  margin: 4px 0 0 6px;
  padding: 0;
  border-left: 1px solid var(--line);
  list-style: none;
}

.timeline__item {
  position: relative;
  display: flex;
  gap: 12px;
  padding: 0 0 20px 16px;
}

.timeline__dot {
  position: absolute;
  left: -4px;
  top: 4px;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--text-3);
}

.timeline__dot.is-done { background: var(--green); }
.timeline__dot.is-failed { background: var(--red); }
.timeline__dot.is-waiting { background: var(--orange); }
.timeline__dot.is-running { background: var(--blue); }

.timeline__body {
  flex: 1;
  min-width: 0;
}

.timeline__body strong {
  font-size: 12.5px;
  font-weight: 600;
}

.timeline__detail {
  margin: 3px 0 0;
  line-height: 1.6;
  word-break: break-word;
}

.timeline__meta {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 6px;
}

.tag {
  padding: 1px 7px;
  border: 1px solid var(--line);
  border-radius: 5px;
  color: var(--text-2);
  font-size: 10.5px;
}

.timeline-skeleton {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.skeleton-row {
  height: 40px;
  border-radius: var(--radius-sm);
  background: var(--fill);
  animation: pulse 1.4s ease-in-out infinite;
}

.inline-error {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 9px 12px;
  border: 1px solid rgba(215, 0, 21, 0.18);
  border-radius: var(--radius-sm);
  background: rgba(215, 0, 21, 0.05);
  color: var(--red);
  font-size: 12.5px;
}

@keyframes pulse {
  50% { opacity: 0.55; }
}
</style>
