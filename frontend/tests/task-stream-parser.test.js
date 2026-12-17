import { describe, expect, it, vi } from 'vitest'
import { createTaskEventStream, parseSseFrames } from '@/utils/taskStream'

const encoder = new TextEncoder()

function wait(ms = 0) {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

async function flushMicrotasks(rounds = 8) {
  for (let i = 0; i < rounds; i += 1) await Promise.resolve()
}

function byteResponse(chunks) {
  return {
    ok: true,
    status: 200,
    body: new ReadableStream({
      start(controller) {
        for (const chunk of chunks) {
          controller.enqueue(chunk instanceof Uint8Array ? chunk : encoder.encode(chunk))
        }
        controller.close()
      }
    })
  }
}

function sseData(seq, type, payload, createdAt = '2026-12-15T10:00:00', extra = '') {
  const json = JSON.stringify({ seq, type, payload, createdAt })
  return `id: ${seq}\nevent: ${type}\ndata: ${json}${extra}\n\n`
}

/** 旧实现逐字复刻：只认 \n\n，不 flush，不保留额外字段。用于负向对照，不进入生产链路。 */
function legacyParseSseFrames(buffer) {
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

describe('parseSseFrames 协议解析', () => {
  it('parses LF, CRLF and CR separators into the same id/event/data frame', () => {
    const lf = parseSseFrames('id: 1\nevent: thinking\ndata: {"seq":1}\n\n')
    const crlf = parseSseFrames('id: 1\r\nevent: thinking\r\ndata: {"seq":1}\r\n\r\n')
    const cr = parseSseFrames('id: 1\revent: thinking\rdata: {"seq":1}\r\r')
    const mixed = parseSseFrames('id: 1\r\nevent: thinking\ndata: {"seq":1}\r\n\n')
    const expected = [{ frames: [{ id: '1', event: 'thinking', data: '{"seq":1}' }], rest: '' }]
    expect(lf).toEqual(expected[0])
    expect(crlf).toEqual(expected[0])
    expect(cr).toEqual(expected[0])
    expect(mixed).toEqual(expected[0])
  })

  it('joins multi-line data, ignores heartbeat comments and parses fields without colon', () => {
    const raw = [
      ': keep-alive',
      '',
      'id: 7',
      'event: observation',
      'data: 第一行中文',
      'data: 第二行 🚀 emoji',
      ': comment inside a frame',
      'data:third line',
      '',
      ''
    ].join('\r\n')
    const { frames, rest } = parseSseFrames(raw)
    expect(rest).toBe('')
    expect(frames).toEqual([
      {
        id: '7',
        event: 'observation',
        data: '第一行中文\n第二行 🚀 emoji\nthird line'
      }
    ])
  })

  it('keeps a half frame in rest and delivers it after multiple chunks, including split CRLF', () => {
    const chunk1 = 'id: 3\r\nevent: action\r\ndata: {"seq":3,"payload":"跨块'
    const first = parseSseFrames(chunk1)
    expect(first.frames).toEqual([])
    expect(first.rest).toBe(chunk1)

    const chunk2 = '中文"}\r'
    const second = parseSseFrames(first.rest + chunk2)
    // 最后的 \r 可能是被切开的 CRLF 前半截，不能提前吞掉/提前成帧。
    expect(second.frames).toEqual([])
    expect(second.rest).toBe(chunk1 + chunk2)

    const third = parseSseFrames(second.rest + '\n\r\n')
    expect(third.rest).toBe('')
    expect(third.frames).toEqual([
      { id: '3', event: 'action', data: '{"seq":3,"payload":"跨块中文"}' }
    ])
  })

  it('splits multiple frames glued in one chunk and preserves a trailing half frame', () => {
    const raw = 'data: a\n\ndata: b\r\n\r\ndata: c\r\rdata: tail'
    const parsed = parseSseFrames(raw)
    expect(parsed.frames.map((frame) => frame.data)).toEqual(['a', 'b', 'c'])
    expect(parsed.rest).toBe('data: tail')
  })

  it('flushes the final frame without a trailing blank line when flush:true', () => {
    const raw = 'id: 9\r\nevent: final_text\r\ndata: 末尾真实回复 🚀'
    const pending = parseSseFrames(raw)
    expect(pending.frames).toEqual([])
    expect(pending.rest).toBe(raw)

    const flushed = parseSseFrames(pending.rest, { flush: true })
    expect(flushed.rest).toBe('')
    expect(flushed.frames).toEqual([
      { id: '9', event: 'final_text', data: '末尾真实回复 🚀' }
    ])
  })
})

describe('negative control：旧解析器/旧占位行为', () => {
  it('old CRLF parser yields no frames and old fallbacks produce dashes; new parser yields real content', () => {
    const crlfFixture =
      'id: 1\r\nevent: thinking\r\ndata: {"seq":1,"type":"thinking","payload":"先检查 /admin 与中文推理","createdAt":"2026-12-15T10:00:00"}\r\n\r\n' +
      'id: 2\r\nevent: tool_call\r\ndata: {"seq":2,"type":"tool_call","payload":{"tool_name":"http_request","tool_call_id":"call-1"}}\r\n\r\n'

    const legacy = legacyParseSseFrames(crlfFixture)
    // 旧实现找不到 \n\n：CRLF 流整段被当残帧丢掉，完全不出帧（前端于是只剩空流/占位）。
    expect(legacy.frames).toEqual([])
    expect(legacy.rest).toBe(crlfFixture)

    // 旧渲染兜底：缺时间显示横线；带 to/from 的事件缺 from 也用横线伪装。
    const legacyFormatTime = (value) => (!value ? '—' : String(value))
    const legacySummary = (payload) => {
      if (payload?.to) return `${payload.from || '—'} → ${payload.to}`
      return payload?.message || payload?.text || JSON.stringify(payload).slice(0, 140)
    }
    expect(legacyFormatTime(null)).toBe('—')
    expect(legacySummary({ to: 'done' })).toBe('— → done')

    const fixed = parseSseFrames(crlfFixture)
    expect(fixed.frames).toHaveLength(2)
    expect(JSON.parse(fixed.frames[0].data).payload).toContain('中文推理')
    expect(JSON.parse(fixed.frames[1].data).payload.tool_call_id).toBe('call-1')
  })
})

describe('createTaskEventStream 真实流消费', () => {
  it('flushes split UTF-8 multi-byte Chinese/emoji at stream end without a trailing blank line', async () => {
    const fixture =
      'id: 1\nevent: thinking\ndata: {"seq":1,"type":"thinking","payload":"尾部中文与 emoji 🚀🔍","createdAt":"2026-12-15T10:00:00"}'
    const bytes = encoder.encode(fixture)
    const chunks = []
    // 逐字节入流：每个中文/emoji 的多字节边界都会被 chunk 切开。
    for (let i = 0; i < bytes.length; i += 1) chunks.push(bytes.slice(i, i + 1))

    const events = []
    const errors = []
    const stream = createTaskEventStream({
      taskId: 't-utf8',
      fetchImpl: vi.fn().mockResolvedValue(byteResponse(chunks)),
      retryLimit: 0,
      onEvent: (event) => events.push(event),
      onError: (error) => errors.push(error)
    })
    stream.start()
    await wait(30)

    expect(errors).toEqual([])
    expect(events).toHaveLength(1)
    expect(events[0].seq).toBe(1)
    expect(events[0].payload).toBe('尾部中文与 emoji 🚀🔍')
    expect(events[0].payload).not.toContain('\uFFFD')
    stream.stop()
  })

  it('preserves object/string payload, createdAt, id/seq/type/event and extra fields; dedupes seq; done stops', async () => {
    const payloadObject = {
      tool_name: 'http_request',
      tool_call_id: 'call-1',
      arguments: {
        url: 'https://target.test/中文?q=🚀',
        body: '这是一段很长的真实参数，不应被截断。'.repeat(8)
      }
    }
    const payloadString = JSON.stringify({
      result: '原始 JSON 字符串里也有中文结论与 emoji ✅',
      count: 42,
      nested: { keep: true }
    })
    const chunks = [
      `id: 5\r\nevent: tool_call\r\ndata: ${JSON.stringify({
        seq: 5,
        type: 'tool_call',
        payload: payloadObject,
        createdAt: '2026-12-15T10:00:00',
        extra: { trace: 'trace-5' },
        messageId: 'evt-5'
      })}\r\n\r\n`,
      // 同 seq 重复帧（同一连接内）不能再触发 onEvent
      `id: 5\n event: ignored\n\n`,
      sseData(6, 'observation', payloadString, '2026-12-15T10:00:01'),
      sseData(6, 'observation', { duplicate: true }, '2026-12-15T10:00:02'),
      sseData(7, 'state_changed', { from: 'running', to: 'done', reason: '证据充分' }, '2026-12-15T10:00:03'),
      'data: {"type":"done","state":"done"}\r\n\r\n'
    ]
    const events = []
    const done = vi.fn()
    const close = vi.fn()
    const fetchImpl = vi.fn().mockResolvedValue(byteResponse(chunks))

    const stream = createTaskEventStream({
      taskId: 't1',
      fetchImpl,
      onEvent: (event) => events.push(event),
      onDone: done,
      onClose: close
    })
    stream.start()
    await wait(30)
    stream.stop()

    expect(fetchImpl).toHaveBeenCalledTimes(1)
    expect(events.map((event) => event.seq)).toEqual([5, 6, 7])
    expect(events[0]).toMatchObject({
      id: '5',
      seq: 5,
      type: 'tool_call',
      event: 'tool_call',
      createdAt: '2026-12-15T10:00:00',
      extra: { trace: 'trace-5' },
      messageId: 'evt-5'
    })
    expect(events[0].payload).toEqual(payloadObject)
    expect(events[0].payload.arguments.body).toBe('这是一段很长的真实参数，不应被截断。'.repeat(8))
    expect(events[1]).toMatchObject({
      id: '6',
      seq: 6,
      type: 'observation',
      event: 'observation',
      createdAt: '2026-12-15T10:00:01',
      payload: payloadString
    })
    expect(events[1].payload).toBe(payloadString)
    expect(events[2].payload).toEqual({ from: 'running', to: 'done', reason: '证据充分' })
    expect(done).toHaveBeenCalledTimes(1)
    expect(done).toHaveBeenCalledWith('done')
    expect(close).toHaveBeenCalledWith({ reason: 'done' })
    expect(stream.finished).toBe(true)
    expect(stream.cursor).toBe(8)
  })

  it('uses cursor as next expected seq, sends since/Last-Event-ID and only delivers unseen seq after reconnect', async () => {
    const first = byteResponse([
      sseData(5, 'action', { text: '第一条' }, '2026-12-15T10:00:00'),
      sseData(6, 'thinking', { text: '第六条' }, '2026-12-15T10:00:01'),
      // 同连接重复 seq 不得重复回调
      sseData(5, 'action', { text: '重复的第五条' }, '2026-12-15T10:00:00')
    ])
    const second = byteResponse([
      // 重连后服务端多回了已经见过的 seq=5/6，只允许新 seq=7 进入 onEvent
      sseData(5, 'action', { text: '重发第五条' }, '2026-12-15T10:00:00'),
      sseData(6, 'thinking', { text: '重发第六条' }, '2026-12-15T10:00:01'),
      sseData(7, 'final_text', '真正的新结论 🚀', '2026-12-15T10:00:02'),
      'data: {"type":"done","state":"done"}\n\n'
    ])
    const fetchImpl = vi.fn().mockResolvedValueOnce(first).mockResolvedValueOnce(second)
    const events = []
    const done = vi.fn()

    const stream = createTaskEventStream({
      taskId: 'task / 1',
      fetchImpl,
      onEvent: (event) => events.push(event),
      onDone: done,
      setTimeoutImpl: (fn) => {
        fn()
        return 1
      },
      clearTimeoutImpl: () => {}
    })
    stream.start()
    await wait(30)

    expect(events.map((event) => event.seq)).toEqual([5, 6, 7])
    expect(events[0].payload).toEqual({ text: '第一条' })
    expect(events[1].payload).toEqual({ text: '第六条' })
    expect(events[2].payload).toBe('真正的新结论 🚀')
    expect(fetchImpl).toHaveBeenCalledTimes(2)
    expect(fetchImpl.mock.calls[0][0]).toBe('/api/v1/tasks/task%20%2F%201/events/stream?since=0')
    expect(fetchImpl.mock.calls[0][1].headers['Last-Event-ID']).toBeUndefined()
    expect(fetchImpl.mock.calls[1][0]).toBe('/api/v1/tasks/task%20%2F%201/events/stream?since=7')
    expect(fetchImpl.mock.calls[1][1].headers['Last-Event-ID']).toBe('6')
    expect(done).toHaveBeenCalledWith('done')
    expect(stream.finished).toBe(true)
    expect(stream.cursor).toBe(8)
  })

  it('advances cursor from SSE id even when data omits seq, then reconnects with since/Last-Event-ID', async () => {
    const first = byteResponse([
      'id: 10\nevent: thinking\ndata: {"type":"thinking","payload":"id 也能推进游标","createdAt":null}\n\n'
    ])
    const second = byteResponse(['data: {"type":"done","state":"done"}\n\n'])
    const fetchImpl = vi.fn().mockResolvedValueOnce(first).mockResolvedValueOnce(second)
    const events = []
    const stream = createTaskEventStream({
      taskId: 't-id',
      since: 3,
      fetchImpl,
      onEvent: (event) => events.push(event),
      setTimeoutImpl: (fn) => {
        fn()
        return 1
      },
      clearTimeoutImpl: () => {}
    })
    stream.start()
    await wait(30)

    expect(events).toHaveLength(1)
    expect(events[0]).toMatchObject({
      id: '10',
      seq: 10,
      type: 'thinking',
      event: 'thinking',
      payload: 'id 也能推进游标',
      createdAt: null
    })
    expect(stream.cursor).toBe(11)
    expect(fetchImpl.mock.calls[0][0]).toContain('?since=3')
    expect(fetchImpl.mock.calls[0][1].headers['Last-Event-ID']).toBeUndefined()
    expect(fetchImpl.mock.calls[1][0]).toContain('?since=11')
    expect(fetchImpl.mock.calls[1][0]).not.toContain('since=10')
    expect(fetchImpl.mock.calls[1][1].headers['Last-Event-ID']).toBe('10')
  })

  it('reports onError and backs off exponentially until retryLimit, then closes with retry-limit', async () => {
    const scheduled = []
    let timerId = 0
    const fetchImpl = vi.fn().mockRejectedValue(new Error('network down'))
    const onError = vi.fn()
    const onClose = vi.fn()

    const stream = createTaskEventStream({
      taskId: 't-retry',
      fetchImpl,
      retryLimit: 2,
      reconnectBaseDelay: 100,
      maxReconnectDelay: 1000,
      onError,
      onClose,
      setTimeoutImpl: (fn, ms) => {
        scheduled.push({ fn, ms, id: (timerId += 1) })
        return timerId
      },
      clearTimeoutImpl: () => {}
    })

    stream.start()
    await flushMicrotasks()
    expect(fetchImpl).toHaveBeenCalledTimes(1)
    expect(onError).toHaveBeenCalledTimes(1)
    expect(scheduled.map((item) => item.ms)).toEqual([100])

    scheduled[0].fn()
    await flushMicrotasks()
    expect(fetchImpl).toHaveBeenCalledTimes(2)
    expect(onError).toHaveBeenCalledTimes(2)
    expect(scheduled.map((item) => item.ms)).toEqual([100, 200])

    scheduled[1].fn()
    await flushMicrotasks()
    expect(fetchImpl).toHaveBeenCalledTimes(3)
    expect(onError).toHaveBeenCalledTimes(3)
    expect(scheduled).toHaveLength(2)
    expect(onClose).toHaveBeenCalledTimes(1)
    expect(onClose).toHaveBeenCalledWith({ reason: 'retry-limit' })
    expect(stream.finished).toBe(false)
  })

  it('never reconnects after terminal done frame', async () => {
    const setTimeoutImpl = vi.fn((fn, ms) => setTimeout(fn, ms))
    const fetchImpl = vi.fn().mockResolvedValue(
      byteResponse(['id: 1\nevent: final_text\ndata: {"seq":1,"type":"final_text","payload":"完成"}\n\ndata: {"type":"done","state":"done"}\n\n'])
    )
    const onDone = vi.fn()
    const onClose = vi.fn()
    const stream = createTaskEventStream({
      taskId: 't-done',
      fetchImpl,
      onDone,
      onClose,
      setTimeoutImpl
    })
    stream.start()
    await wait(30)

    expect(onDone).toHaveBeenCalledWith('done')
    expect(onClose).toHaveBeenCalledWith({ reason: 'done' })
    expect(setTimeoutImpl).not.toHaveBeenCalled()
    expect(fetchImpl).toHaveBeenCalledTimes(1)
    expect(stream.finished).toBe(true)
  })
})
