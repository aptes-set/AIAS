const LABELS = {
  created: '已创建',
  planning: '规划中',
  running: '运行中',
  waiting_user: '等待输入',
  waiting_login: '等待登录',
  waiting_captcha: '等待验证码',
  waiting_credential: '等待凭据',
  waiting_approval: '等待审批',
  blocked_biometric: '需要浏览器接管',
  finalizing: '生成报告',
  done: '已完成',
  stopped: '已停止',
  failed: '失败'
}

/**
 * 任务列表分页归一化。
 * 契约 { items, total, page, size }；兼容灰度期的裸数组返回。
 */
export function normalizeTaskPage(data, fallback = {}) {
  const page = Number(fallback.page) > 0 ? Number(fallback.page) : 1
  const size = Number(fallback.size) > 0 ? Number(fallback.size) : 20
  if (Array.isArray(data)) {
    return { items: data, total: data.length, page, size: data.length || size }
  }
  const items = Array.isArray(data?.items) ? data.items : []
  return {
    items,
    total: Number.isFinite(Number(data?.total)) ? Number(data.total) : items.length,
    page: Number(data?.page) > 0 ? Number(data.page) : page,
    size: Number(data?.size) > 0 ? Number(data.size) : size
  }
}

export function stateLabel(state) {
  return LABELS[state] || state || '未知'
}

const EVENT_LABELS = {
  task_created: '任务创建',
  state_changed: '状态变化',
  thinking: '推理',
  thinking_delta: '推理增量',
  reasoning: '推理',
  reasoning_delta: '推理增量',
  action: '动作',
  observation: '观察',
  evidence: '证据',
  finding: '发现',
  report: '报告',
  intervention: '人工干预',
  error: '错误',
  warning: '警告',
  message: '任务消息',
  user_message: '用户消息',
  assistant_message: 'AI 消息',
  system_message: '系统消息',
  tool_call: '工具调用',
  tool_result: '工具结果',
  tool_output: '工具输出',
  tool_error: '工具错误',
  assistant_delta: '回复增量',
  reasoning_delta: '推理增量',
  text_delta: '文本增量',
  content_delta: '文本增量',
  final_text: '最终回复',
  done: '结束'
}

export function eventLabel(type) {
  return EVENT_LABELS[type] || type || '事件'
}

export function stateKind(state) {
  if (state === 'running' || state === 'planning' || state === 'created') return 'running'
  if (state === 'done') return 'done'
  if (state === 'failed') return 'failed'
  if (state === 'stopped') return 'stopped'
  if (state === 'finalizing') return 'running'
  if (state === 'blocked_biometric') return 'waiting'
  if (state?.startsWith('waiting_')) return 'waiting'
  return 'stopped'
}

export function isWaiting(state) {
  return Boolean(state && state.startsWith('waiting_'))
}

export function isTerminal(state) {
  return state === 'done' || state === 'stopped' || state === 'failed'
}

export function waitingPrompt(state) {
  return {
    waiting_user: {
      title: '需要你的输入',
      text: '任务暂停，等待你补充信息或确认下一步。',
      action: '提交输入'
    },
    waiting_login: {
      title: '需要登录目标',
      text: '按站点 Adapter 人工填写登录信息，或改用浏览器接管。',
      action: '提交登录'
    },
    waiting_captcha: {
      title: '需要人工验证码',
      text: '目标要求验证码。请在浏览器中完成验证，然后把结果提交给任务。',
      action: '提交验证码'
    },
    waiting_credential: {
      title: '需要登录凭据',
      text: '任务需要登录目标。提交凭据后继续，不会写入报告。',
      action: '提交凭据'
    },
    waiting_approval: {
      title: '等待审批',
      text: '下一步操作需要你的批准。',
      action: '批准并继续'
    },
    blocked_biometric: {
      title: '刷脸验证不支持',
      text: '该站点要求刷脸，自动流程无法完成，请使用浏览器接管。',
      action: '打开浏览器'
    }
  }[state] || { title: '等待中', text: '', action: '继续' }
}

