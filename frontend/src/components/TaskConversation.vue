<template>
  <section class="task-conversation" data-test="task-conversation" aria-label="与 AI 对话">
    <header class="conversation-head">
      <div class="conversation-head__title">
        <h3 class="section-title">与 AI 对话</h3>
        <p class="section-sub">
          显示你与 AI 的直接对话；工具执行进度显示在下方进度区，原始事件在任务面板查看。每 3 秒自动同步。
        </p>
      </div>
      <div class="conversation-head__meta">
        <span class="small" data-test="conversation-count">{{ totalDisplay }} 条对话</span>
        <el-button size="small" :loading="loading" data-test="conversation-refresh" @click="refresh">刷新</el-button>
        <el-button
          text
          circle
          aria-label="关闭对话"
          data-test="conversation-close"
          @click="$emit('close')"
        >
          <el-icon><Close /></el-icon>
        </el-button>
      </div>
    </header>

    <div v-if="error" class="inline-error" role="alert" data-test="conversation-error">
      <span>{{ error }}</span>
      <el-button link type="primary" data-test="conversation-retry" @click="retry">重试</el-button>
    </div>

    <div v-if="toolRows.length" class="tool-progress" data-test="tool-progress" aria-label="工具进度">
      <div class="tool-progress__head">
        <span class="small">工具进度</span>
        <span
          v-if="hiddenToolCount > 0"
          class="small tool-progress__count"
          data-test="tool-progress-count"
        >仅显示最近 {{ visibleToolRows.length }} / {{ toolRows.length }} 步</span>
        <span class="tool-progress__bar" :class="{ 'is-active': hasRunningTool }" aria-hidden="true"><i></i></span>
      </div>
      <div
        v-for="row in visibleToolRows"
        :key="row.key"
        class="tool-progress__row"
        :class="`is-${row.state}`"
        data-test="tool-progress-row"
        :data-state="row.state"
        :data-evidence-id="row.evidenceId"
      >
        <span class="tool-progress__dot" aria-hidden="true"></span>
        <span class="tool-progress__name mono" data-test="tool-progress-name">{{ row.tool }}</span>
        <span class="tool-progress__state" data-test="tool-progress-state">{{ row.stateText }}</span>
        <span v-if="row.evidenceId" class="tool-progress__evidence mono" data-test="tool-progress-evidence">
          evidence {{ row.evidenceId }}
        </span>
        <span v-if="row.errorText" class="tool-progress__error" data-test="tool-progress-error">{{ row.errorText }}</span>
      </div>
    </div>

    <div v-if="loading && !messages.length" class="conversation-skeleton" data-test="conversation-loading">
      <div v-for="i in 3" :key="i" class="skeleton-row"></div>
    </div>

    <div v-else-if="!displayRows.length && !error" class="empty-state conversation-empty" data-test="conversation-empty">
      <span class="empty-state__icon"><el-icon><ChatDotRound /></el-icon></span>
      <p class="empty-state__title">还没有直接对话</p>
      <p class="empty-state__text">在下方给当前任务发消息；AI 的回复和主动提问会出现在这里。</p>
    </div>

    <div v-else class="message-list" data-test="message-list">
      <article
        v-for="row in displayRows"
        :key="row.key"
        class="message-card message-bubble"
        :class="[`is-${row.senderKey}`, `is-kind-${row.kindKey}`]"
        :data-test="row.streaming ? 'streaming-message' : 'message-card'"
        :data-streaming="row.streaming ? 'true' : undefined"
      >
        <header class="message-card__head">
          <strong data-test="message-sender">{{ row.senderLabel }}</strong>
          <span v-if="row.showKind" class="message-kind" data-test="message-kind">{{ row.kindText }}</span>
          <span class="small message-time" data-test="message-time">{{ row.timeText }}</span>
        </header>
        <p class="message-content" data-test="message-content">{{ row.contentText }}<span v-if="row.streaming" class="stream-cursor" aria-hidden="true">▍</span></p>
      </article>
    </div>

    <div v-if="sending" class="conversation-status" role="status" data-test="conversation-sending">正在发送消息…</div>
    <div v-if="sendError" class="inline-error" role="alert" data-test="conversation-send-error">
      <span>{{ sendError }}</span>
    </div>

    <footer class="composer">
      <el-input
        v-model="draft"
        type="textarea"
        :rows="2"
        resize="vertical"
        placeholder="给当前任务发消息，例如：现在证据是什么？"
        aria-label="任务对话输入"
        data-test="conversation-input"
        @keydown.ctrl.enter.prevent="send"
      />
      <div class="composer__actions">
        <span class="small">Ctrl + Enter 发送 · 任务运行中可直接聊</span>
        <el-button
          type="primary"
          :loading="sending"
          :disabled="sending || !draft.trim()"
          data-test="conversation-send"
          @click="send"
        >
          {{ sending ? '发送中…' : '发送' }}
        </el-button>
      </div>
    </footer>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ChatDotRound, Close } from '@element-plus/icons-vue'
