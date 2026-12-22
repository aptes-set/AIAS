<template>
  <section class="event-stream">
    <header class="event-stream__head">
      <div>
        <h3 class="section-title">事件流</h3>
        <p class="section-sub">SSE 实时推送；断线后带 Last-Event-ID 续传，重连失败时自动轮询，恢复后回到实时流。</p>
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

    <div v-else-if="!events.length && !error" class="empty-state" data-test="event-empty">
      <span class="empty-state__icon"><el-icon><Clock /></el-icon></span>
      <p class="empty-state__title">还没有事件</p>
      <p class="empty-state__text">任务开始执行后，推理、动作和观察会按顺序出现在这里。</p>
    </div>

    <div v-else-if="events.length" class="event-list" data-test="event-list">
      <article v-for="row in rows" :key="row.key" class="event-card" data-test="event-card">
        <div class="event-card__head">
          <div class="event-card__title">
            <span class="event-seq">#{{ row.seqText }}</span>
            <strong>{{ row.label }}</strong>
            <span class="event-type mono" data-test="event-type">{{ row.typeText }}</span>
            <span v-if="row.showEventName" class="event-type mono">SSE {{ row.eventName }}</span>
            <span v-if="row.idText" class="event-id mono" data-test="event-id">id {{ row.idText }}</span>
          </div>
          <span class="small event-time" data-test="event-time">{{ row.timeText }}</span>
        </div>
        <p class="event-summary" data-test="event-summary">{{ row.display.summary }}</p>
        <ul v-if="row.display.refs.length" class="event-refs" data-test="event-refs">
          <li v-for="ref in row.display.refs" :key="ref" class="event-ref mono">{{ ref }}</li>
        </ul>
        <details v-if="row.display.fullText" class="event-raw" data-test="event-raw">
          <summary>原始载荷</summary>
          <pre class="event-payload" data-test="event-payload">{{ row.display.fullText }}</pre>
        </details>
      </article>
    </div>
  </section>
</template>

<script setup>
import { computed } from 'vue'
import { Clock } from '@element-plus/icons-vue'
import { describeTaskEvent, eventLabel, formatTime } from '@/utils/taskState'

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

const rows = computed(() => {
  const list = Array.isArray(props.events) ? props.events : []
  return list.map((event, index) => {
    const type = event?.type || event?.event || ''
    const eventName = event?.event || ''
    const hasSeq = event?.seq !== null && event?.seq !== undefined && event?.seq !== ''
    const hasId = event?.id !== null && event?.id !== undefined && event?.id !== ''
    const display = describeTaskEvent(event || {})
    return {
      key: `${hasSeq ? event.seq : (hasId ? event.id : index)}-${type || 'event'}-${index}`,
      seqText: hasSeq ? String(event.seq) : '序号缺失',
      label: eventLabel(type),
      typeText: type || '类型缺失',
      eventName,
      showEventName: Boolean(eventName && eventName !== type),
      idText: hasId ? String(event.id) : '',
      timeText: formatTime(event?.createdAt),
      display
    }
  })
})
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
  max-height: 720px;
  overflow-y: auto;
  padding-right: 4px;
}

.event-card {
  /* flex-column scroll lists shrink children by default; without this every
     card collapses to its 2px border when there are enough events. */
  flex: 0 0 auto;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-2);
  overflow: hidden;
}

.event-card__head {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 10px 12px 8px;
}

.event-card__title {
  display: flex;
  flex: 1;
  min-width: 0;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.event-seq {
  color: var(--text-3);
  font-family: var(--mono);
  font-size: 10px;
}

.event-card__title strong {
  font-size: 12.5px;
  font-weight: 550;
}

.event-type,
.event-id {
  color: var(--text-3);
  font-size: 10px;
  overflow-wrap: anywhere;
}

.event-time {
  flex: none;
  margin-left: auto;
  color: var(--text-3);
}

.event-summary {
  margin: 0;
  padding: 0 12px 12px;
  color: var(--text);
  font-size: 13px;
  line-height: 1.7;
  white-space: pre-wrap;
  word-break: break-word;
  overflow-wrap: anywhere;
  user-select: text;
}

.event-refs {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin: 0;
  padding: 0 12px 10px;
  list-style: none;
}

.event-ref {
  max-width: 100%;
  padding: 2px 7px;
  border: 1px solid var(--line);
  border-radius: 999px;
  background: var(--surface);
  color: var(--text-2);
  font-size: 11px;
  line-height: 1.5;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.event-raw {
  border-top: 1px solid var(--line);
}

.event-raw > summary {
  padding: 8px 12px;
  color: var(--text-2);
  font-size: 11.5px;
  cursor: pointer;
  user-select: none;
}

.event-payload {
  max-height: 360px;
  margin: 0;
  padding: 12px;
  overflow: auto;
  border-top: 1px solid var(--line);
  background: var(--surface);
  color: var(--text-2);
  font-family: var(--mono);
  font-size: 11.5px;
  line-height: 1.65;
  white-space: pre-wrap;
  word-break: break-word;
  overflow-wrap: anywhere;
  user-select: text;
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
