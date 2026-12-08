import { getAccessToken } from '@/utils/auth'

/**
 * 任务事件 SSE 客户端。
 *
 * 后端契约：
 *   GET /api/v1/tasks/{id}/events/stream?since=
 *   id: <seq>
 *   event: <type>
 *   data: {"seq":1,"type":"thinking","payload":"...","createdAt":"..."}
 *   终态：data: {"type":"done","state":"done"}
 *
 * 设计要点：
 * - 带 Last-Event-ID 断线重连，cursor 只前进不后退；
 * - 收到 done 即终止，不再重连；
 * - fetch/定时器可注入，便于单元测试。
 */

const DEFAULT_BASE_DELAY = 1200
const DEFAULT_MAX_DELAY = 20000

/** 解析一个 SSE buffer，返回完整帧与剩余 buffer。 */
export function parseSseFrames(buffer) {
  const frames = []
  let rest = String(buffer || '')
  let index
  while ((index = rest.indexOf('\n\n')) >= 0) {
    const block = rest.slice(0, index)
    rest = rest.slice(index + 2)
    if (!block.trim()) continue
    const frame = { id: '', event: '', data: '' }
    for (const rawLine of block.split('\n')) {
      const line = rawLine.endsWith('\r') ? rawLine.slice(0, -1) : rawLine
      if (!line || line.startsWith(':')) continue
      const colon = line.indexOf(':')
      const field = colon === -1 ? line : line.slice(0, colon)
      const value = colon === -1 ? '' : line.slice(colon + 1).replace(/^ /, '')
      if (field === 'id') frame.id = value
      else if (field === 'event') frame.event = value
      else if (field === 'data') frame.data = frame.data ? `${frame.data}\n${value}` : value
    }
    if (frame.id || frame.event || frame.data) frames.push(frame)
  }
  return { frames, rest }
}

function toNumber(value, fallback = 0) {
  const n = Number(value)
  return Number.isFinite(n) ? n : fallback
}

/**
 * @param {Object} options
 * @param {string} options.taskId
 * @param {number} [options.since]
 * @param {(event:Object)=>void} [options.onEvent]
 * @param {(state:string|null)=>void} [options.onDone]
 * @param {(error:Error)=>void} [options.onError]
 * @param {()=>void} [options.onOpen]
 * @param {(info?:Object)=>void} [options.onClose]
 */
export function createTaskEventStream(options = {}) {
  const {
    taskId,
    since = 0,
    onEvent = () => {},
    onDone = () => {},
    onError = () => {},
    onOpen = () => {},
    onClose = () => {},
    fetchImpl = (input, init) => fetch(input, init),
    getToken = getAccessToken,
    apiBase = '/api',
    reconnectBaseDelay = DEFAULT_BASE_DELAY,
    maxReconnectDelay = DEFAULT_MAX_DELAY,
    retryLimit = Infinity,
    setTimeoutImpl = (fn, ms) => setTimeout(fn, ms),
    clearTimeoutImpl = (id) => clearTimeout(id)
  } = options

  let cursor = toNumber(since)
  let started = false
  let stopped = false
  let finished = false
  let attempts = 0
  let controller = null
  let retryTimer = null

  function abort() {
    if (controller) {
      controller.abort()
      controller = null
    }
  }

  function finish(state) {
    if (finished) return
    finished = true
    stopped = true
    if (retryTimer) {
      clearTimeoutImpl(retryTimer)
      retryTimer = null
    }
    abort()
    onDone(state == null ? null : String(state))
    onClose({ reason: 'done' })
  }

  function handleFrame(frame) {
    if (frame.id) {
      const seq = toNumber(frame.id, cursor)
      if (seq > cursor) cursor = seq
    }
    if (!frame.data) {
      if (frame.event === 'done') finish(null)
      return
    }
    let data
    try {
      data = JSON.parse(frame.data)
    } catch {
      data = { text: frame.data }
    }
    if (data?.type === 'done' || frame.event === 'done') {
      finish(data?.state ?? null)
      return
    }
    const seq = data?.seq != null ? toNumber(data.seq, cursor) : cursor
    if (seq > cursor) cursor = seq
    onEvent({
      seq,
      type: data?.type || frame.event || 'event',
      payload: data?.payload,
      createdAt: data?.createdAt || null
    })
  }

  function handleChunk(text) {
    const parsed = parseSseFrames(text)
    for (const frame of parsed.frames) {
      if (finished || stopped) return parsed.rest
      handleFrame(frame)
    }
    return parsed.rest
  }

  async function consume(response) {
    const body = response?.body
    if (!body || typeof body.getReader !== 'function') {
      const text = typeof response?.text === 'function' ? await response.text() : ''
      handleChunk(text)
      return
    }
    const reader = body.getReader()
    const decoder = typeof TextDecoder !== 'undefined' ? new TextDecoder() : null
    let buffer = ''
    try {
      while (!stopped && !finished) {
        const { value, done } = await reader.read()
        if (done) break
        const chunk = decoder ? decoder.decode(value, { stream: true }) : String(value)
        buffer += chunk
        const parsed = parseSseFrames(buffer)
        buffer = parsed.rest
        for (const frame of parsed.frames) {
          if (stopped || finished) break
          handleFrame(frame)
        }
      }
    } finally {
      if (finished || stopped) {
        try {
          await reader.cancel()
        } catch {
          /* 已关闭 */
        }
      }
    }
  }

  function scheduleReconnect() {
    if (stopped || finished) return
    if (attempts >= retryLimit) {
      onClose({ reason: 'retry-limit' })
      return
    }
    attempts += 1
    const delay = Math.min(reconnectBaseDelay * 2 ** (attempts - 1), maxReconnectDelay)
    retryTimer = setTimeoutImpl(() => {
      retryTimer = null
      connect()
    }, delay)
  }

  async function connect() {
    if (stopped || finished) return
    controller = new AbortController()
    const headers = { Accept: 'text/event-stream' }
    if (cursor > 0) headers['Last-Event-ID'] = String(cursor)
    let token = ''
    try {
      token = typeof getToken === 'function' ? getToken() || '' : ''
    } catch {
      token = ''
    }
    if (token) headers.Authorization = `Bearer ${token}`
    const url = `${apiBase}/v1/tasks/${encodeURIComponent(taskId)}/events/stream?since=${cursor}`
    try {
      const response = await fetchImpl(url, {
        method: 'GET',
        headers,
        signal: controller.signal,
        cache: 'no-store',
        credentials: 'same-origin'
      })
      if (!response || response.ok === false) {
        throw new Error(`SSE 连接失败 (${response?.status || 'network'})`)
      }
      attempts = 0
      onOpen()
      await consume(response)
    } catch (error) {
      if (stopped || finished) return
      if (error?.name === 'AbortError') return
      onError(error instanceof Error ? error : new Error(String(error)))
      scheduleReconnect()
      return
    }
    if (!stopped && !finished) scheduleReconnect()
  }

  return {
    start() {
      if (started || stopped) return
      started = true
      connect()
    },
    stop() {
      if (stopped) return
      stopped = true
      if (retryTimer) {
        clearTimeoutImpl(retryTimer)
        retryTimer = null
      }
      abort()
    },
    get cursor() {
      return cursor
    },
    get finished() {
      return finished
    },
    get attempts() {
      return attempts
    }
  }
}