import { getTaskMessages, sendTaskMessage } from '@/api/tasks'
import { formatTime } from '@/utils/taskState'

const props = defineProps({
  taskId: { type: String, required: true },
  liveEvents: { type: Array, default: () => [] }
})
defineEmits(['close'])

const POLL_INTERVAL = 3000
const PAGE_LIMIT = 100
const MAX_PAGES_PER_SYNC = 50
const MISSING_TEXT = '暂无内容（字段缺失）'

const SENDER_LABELS = {
  user: '用户',
  assistant: 'AI 助手',
  ai: 'AI 助手',
  tool: '工具',
  system: '系统'
}

const KIND_LABELS = {
  text: '文本',
  message: '消息',
  tool_call: '工具调用',
  tool_result: '工具结果',
  tool: '工具',
  error: '错误',
  thinking: '推理',
  reasoning: '推理',
  assistant_text: '执行旁白',
  question: '向用户提问',
  note: '主动消息',
  progress: '进度同步',
  final_text: '最终回复',
  final_text: '最终回复',
  system: '系统消息'
}

const messages = ref([])
const toolCalls = ref([])
const streamEntries = ref([])
const draft = ref('')
const loading = ref(true)
const fetching = ref(false)
const sending = ref(false)
const error = ref('')
const sendError = ref('')
const total = ref(0)

let cursor = 0 // 最后已见消息 id，初始 0；不 +1
let pollTimer = null
let mounted = false
let orderCounter = 0
const processedEvents = new Set()

function isPlainObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
}

function hasOwn(obj, key) {
  return Object.prototype.hasOwnProperty.call(obj, key)
}

function safeStringify(value) {
  if (value === undefined) return ''
  if (typeof value === 'string') return value
  try {
    return JSON.stringify(value)
  } catch {
    return String(value)
  }
}

function decodeJsonString(value) {
  if (typeof value !== 'string') return value
  let parsed = value
  for (let depth = 0; depth < 2 && typeof parsed === 'string'; depth += 1) {
    const trimmed = parsed.trim()
    if (!trimmed || !['{', '[', '"'].includes(trimmed[0])) break
    try {
      parsed = JSON.parse(trimmed)
    } catch {
      break
    }
  }
  return parsed
}

function contentText(value) {
  if (value === null || value === undefined) return ''
  if (typeof value === 'string') return value
  if (Array.isArray(value)) {
    return value
      .map((item) => {
        if (typeof item === 'string') return item
        if (isPlainObject(item)) return contentText(item.text ?? item.content ?? item.message ?? item)
        return String(item)
      })
      .filter(Boolean)
      .join('\n')
  }
  if (isPlainObject(value)) {
    if (typeof value.text === 'string') return value.text
    if (typeof value.content === 'string') return value.content
    return safeStringify(value)
  }
  return String(value)
}

function fingerprintOf(message) {
  const hasPrimary = Boolean(message.content || message.toolCallId || message.toolName)
  const payloadPart = hasPrimary ? '' : safeStringify(message.payload)
  return [
    message.sender || '',
    message.kind || '',
    message.toolName || '',
    message.toolCallId || '',
    message.content || '',
    message.createdAt || '',
    payloadPart
  ].join('\u0001')
}

