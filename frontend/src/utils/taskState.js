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
  action: '动作',
  observation: '观察',
  evidence: '证据',
  finding: '发现',
  report: '报告',
  intervention: '人工干预',
  error: '错误',
  warning: '警告',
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
  if (!value) return '—'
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
  if (!value) return '—'
  const date = new Date(value)
  const diff = Date.now() - date.getTime()
  if (!Number.isFinite(diff)) return '—'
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