export function formatTime(value) {
  if (value === null || value === undefined || String(value).trim() === '') return '时间缺失'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return String(value)
  return date.toLocaleString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit'
  })
}

export function relativeTime(value) {
  if (value === null || value === undefined || String(value).trim() === '') return '时间缺失'
  const date = new Date(value)
  const diff = Date.now() - date.getTime()
  if (!Number.isFinite(diff)) return '时间缺失'
  const minutes = Math.round(diff / 60000)
  if (minutes < 1) return '刚刚'
  if (minutes < 60) return `${minutes} 分钟前`
  const hours = Math.round(minutes / 60)
  if (hours < 24) return `${hours} 小时前`
  return `${Math.round(hours / 24)} 天前`
}

export function parsePayload(payload) {
  if (!payload) return {}
  if (typeof payload === 'object') return payload
  try {
    return JSON.parse(payload)
  } catch {
    return { text: String(payload) }
  }
}

export function eventTone(type) {
  if (type?.includes('fail') || type?.includes('error')) return 'failed'
  if (type?.includes('wait')) return 'waiting'
  if (type?.includes('done') || type?.includes('confirm')) return 'done'
  if (type?.includes('action') || type?.includes('tool')) return 'running'
  return 'stopped'
}

const EVENT_FIELD_LABELS = {
  message: '消息',
  text: '文本',
  thinking: '推理',
  reasoning: '推理',
  reasoning_content: '推理',
  thought: '推理',
  delta: '增量',
  content: '内容',
  final_text: '最终文本',
  finalText: '最终文本',
  reply: '回复',
  answer: '回答',
  summary: '摘要',
  prompt: '提示词',
  tool_name: '工具',
  toolName: '工具',
  tool: '工具',
  tool_call_id: '调用 ID',
  tool_call_ids: '调用 ID',
  toolCallId: '调用 ID',
  call_id: '调用 ID',
  arguments: '参数',
  args: '参数',
  parameters: '参数',
  input: '输入',
  result: '结果',
  output: '输出',
  observation: '观察',
  error: '错误',
  evidence_id: '证据 ID',
  evidenceId: '证据 ID',
  evidence_ids: '证据 IDs',
  evidenceIds: '证据 IDs',
  evidence: '证据',
  status: '状态',
  state: '状态',
  from: '原状态',
  to: '新状态',
  actor: '执行者',
  reason: '原因',
  action: '动作',
  sender: '发送方',
  role: '角色',
  kind: '类型',
  type: '类型',
  id: 'ID',
  message_id: '消息 ID',
  messageId: '消息 ID'
}

const REF_FIELDS = new Set([
  'tool_call_id',
  'toolCallId',
  'call_id',
  'callId',
  'tool_use_id',
  'toolUseId',
  'evidence_id',
  'evidenceId',
  'evidence_ids',
  'evidenceIds',
  'id',
  'message_id',
  'messageId',
  'event_id',
  'eventId',
  'finding_id',
  'findingId',
  'report_id',
  'reportId',
  'task_id',
  'taskId',
  'session_id',
  'sessionId',
  'trace_id',
  'traceId'
])

function isPlainObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
}

/**
 * payload 可以是对象、JSON 字符串、普通文本，少数上游还会二次 JSON 编码。
 * 这里只做“把承载容器解开”，不改写/截断里面的任何字段。
 */
function decodeDisplayPayload(raw) {
  let value = raw
  for (let depth = 0; depth < 3 && typeof value === 'string'; depth += 1) {
    const trimmed = value.trim()
    if (!trimmed) return ''
    const looksJson = trimmed.startsWith('{') || trimmed.startsWith('[') || trimmed.startsWith('"')
    if (!looksJson) break
    try {
      value = JSON.parse(trimmed)
    } catch {
      break
    }
  }
  return value
}