function normalizeMessage(raw, fallback = {}) {
  if (!isPlainObject(raw)) return null
  const idValue = raw.id ?? raw.messageId ?? raw.message_id ?? fallback.id
  const sender = String(raw.sender ?? raw.role ?? fallback.sender ?? 'assistant').trim().toLowerCase() || 'assistant'
  const kind = String(raw.kind ?? fallback.kind ?? 'text').trim() || 'text'
  const toolName = String(raw.toolName ?? raw.tool_name ?? raw.tool ?? fallback.toolName ?? '')
  const toolCallId = String(raw.toolCallId ?? raw.tool_call_id ?? raw.callId ?? raw.call_id ?? fallback.toolCallId ?? '')
  const content = contentText(raw.content ?? raw.text ?? raw.message ?? fallback.content ?? '')
  const payload = hasOwn(raw, 'payload') ? raw.payload : fallback.payload
  const createdAt = raw.createdAt ?? raw.created_at ?? fallback.createdAt ?? ''
  const taskId = raw.taskId ?? raw.task_id ?? fallback.taskId ?? props.taskId

  const message = {
    id: idValue === null || idValue === undefined || idValue === '' ? undefined : idValue,
    taskId,
    sender,
    content,
    kind,
    toolName,
    toolCallId,
    payload,
    createdAt
  }
  message._fingerprint = fingerprintOf(message)
  message._key = message.id !== undefined ? `id:${String(message.id)}` : `fp:${message._fingerprint}`
  return message
}

function messageFromLiveEvent(event) {
  if (!isPlainObject(event)) return null
  const type = String(event.type || event.event || '')
  if (!['message', 'user_message', 'assistant_message', 'system_message'].includes(type)) return null

  const decoded = decodeJsonString(event.payload)
  const defaultSender = type === 'user_message' ? 'user' : type === 'system_message' ? 'system' : 'assistant'

  if (isPlainObject(decoded)) {
    let data = decoded
    if (
      isPlainObject(data.message) &&
      data.content === undefined &&
      data.text === undefined &&
      data.sender === undefined
    ) {
      data = data.message
    }
    const hasMessageId = data.id !== undefined && data.id !== null && data.id !== ''
    const liveId = event.id !== undefined && event.id !== null && event.id !== ''
      ? `sse:${event.id}`
      : `sse:seq-${event.seq ?? ''}`
    return normalizeMessage(
      {
        ...data,
        id: hasMessageId ? data.id : (data.messageId ?? data.message_id ?? liveId),
        sender: data.sender ?? data.role ?? event.sender ?? defaultSender,
        createdAt: data.createdAt ?? data.created_at ?? event.createdAt
      },
      { taskId: props.taskId, sender: defaultSender, kind: 'text', createdAt: event.createdAt }
    )
  }

  // 纯文本 message 事件或非 JSON 字符串：保留全文，作为一条助手消息展示。
  const text = typeof event.payload === 'string' ? event.payload : contentText(event.payload)
  if (!text) return null
  const liveId = event.id !== undefined && event.id !== null && event.id !== ''
    ? `sse:${event.id}`
    : `sse:seq-${event.seq ?? ''}`
  return normalizeMessage(
    {
      id: liveId,
      sender: event.sender ?? defaultSender,
      content: text,
      kind: 'text',
      payload: event.payload,
      createdAt: event.createdAt
    },
    { taskId: props.taskId, sender: defaultSender, kind: 'text' }
  )
}

function mergeOne(existing, incoming) {
  const merged = { ...existing }
  for (const field of ['id', 'taskId', 'sender', 'kind', 'toolName', 'toolCallId', 'content', 'payload', 'createdAt']) {
    const value = incoming[field]
    if (value !== undefined && value !== null && value !== '') merged[field] = value
  }
  merged._fingerprint = incoming._fingerprint || existing._fingerprint
  // 如果先到的 SSE 消息没有 id、后来轮询补到了持久化 id，保留原 key/顺序即可稳定去重。
  merged._key = existing._key
  merged._order = existing._order
  return merged
}

function compareMessages(a, b) {
  const ta = Date.parse(a.createdAt)
  const tb = Date.parse(b.createdAt)
  if (Number.isFinite(ta) && Number.isFinite(tb) && ta !== tb) return ta - tb
  return (a._order || 0) - (b._order || 0)
}

function advanceCursorFromMessage(message) {
  const numericId = Number(message?.id)
  if (!Number.isFinite(numericId)) return
  const current = Number(cursor)
  if (!Number.isFinite(current) || numericId > current) cursor = numericId
}

