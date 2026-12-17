import { getAccessToken } from '@/utils/auth'

/**
 * 任务事件 SSE 客户端。
 *
 * 后端契约：
 *   GET /api/v1/tasks/{id}/events/stream?since=<下一条期望的 seq>
 *   id: <seq>
 *   event: <type>
 *   data: {"seq":1,"type":"thinking","payload":"...","createdAt":"..."}
 *   终态：data: {"type":"done","state":"done"}
 *
 * 设计要点：
 * - SSE 帧支持 LF / CRLF / CR 换行、跨 chunk 半帧、单 chunk 多帧、多行 data、注释心跳；
 * - TextDecoder 使用 stream 模式，流结束时 flush 尾部 UTF-8 字节并处理无空行的末帧；
 * - cursor 是“下一条期望的 seq”：初始为 since，收到 seq=N 的事件后前进到 N+1；
 * - 重连带 ?since=cursor 与 Last-Event-ID=<最后已收 id，即 cursor-1>；
 * - 同 seq 只触发一次 onEvent，id 也可推进 cursor；
 * - 收到 done 立即终止，不再重连；普通断线指数退避重连，达到 retryLimit 后
 *   onClose({ reason: 'retry-limit' })，由页面继续轮询兜底；
 * - fetch/定时器可注入，便于单元测试。
 */

const DEFAULT_BASE_DELAY = 1200
const DEFAULT_MAX_DELAY = 20000

function createFrameAccumulator() {
  return {
    id: '',
    event: '',
    dataLines: [],
    hasData: false
  }
}

function resetFrame(acc) {
  acc.id = ''
  acc.event = ''
  acc.dataLines = []
  acc.hasData = false
}

/**
 * 解析 SSE buffer，返回完整帧与尚未形成完整帧的剩余 buffer。
 *
 * 行结束符按 SSE 规范支持 LF、CRLF、CR。一个空行结束一帧；如果末尾没有空行，
 * 非 flush 模式会把该半帧原样留在 rest，flush 模式会在流结束时把它作为末帧返回。
 * 注释行（以 : 开头）只用于心跳/忽略，不产生帧。
 *
 * @param {string|Uint8Array} buffer
 * @param {{flush?: boolean}} [options]
 * @returns {{frames: Array<{id:string,event:string,data:string}>, rest:string}}
 */
export function parseSseFrames(buffer, { flush = false } = {}) {
  const text = String(buffer ?? '')
  const frames = []
  const acc = createFrameAccumulator()
  let pos = 0
  // 当前未完成帧在 text 中的起点。rest 必须从帧起点而不是 pos 截取，
  // 否则末尾已经读完字段行、只是缺少空行终止的帧会被下一次 parse 丢掉。
  let frameStart = 0

  function dispatch() {
    if (acc.id || acc.event || acc.hasData) {
      frames.push({
        id: acc.id,
        event: acc.event,
        data: acc.dataLines.join('\n')
      })
    }
    resetFrame(acc)
  }

  function consumeLine(line) {
    if (line === '') {
      dispatch()
      return
    }
    if (line.startsWith(':')) return

    const colon = line.indexOf(':')
    const field = colon === -1 ? line : line.slice(0, colon)
    const rawValue = colon === -1 ? '' : line.slice(colon + 1)
    const value = rawValue.startsWith(' ') ? rawValue.slice(1) : rawValue

    if (field === 'data') {
      acc.dataLines.push(value)
      acc.hasData = true
    } else if (field === 'id') {
      acc.id = value
    } else if (field === 'event') {
      acc.event = value
    }
  }

  while (pos < text.length) {
    let end = pos
    while (end < text.length && text[end] !== '\n' && text[end] !== '\r') end += 1
    if (end >= text.length) break

    let separatorLength = 1
    if (text[end] === '\r') {
      if (end + 1 < text.length && text[end + 1] === '\n') {
        separatorLength = 2
      }
    }

    const line = text.slice(pos, end)
    consumeLine(line)
    pos = end + separatorLength
    if (line === '') frameStart = pos
  }

  if (flush) {
    if (pos < text.length) {
      consumeLine(text.slice(pos))
      pos = text.length
    }
    // 流结束后，即便最后一帧没有以空行收尾，也必须交付。
    dispatch()
    return { frames, rest: '' }
  }

  return { frames, rest: text.slice(frameStart) }
}

function toNumber(value, fallback = 0) {
  const n = Number(value)
  return Number.isFinite(n) ? n : fallback
}

function toNumeric(value) {
  if (value === null || value === undefined || value === '') return null
  const n = Number(value)
  return Number.isFinite(n) ? n : null
}

function hasOwn(obj, key) {
  return Object.prototype.hasOwnProperty.call(obj, key)
}

