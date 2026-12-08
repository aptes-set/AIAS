<template>
  <section class="event-stream">
    <header class="event-stream__head">
      <div>
        <h3 class="section-title">事件流</h3>
        <p class="section-sub">SSE 实时推送，断线后带 Last-Event-ID 续传，再失败时自动轮询。</p>
      </div>
      <div class="event-stream__meta">
        <span class="stream-chip" :class="`is-${state}`" data-test="stream-state">
          <i class="stream-chip__dot"></i>{{ stateText }}
        </span>
        <el-button size="small" :loading="loading" @click="$emit('refresh')">刷新</el-button>
      </div>
    </header>

    <div v-if="error" class="inline-error" role="alert" data-test="event-error">
      <span>{{ error }}</span>
      <el-button link type="primary" @click="$emit('retry')">重试</el-button>
    </div>

    <div v-if="loading && !events.length" class="event-skeleton">
      <div v-for="i in 4" :key="i" class="skeleton-row"></div>
    </div>

    <div v-else-if="!events.length" class="empty-state" data-test="event-empty">
      <span class="empty-state__icon"><el-icon><Clock /></el-icon></span>
      <p class="empty-state__title">还没有事件</p>
      <p class="empty-state__text">任务开始执行后，推理、动作和观察会按顺序出现在这里。</p>
    </div>

    <div v-else class="event-list" data-test="event-list">
      <article v-for="event in events" :key="event.seq" class="event-card">
        <details>
          <summary class="event-card__head">
            <span class="event-seq">#{{ event.seq }}</span>
            <strong>{{ label(event.type) }}</strong>
            <span class="event-type mono">{{ event.type }}</span>
            <span class="small event-time">{{ time(event.createdAt) }}</span>
          </summary>
          <p class="event-summary">{{ summary(event) }}</p>
          <pre v-if="payloadText(event)" class="event-payload">{{ payloadText(event) }}</pre>
        </details>
      </article>
    </div>
  </section>
</template>

<script setup>
import { computed } from 'vue'
import { Clock } from '@element-plus/icons-vue'
import { eventLabel, formatTime, parsePayload } from '@/utils/taskState'

const props = defineProps({
  events: { type: Array, default: () => [] },
  state: { type: String, default: 'idle' },
  loading: { type: Boolean, default: false },
  error: { type: String, default: '' }
})
defineEmits(['retry', 'refresh'])

const STATE_TEXT = {
  idle: '未连接',
  connecting: '连接中',
  open: '已连接',
  retrying: '重连中',
  polling: '轮询兜底',
  done: '已结束'
}

const stateText = computed(() => STATE_TEXT[props.state] || props.state)

function label(type) {
  return eventLabel(type)
}

function time(value) {
  return formatTime(value)
}

function payloadOf(event) {
  return parsePayload(event?.payload)
}

function summary(event) {
  const payload = payloadOf(event)
  if (payload?.message) return payload.message
  if (payload?.text) return payload.text
  if (payload?.to) return `${payload.from || '—'} → ${payload.to}${payload.reason ? ` · ${payload.reason}` : ''}`
  const json = JSON.stringify(payload)
  return json === '{}' ? '（无载荷）' : json.slice(0, 180)
}

function payloadText(event) {
  const payload = payloadOf(event)
  if (!payload || !Object.keys(payload).length) return ''
  try {
    return JSON.stringify(payload, null, 2)
  } catch {
    return String(payload)
  }
}
</script>

<style scoped>
.event-stream {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.event-stream__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}

.event-stream__meta {
  display: flex;
  align-items: center;
  gap: 8px;
}

.stream-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 9px;
  border: 1px solid var(--line);
  border-radius: 999px;
  background: var(--surface-2);
  color: var(--text-2);
  font-size: 11px;
  transition: border-color 220ms ease, color 220ms ease;
}

.stream-chip__dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--text-3);
}

.stream-chip.is-open {
  border-color: color-mix(in srgb, var(--green) 36%, var(--line));
  color: var(--green);
}

.stream-chip.is-open .stream-chip__dot {
  background: var(--green);
}

.stream-chip.is-retrying,
.stream-chip.is-connecting {
  border-color: color-mix(in srgb, var(--orange) 34%, var(--line));
  color: var(--orange);
}

.stream-chip.is-retrying .stream-chip__dot,
.stream-chip.is-connecting .stream-chip__dot {
  background: var(--orange);
}

.stream-chip.is-polling {
  border-color: color-mix(in srgb, var(--blue) 30%, var(--line));
  color: var(--blue);
}

.stream-chip.is-polling .stream-chip__dot {
  background: var(--blue);
}

.event-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-height: 560px;
  overflow-y: auto;
  padding-right: 4px;
}

.event-card {
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-2);
  overflow: hidden;
}

.event-card details > summary {
  list-style: none;
  cursor: pointer;
}

.event-card details > summary::-webkit-details-marker {
  display: none;
}

.event-card__head {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
}

.event-card__head:hover {
  background: var(--fill);
}

.event-seq {
  color: var(--text-3);
  font-family: var(--mono);
  font-size: 10px;
}

.event-card__head strong {
  font-size: 12.5px;
  font-weight: 550;
}

.event-type {
  color: var(--text-3);
  font-size: 10px;
}

.event-time {
  margin-left: auto;
  flex: none;
}

.event-summary {
  margin: 0;
  padding: 0 12px 10px;
  color: var(--text-2);
  font-size: 12px;
  line-height: 1.6;
}

.event-payload {
  max-height: 260px;
  margin: 0;
  padding: 12px;
  overflow: auto;
  border-top: 1px solid var(--line);
  background: var(--surface);
  color: var(--text-2);
  font-size: 11px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-word;
}

.event-skeleton {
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