function mergeMessages(incoming, fallbackTaskId = props.taskId) {
  const list = Array.isArray(incoming) ? incoming : []
  if (!list.length) return
  const working = [...messages.value]
  const byId = new Map()
  const byFingerprint = new Map()
  for (const item of working) {
    if (item.id !== undefined) byId.set(String(item.id), item)
    if (item._fingerprint) byFingerprint.set(item._fingerprint, item)
  }

  let changed = false
  const normalizedList = []
  for (const raw of list) {
    const normalized = normalizeMessage(raw, { taskId: fallbackTaskId })
    if (!normalized) continue
    normalizedList.push(normalized)
    const existing = (normalized.id !== undefined && byId.get(String(normalized.id))) ||
      (normalized._fingerprint && byFingerprint.get(normalized._fingerprint))
    if (existing) {
      const updated = mergeOne(existing, normalized)
      Object.assign(existing, updated)
      if (updated.id !== undefined) byId.set(String(updated.id), existing)
      if (updated._fingerprint) byFingerprint.set(updated._fingerprint, existing)
      changed = true
      continue
    }
    const item = { ...normalized, _order: (orderCounter += 1) }
    working.push(item)
    if (item.id !== undefined) byId.set(String(item.id), item)
    if (item._fingerprint) byFingerprint.set(item._fingerprint, item)
    changed = true
  }

  if (changed) {
    messages.value = working.sort(compareMessages)
    dropFinalizedStreams(normalizedList)
  }
}

function eventKey(event, index) {
  const type = String(event?.type || event?.event || '')
  const seq = event?.seq
  if (seq !== null && seq !== undefined && seq !== '') return `seq:${seq}:${type}`
  const id = event?.id
  if (id !== null && id !== undefined && id !== '') return `id:${id}:${type}`
  return `index:${index}:${type}`
}

function eventPayload(event) {
  const decoded = decodeJsonString(event?.payload)
  if (isPlainObject(decoded)) return decoded
  if (decoded === undefined || decoded === null || decoded === '') {
    if (!isPlainObject(event)) return decoded
    const extras = {}
    const ignored = new Set(['seq', 'type', 'event', 'id', 'createdAt', 'created_at', 'payload', 'dataId'])
    for (const [key, value] of Object.entries(event)) {
      if (!ignored.has(key) && value !== undefined) extras[key] = value
    }
    return Object.keys(extras).length ? extras : decoded
  }
  return decoded
}

function firstValue(source, keys) {
  if (!isPlainObject(source)) return undefined
  for (const key of keys) {
    const value = source[key]
    if (value !== null && value !== undefined && value !== '') return value
  }
  return undefined
}

function recordAssistantDelta(event) {
  const payload = eventPayload(event)
  if (!isPlainObject(payload)) return
  const delta = payload.delta ?? payload.text ?? payload.content
  if (typeof delta !== 'string' || !delta) return
  const turn = payload.turn ?? payload.turn_id ?? ''
  const modelCall = payload.model_call ?? payload.modelCall ?? ''
  const key = `stream:${String(turn)}:${String(modelCall)}`
  const existing = streamEntries.value.find((entry) => entry.key === key)
  if (existing) {
    existing.text += delta
    return
  }
  streamEntries.value.push({
    key,
    turn,
    modelCall,
    text: delta,
    order: (orderCounter += 1)
  })
}

function recordToolCall(event, index) {
  const payload = eventPayload(event)
  if (!isPlainObject(payload)) return
  const name = firstValue(payload, ['name', 'tool_name', 'toolName', 'tool'])
  const callId = firstValue(payload, ['tool_call_id', 'toolCallId', 'call_id', 'id'])
  const key = callId ? `call:${String(callId)}` : `call:event:${String(event?.seq ?? index)}`
  const existing = toolCalls.value.find((entry) => entry.key === key)
  if (existing) {
    if (name) existing.tool = String(name)
    existing.state = 'running'
    existing.errorText = ''
    return
  }
  toolCalls.value.push({
    key,
    callId: callId ? String(callId) : '',
    tool: name ? String(name) : '未知工具',
    state: 'running',
    evidenceId: '',
    errorText: ''
  })
}

function toolStatusOf(source) {
  if (!isPlainObject(source)) return ''
  const status = firstValue(source, ['status', 'state', 'outcome', 'result_status'])
  if (status !== undefined) {
    const normalized = String(status).trim().toLowerCase()
    if (['ok', 'success', 'succeeded', 'done', 'completed', 'passed'].includes(normalized)) return 'ok'
    if (['error', 'failed', 'failure', 'timeout', 'blocked', 'denied', 'invalid', 'cancelled', 'canceled'].includes(normalized)) return 'error'
  }
  const http = firstValue(source, ['http_status', 'status_code', 'httpStatus', 'statusCode'])
  if (http !== undefined) {
    const code = Number(http)
    if (Number.isFinite(code)) return code >= 400 ? 'error' : 'ok'
  }
  return ''
}