/**
 * @param {Object} options
 * @param {string} options.taskId
 * @param {number} [options.since] 下一条期望的 seq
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

  const initialCursor = Math.max(0, toNumber(since, 0))
  // cursor = 下一条期望的 seq（最后已见 seq + 1）
  let cursor = initialCursor
  let hasLastSeen = false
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

  function advanceCursorTo(seq) {
    const numeric = toNumeric(seq)
    if (numeric === null) return
    if (numeric + 1 > cursor) cursor = numeric + 1
    hasLastSeen = true
  }

  function handleFrame(frame) {
    if (finished || stopped) return
    if (!frame.data) {
      if (frame.event === 'done') {
        finish(null)
        return
      }
      // 只有 id/event、没有 data 的帧不产生 onEvent；但 id 仍可推进续传位置。
      if (frame.id) advanceCursorTo(frame.id)
      return
    }

    const rawData = frame.data
    let parsed
    let parsedOk = false
    try {
      parsed = JSON.parse(rawData)
      parsedOk = true
    } catch {
      parsedOk = false
    }

    const isObjectEnvelope = parsedOk && parsed && typeof parsed === 'object' && !Array.isArray(parsed)
    const dataObj = isObjectEnvelope ? parsed : {}
    const dataEvent = typeof dataObj.event === 'string' ? dataObj.event : ''
    const rawDone = rawData.trim() === '[DONE]'
    const type = dataObj.type || frame.event || dataEvent || (rawDone ? 'done' : 'event')
    const eventName = frame.event || dataEvent || type

    if (dataObj.type === 'done' || eventName === 'done' || rawDone) {
      finish(dataObj.state ?? null)
      return
    }

    const frameIdNum = toNumeric(frame.id)
    const dataSeq = toNumeric(dataObj.seq)
    const dataIdNum = frame.id ? null : toNumeric(dataObj.id)
    const seqCandidate = dataSeq ?? frameIdNum ?? dataIdNum

    if (seqCandidate !== null && seqCandidate < cursor) {
      // 已在初始 since 之前或已经展示过：不重复 onEvent，只允许更大的 id 推进 cursor。
      if (frameIdNum !== null && frameIdNum + 1 > cursor) {
        cursor = frameIdNum + 1
        hasLastSeen = true
      }
      return
    }

    const seq = seqCandidate !== null ? seqCandidate : cursor
    const eventId = frame.id !== '' ? frame.id : (dataObj.id ?? String(seq))

    let payload
    if (isObjectEnvelope) {
      payload = hasOwn(dataObj, 'payload') ? dataObj.payload : undefined
    } else if (parsedOk) {
      payload = parsed
    } else {
      // 非 JSON 的纯文本 data 也保留完整原文，不再丢成 undefined。
      payload = rawData
    }

    const createdAt = hasOwn(dataObj, 'createdAt')
      ? dataObj.createdAt
      : (hasOwn(dataObj, 'created_at') ? dataObj.created_at : null)

    const nextCursor = Math.max(
      cursor,
      seq + 1,
      frameIdNum !== null ? frameIdNum + 1 : 0
    )
    cursor = nextCursor
    hasLastSeen = true

    const outgoing = {
      ...dataObj,
      id: eventId,
      seq,
      type,
      event: eventName,
      payload,
      createdAt
    }
    if (dataObj.id !== undefined && frame.id !== '' && String(dataObj.id) !== String(frame.id)) {
      outgoing.dataId = dataObj.id
    }
    onEvent(outgoing)
  }

  function feedFrames(frames) {
    for (const frame of frames) {
      if (finished || stopped) return
      handleFrame(frame)
    }
  }

  function feedBuffer(buffer, flush = false) {
    const parsed = parseSseFrames(buffer, { flush })
    feedFrames(parsed.frames)
    return parsed.rest
  }

  async function consume(response) {
    const body = response?.body
    if (!body || typeof body.getReader !== 'function') {
      const text = typeof response?.text === 'function' ? await response.text() : ''
      const parsed = parseSseFrames(text, { flush: true })
      feedFrames(parsed.frames)
      return
    }

    const reader = body.getReader()
    const decoder = typeof TextDecoder !== 'undefined' ? new TextDecoder('utf-8') : null
    let buffer = ''
    try {
      while (!stopped && !finished) {
        const { value, done } = await reader.read()
        if (done) break
        const chunk = decoder ? decoder.decode(value, { stream: true }) : String(value)
        buffer += chunk
        buffer = feedBuffer(buffer, false)
      }

      if (!stopped && !finished) {
        // 多字节 UTF-8 被切在最后一个 chunk 的尾部时，decoder 还留着半个字符；
        // 必须 decode() flush 后再解析，否则中文/emoji 会乱码或丢帧。
        const tail = decoder ? decoder.decode() : ''
        buffer += tail
        feedBuffer(buffer, true)
        buffer = ''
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
    if ((hasLastSeen || cursor > initialCursor) && cursor > 0) {
      headers['Last-Event-ID'] = String(cursor - 1)
    }
    let token = ''
    try {
      token = typeof getToken === 'function' ? getToken() || '' : ''
    } catch {
      token = ''
    }
    if (token) headers.Authorization = `Bearer ${token}`
    const url = `${apiBase}/v1/tasks/${encodeURIComponent(taskId)}/events/stream?since=${encodeURIComponent(String(cursor))}`

    try {
      const response = await fetchImpl(url, {
        method: 'GET',
        headers,
        signal: controller.signal,
        cache: 'no-store',
        credentials: 'same-origin'
      })
      if (stopped || finished) return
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
    /** 页面通过轮询先读到了更新的 seq 时，把流客户端的续传位置同步到该下一条期望 seq。 */
    advanceTo(nextCursor) {
      const numeric = toNumeric(nextCursor)
      if (numeric === null) return
      const normalized = Math.max(0, numeric)
      if (normalized > cursor) {
        cursor = normalized
        hasLastSeen = true
      }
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