function stringifyDisplayValue(value) {
  if (value === null || value === undefined) return ''
  if (typeof value === 'string') return value
  if (typeof value === 'number' || typeof value === 'boolean' || typeof value === 'bigint') {
    return String(value)
  }
  try {
    const json = JSON.stringify(value, null, 2)
    return json === undefined ? String(value) : json
  } catch {
    return String(value)
  }
}

function collectEventRefs(source) {
  const refs = []
  const seen = new Set()
  if (!isPlainObject(source)) return refs

  function add(label, value) {
    if (value === null || value === undefined || value === '') return
    if (Array.isArray(value)) {
      for (const item of value) add(label, item)
      return
    }
    if (isPlainObject(value)) {
      if (value.id !== undefined) add(label, value.id)
      return
    }
    const text = `${label}: ${String(value)}`
    if (!seen.has(text)) {
      seen.add(text)
      refs.push(text)
    }
  }

  for (const [key, value] of Object.entries(source)) {
    if (REF_FIELDS.has(key)) {
      let label = key
      if (key === 'evidence_ids' || key === 'evidenceIds') label = 'evidence_id'
      else if (key === 'toolCallId') label = 'tool_call_id'
      else if (key === 'callId') label = 'call_id'
      add(label, value)
    } else if (key === 'evidence' && isPlainObject(value)) {
      add('evidence_id', value.id)
    }
  }
  return refs
}

/**
 * 任务事件/消息的共享展示描述。
 *
 * 返回值：
 *   summary  - 提取后的可读文本（所有关键字段都保留，不截断）
 *   fullText - 完整原始载荷（对象会 pretty-print，JSON 字符串先解析）
 *   missing  - 是否完全没有可展示内容
 *   refs     - 关联 ID 列表，例如 `tool_call_id: call_1`、`evidence_id: ev-1`
 *
 * 缺失内容统一返回“暂无内容（字段缺失）”，不使用横线占位。
 */
export function describeTaskEvent(event) {
  const source = event && typeof event === 'object' ? event : {}
  let rawPayload = source.payload
  if (rawPayload === undefined || rawPayload === null || (typeof rawPayload === 'string' && rawPayload.trim() === '')) {
    // SSE 事件可能把 data 里的字段展开在事件顶层；payload 为空时回退到这些真实字段。
    const extras = {}
    const ignored = new Set(['seq', 'type', 'event', 'id', 'createdAt', 'created_at', 'payload', 'dataId'])
    for (const [key, value] of Object.entries(source)) {
      if (!ignored.has(key) && value !== undefined) extras[key] = value
    }
    rawPayload = Object.keys(extras).length ? extras : undefined
  }

  const missingSummary = '暂无内容（字段缺失）'
  if (rawPayload === undefined) {
    return { summary: missingSummary, fullText: '', missing: true, refs: [] }
  }

  const decoded = decodeDisplayPayload(rawPayload)
  const fullText = typeof decoded === 'string' ? decoded : stringifyDisplayValue(decoded)
  const refs = collectEventRefs(decoded)

  if (decoded === null || decoded === undefined || (typeof decoded === 'string' && decoded.trim() === '')) {
    return { summary: missingSummary, fullText, missing: true, refs }
  }

  if (!isPlainObject(decoded) && !Array.isArray(decoded)) {
    return { summary: String(decoded), fullText, missing: false, refs }
  }

  if (Array.isArray(decoded)) {
    if (!decoded.length) return { summary: missingSummary, fullText, missing: true, refs }
    return { summary: fullText, fullText, missing: false, refs }
  }

  const entries = []
  for (const [key, value] of Object.entries(decoded)) {
    if (value === null || value === undefined) continue
    if (typeof value === 'string' && value.trim() === '') continue
    const label = EVENT_FIELD_LABELS[key] || key
    entries.push(`${label}: ${stringifyDisplayValue(value)}`)
  }

  if (!entries.length) {
    return { summary: missingSummary, fullText, missing: true, refs }
  }
  return { summary: entries.join('\n'), fullText, missing: false, refs }
}