function recordToolResult(event, index, forceError = false) {
  const payload = eventPayload(event)
  if (!isPlainObject(payload)) return
  const callId = firstValue(payload, ['tool_call_id', 'toolCallId', 'call_id', 'id'])
  const name = firstValue(payload, ['name', 'tool_name', 'toolName', 'tool'])
  let result = payload.result ?? payload.output ?? payload.observation ?? payload.value
  if (typeof result === 'string') {
    const decoded = decodeJsonString(result)
    if (decoded !== result) result = decoded
  }
  const key = callId ? `call:${String(callId)}` : `call:event:${String(event?.seq ?? index)}`
  let entry = toolCalls.value.find((item) => item.key === key)
  if (!entry) {
    entry = {
      key,
      callId: callId ? String(callId) : '',
      tool: name ? String(name) : '未知工具',
      state: 'running',
      evidenceId: '',
      errorText: ''
    }
    toolCalls.value.push(entry)
  } else if (name) {
    entry.tool = String(name)
  }

  let state = 'unknown'
  if (forceError || payload.ok === false || payload.success === false) state = 'error'
  const embeddedError = firstValue(payload, ['error', 'error_msg', 'errorMsg', 'error_message', 'reason'])
    ?? (isPlainObject(result) ? firstValue(result, ['error', 'error_msg', 'errorMsg', 'error_message', 'reason']) : undefined)
  if (embeddedError) state = 'error'
  if (state !== 'error') {
    const outer = toolStatusOf(payload)
    const inner = toolStatusOf(result)
    if (outer === 'error' || inner === 'error') state = 'error'
    else if (outer === 'ok' || inner === 'ok' || payload.ok === true || payload.success === true) state = 'ok'
  }
  entry.state = state

  const evidence = firstValue(payload, ['evidence_id', 'evidenceId'])
    ?? (isPlainObject(result) ? firstValue(result, ['evidence_id', 'evidenceId']) : undefined)
    ?? (isPlainObject(result?.evidence) ? firstValue(result.evidence, ['id', 'evidence_id']) : undefined)
  if (evidence !== undefined) entry.evidenceId = String(evidence)

  if (state === 'error') {
    const rawError = embeddedError ?? firstValue(payload, ['message']) ?? (isPlainObject(result) ? firstValue(result, ['message']) : undefined)
    entry.errorText = rawError ? truncate(String(rawError), 160) : '工具返回失败'
  } else {
    entry.errorText = ''
  }
}

function truncate(text, max = 160) {
  const value = String(text || '').trim()
  if (value.length <= max) return value
  return `${value.slice(0, max)}…`
}

function turnOfMessage(message) {
  const payload = decodeJsonString(message?.payload)
  if (isPlainObject(payload)) return payload.turn ?? payload.turn_id
  return undefined
}

function canFinalizeStream(message) {
  const sender = String(message?.sender || '').toLowerCase()
  const kind = String(message?.kind || '').toLowerCase()
  if (!['assistant', 'ai'].includes(sender)) return false
  if (['tool_call', 'tool_result', 'tool', 'thinking', 'reasoning', 'thinking_delta', 'action', 'observation', 'evidence', 'error', 'progress'].includes(kind)) return false
  return Boolean(String(message?.content || '').trim())
}

function dropFinalizedStreams(candidates) {
  if (!streamEntries.value.length) return
  const finals = (Array.isArray(candidates) ? candidates : []).filter(canFinalizeStream)
  if (!finals.length) return
  const comparable = (text) => String(text || '').replace(/[\s，。,.!?！？：:；;、"'"'（）()]/g, '')
  const remaining = streamEntries.value.filter((entry) => {
    const streamText = String(entry.text || '').trim()
    if (!streamText) return false
    const streamComparable = comparable(streamText)
    return !finals.some((message) => {
      const finalText = String(message.content || '').trim()
      if (!finalText) return false
      if (finalText === streamText || finalText.startsWith(streamText)) return true
      const finalComparable = comparable(finalText)
      if (streamComparable && finalComparable && (finalComparable === streamComparable || finalComparable.startsWith(streamComparable))) return true
      const turn = turnOfMessage(message)
      return entry.turn !== '' && entry.turn !== null && entry.turn !== undefined && turn !== undefined && String(turn) === String(entry.turn)
    })
  })
  if (remaining.length !== streamEntries.value.length) streamEntries.value = remaining
}

function resetEventProjection() {
  processedEvents.clear()
  toolCalls.value = []
  streamEntries.value = []
}

const NON_DIALOG_KINDS = new Set([
  'tool_call',
  'tool_result',
  'tool',
  'assistant_text',
  'thinking',
  'reasoning',
  'thinking_delta',
  'action',
  'observation',
  'evidence',
  'error'
])

function isDirectDialog(message) {
  const sender = String(message?.sender || '').toLowerCase()
  const kind = String(message?.kind || '').toLowerCase()
  if (sender === 'tool' || NON_DIALOG_KINDS.has(kind)) return false
  return ['user', 'assistant', 'ai', 'system'].includes(sender)
}

// The persistent message table also stores execution trace rows (tool_call,
// tool_result, assistant_text narration).  The chat window is deliberately
// limited to direct human<->AI dialogue; the task event stream shows the rest.
const dialogMessages = computed(() => messages.value.filter(isDirectDialog))

const rows = computed(() =>
  dialogMessages.value.map((message) => {
    const senderKey = String(message.sender || '').toLowerCase().replace(/[^a-z0-9_-]/g, '') || 'unknown'
    const kindKey = String(message.kind || '').toLowerCase().replace(/[^a-z0-9_-]/g, '') || 'unknown'
    return {
      key: message._key,
      msg: message,
      senderKey,
      senderLabel: SENDER_LABELS[senderKey] || message.sender || '未知角色',
      kindKey,
      kindText: KIND_LABELS[String(message.kind || '').toLowerCase()] || message.kind || '未知类型',
      showKind: ['question', 'note', 'progress'].includes(kindKey),
      timeText: formatTime(message.createdAt),
      contentText: message.content && String(message.content).trim() ? message.content : MISSING_TEXT
    }
  })
)

const streamingRows = computed(() =>
  streamEntries.value
    .filter((entry) => String(entry.text || '').length > 0)
    .map((entry) => ({
      key: `streaming:${entry.key}`,
      msg: entry,
      senderKey: 'assistant',
      senderLabel: SENDER_LABELS.assistant,
      kindKey: 'message',
      kindText: KIND_LABELS.message,
      showKind: false,
      timeText: '生成中…',
      contentText: entry.text,
      streaming: true
    }))
)

const displayRows = computed(() => [...rows.value, ...streamingRows.value])

const TOOL_STATE_TEXT = {
  running: '进行中',
  ok: '返回ok',
  error: '错误',
  unknown: '返回（状态未知）'
}

const toolRows = computed(() =>
  toolCalls.value.map((entry) => ({
    ...entry,
    stateText: TOOL_STATE_TEXT[entry.state] || TOOL_STATE_TEXT.unknown
  }))
)
// 聊天窗优先留给真正的人机对话。完整工具轨迹在事件/调查页，聊天里只保留最近几步。
const MAX_VISIBLE_TOOL_ROWS = 4
const visibleToolRows = computed(() => toolRows.value.slice(-MAX_VISIBLE_TOOL_ROWS))
const hiddenToolCount = computed(() => Math.max(0, toolRows.value.length - visibleToolRows.value.length))
const hasRunningTool = computed(() => toolCalls.value.some((entry) => entry.state === 'running'))

const totalDisplay = computed(() => rows.value.length)

function pageDataOf(res) {
  const data = res && typeof res === 'object' && hasOwn(res, 'data') ? res.data : res
  return isPlainObject(data) ? data : {}
}

async function loadMessages({ initial = false } = {}) {
  if (fetching.value || !mounted) return
  fetching.value = true
  if (initial) loading.value = true
  try {
    if (typeof getTaskMessages !== 'function') throw new Error('任务消息接口不可用')
    let pages = 0
    let received = 0
    let caughtUp = false

    while (mounted && !caughtUp && pages < MAX_PAGES_PER_SYNC) {
      const requestCursor = cursor
      const res = await getTaskMessages(props.taskId, requestCursor, PAGE_LIMIT)
      const data = pageDataOf(res)
      const items = Array.isArray(data.items) ? data.items : []
      mergeMessages(items, props.taskId)
      received += items.length
      pages += 1

      const totalNumber = Number(data.total)
      if (Number.isFinite(totalNumber)) total.value = totalNumber
      else if (!total.value) total.value = messages.value.length

      const lastId = items.length ? (items[items.length - 1]?.id ?? items[items.length - 1]?.messageId ?? items[items.length - 1]?.message_id) : undefined
      const hasNext = data.nextSince !== undefined && data.nextSince !== null && data.nextSince !== ''
      const nextCursor = hasNext ? data.nextSince : (lastId !== undefined ? lastId : requestCursor)
      const advanced = String(nextCursor) !== String(requestCursor)
      if (advanced) cursor = nextCursor

      const knownTotal = Number(data.total)
      const hasMoreByTotal = Number.isFinite(knownTotal) && received < knownTotal
      if (!items.length || !advanced) caughtUp = true
      else if (!initial && items.length < PAGE_LIMIT) caughtUp = true
      else if (items.length < PAGE_LIMIT && !hasMoreByTotal) caughtUp = true
      else if (pages >= MAX_PAGES_PER_SYNC) caughtUp = true
    }
    error.value = ''
  } catch (e) {
    error.value = e?.message || '任务消息加载失败'
  } finally {
    fetching.value = false
    if (initial) loading.value = false
  }
}

function refresh() {
  return loadMessages({ initial: !messages.value.length })
}

function retry() {
  return loadMessages({ initial: !messages.value.length })
}

async function send() {
  const content = draft.value.trim()
  if (!content || sending.value) return
  sending.value = true
  sendError.value = ''
  const snapshot = draft.value
  try {
    if (typeof sendTaskMessage !== 'function') throw new Error('任务消息发送接口不可用')
    const res = await sendTaskMessage(props.taskId, content)
    if (draft.value === snapshot) draft.value = ''
    const created = res && typeof res === 'object' && hasOwn(res, 'data') ? res.data : null
    if (isPlainObject(created)) {
      mergeMessages([created], props.taskId)
      // 后端消息 id 单调递增（BIGINT）；刚创建的用户消息就是最后已见的持久化消息。
      advanceCursorFromMessage(created)
    }
  } catch (e) {
    sendError.value = e?.message || '消息发送失败，请稍后重试'
  } finally {
    sending.value = false
  }
}

function startPolling() {
  if (pollTimer) window.clearInterval(pollTimer)
  pollTimer = window.setInterval(() => {
    loadMessages({ initial: false })
  }, POLL_INTERVAL)
}

function stopPolling() {
  if (pollTimer) {
    window.clearInterval(pollTimer)
    pollTimer = null
  }
}

watch(
  () => props.liveEvents,
  (events) => {
    if (!Array.isArray(events) || !events.length) return
    const liveMessages = []
    for (let index = 0; index < events.length; index += 1) {
      const event = events[index]
      if (!isPlainObject(event)) continue
      const key = eventKey(event, index)
      if (processedEvents.has(key)) continue
      processedEvents.add(key)
      const type = String(event.type || event.event || '')
      if (type === 'assistant_delta') {
        recordAssistantDelta(event)
        continue
      }
      if (type === 'tool_call') {
        recordToolCall(event, index)
        continue
      }
      if (type === 'tool_result' || type === 'tool_error' || type === 'tool_output') {
        recordToolResult(event, index, type === 'tool_error')
        continue
      }
      const message = messageFromLiveEvent(event)
      if (message) liveMessages.push(message)
    }
    if (liveMessages.length) mergeMessages(liveMessages, props.taskId)
  },
  { immediate: true, deep: true }
)

watch(draft, () => {
  if (sendError.value) sendError.value = ''
})

watch(
  () => props.taskId,
  (next, prev) => {
    if (!next || next === prev) return
    messages.value = []
    resetEventProjection()
    cursor = 0
    total.value = 0
    error.value = ''
    sendError.value = ''
    orderCounter = 0
    loading.value = true
    if (mounted) {
      stopPolling()
      startPolling()
      loadMessages({ initial: true })
    }
  }
)

onMounted(() => {
  mounted = true
  loadMessages({ initial: true })
  startPolling()
})

onBeforeUnmount(() => {
  mounted = false
  stopPolling()
})
</script>

<style scoped>
.task-conversation {
  display: flex;
  flex-direction: column;
  gap: 10px;
  height: 100%;
  min-height: 0;
  padding: 14px;
  border: 1px solid var(--line);
  border-radius: 16px;
  background: var(--surface);
  box-shadow: 0 18px 48px rgba(0, 0, 0, 0.18);
}

.conversation-head {
  display: flex;
  flex: none;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.conversation-head__title {
  min-width: 0;
}

.conversation-head .section-title {
  margin: 0 0 3px;
  font-size: 15px;
}

.conversation-head .section-sub {
  margin: 0;
  font-size: 11.5px;
  line-height: 1.5;
}

.conversation-head__meta {
  display: flex;
  align-items: center;
  gap: 4px;
  flex: none;
}

.tool-progress {
  flex: none;
  display: flex;
  flex-direction: column;
  gap: 5px;
  max-height: 168px;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: 8px 10px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-2);
}

.tool-progress__count {
  flex: none;
  white-space: nowrap;
  font-size: 10.5px;
}

.tool-progress__head {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--text-2);
}

.tool-progress__bar {
  flex: 1;
  height: 3px;
  overflow: hidden;
  border-radius: 2px;
  background: var(--fill);
}

.tool-progress__bar i {
  display: block;
  width: 100%;
  height: 100%;
  border-radius: 2px;
  background: var(--line-strong);
}

.tool-progress__bar.is-active i {
  background: var(--blue);
  animation: pulse 1.4s ease-in-out infinite;
}

.tool-progress__row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 8px;
  min-width: 0;
  font-size: 11.5px;
}

.tool-progress__dot {
  width: 6px;
  height: 6px;
  flex: none;
  border-radius: 50%;
  background: var(--text-3);
}

.tool-progress__row.is-running .tool-progress__dot { background: var(--blue); }
.tool-progress__row.is-ok .tool-progress__dot { background: var(--green); }
.tool-progress__row.is-error .tool-progress__dot { background: var(--red); }

.tool-progress__name {
  color: var(--text);
  font-size: 11.5px;
  font-weight: 600;
}

.tool-progress__state {
  color: var(--text-2);
}

.tool-progress__row.is-error .tool-progress__state {
  color: var(--red);
}

.tool-progress__evidence {
  color: var(--text-2);
  font-size: 10.5px;
  word-break: break-all;
}

.tool-progress__error {
  flex-basis: 100%;
  color: var(--red);
  font-size: 11px;
  overflow-wrap: anywhere;
}

.stream-cursor {
  margin-left: 2px;
  color: var(--text-3);
  animation: pulse 1.1s ease-in-out infinite;
}

.conversation-skeleton {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 8px;
}

.skeleton-row {
  height: 58px;
  border-radius: var(--radius-sm);
  background: var(--fill);
  animation: pulse 1.4s ease-in-out infinite;
}

.conversation-empty {
  flex: 1;
  min-height: 160px;
}

.message-list {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  gap: 10px;
  min-height: 0;
  max-height: none;
  overflow-y: auto;
  padding: 4px 4px 4px 0;
}

.message-card {
  /* Keep every chat bubble at content height in the scrollable flex column. */
  flex: 0 0 auto;
  align-self: flex-start;
  max-width: 88%;
  padding: 8px 12px;
  border: 1px solid var(--line);
  border-radius: 14px 14px 14px 4px;
  background: var(--surface-2);
}

.message-card.is-user {
  align-self: flex-end;
  border-radius: 14px 14px 4px 14px;
  border-color: color-mix(in srgb, var(--blue) 28%, var(--line));
  background: color-mix(in srgb, var(--blue) 11%, var(--surface-2));
}

.message-card.is-system {
  align-self: center;
  max-width: 100%;
  background: var(--fill);
}

.message-card.is-kind-question {
  border-color: color-mix(in srgb, var(--orange) 38%, var(--line));
  background: color-mix(in srgb, var(--orange) 7%, var(--surface-2));
}

.message-card__head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 7px;
}

.message-card__head strong {
  font-size: 11.5px;
  font-weight: 650;
  color: var(--text-2);
}

.message-kind {
  padding: 1px 6px;
  border: 1px solid var(--line);
  border-radius: 999px;
  background: var(--surface);
  color: var(--text-2);
  font-size: 10px;
}

.message-time {
  flex: none;
  margin-left: auto;
  color: var(--text-3);
  font-size: 10.5px;
}

.message-content {
  margin: 5px 0 0;
  color: var(--text);
  font-size: 13px;
  line-height: 1.65;
  white-space: pre-wrap;
  word-break: break-word;
  overflow-wrap: anywhere;
  user-select: text;
}

.conversation-status {
  flex: none;
  padding: 6px 9px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-2);
  color: var(--text-2);
  font-size: 12px;
}

.composer {
  display: flex;
  flex: none;
  flex-direction: column;
  gap: 8px;
  padding: 10px;
  border: 1px solid var(--line);
  border-radius: var(--radius);
  background: var(--surface-2);
}

.composer__actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.inline-error {
  flex: none;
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
  overflow-wrap: anywhere;
}

@keyframes pulse {
  50% { opacity: 0.55; }
}
</style>
