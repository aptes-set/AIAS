import { mount, flushPromises } from '@vue/test-utils'
import { defineComponent, onBeforeUnmount, onMounted, ref } from 'vue'
import { describe, expect, it, vi } from 'vitest'
import ElementPlus from 'element-plus'
import TaskEventStream from '@/components/TaskEventStream.vue'
import { createTaskEventStream } from '@/utils/taskStream'
import { formatTime } from '@/utils/taskState'

const encoder = new TextEncoder()

function wait(ms = 0) {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

function frame(seq, type, payload, createdAt = '2026-12-15T10:01:00', lineEnding = '\n') {
  const json = JSON.stringify({ seq, type, payload, createdAt })
  return ['id: ' + seq, 'event: ' + type, 'data: ' + json, '', ''].join(lineEnding)
}

function byteChunks(text, size = 7) {
  const bytes = encoder.encode(text)
  const chunks = []
  for (let i = 0; i < bytes.length; i += size) chunks.push(bytes.slice(i, i + size))
  return chunks
}

function streamResponse(chunks) {
  return {
    ok: true,
    status: 200,
    body: new ReadableStream({
      start(controller) {
        for (const chunk of chunks) controller.enqueue(chunk)
        controller.close()
      }
    })
  }
}

async function nextPaint() {
  await flushPromises()
  await wait(0)
  await flushPromises()
}

describe('真实 createTaskEventStream → 真实 TaskEventStream 渲染', () => {
  it('consumes CRLF/LF split UTF-8 fixture and renders real Chinese/emoji/reasoning/tool/evidence/state/message text without dash placeholders', async () => {
    const longArgsText = '中文参数与长文本必须完整保留：' + '核验订单归属与响应正文。'.repeat(12)
    const thinkingPayload = JSON.stringify({
      text: '先核对 /admin 与订单接口的越权证据 🧠',
      confidence: 0.86
    })
    const toolCallPayload = {
      tool_name: 'http_request',
      tool_call_id: 'call-9027',
      arguments: {
        method: 'GET',
        url: 'https://target.test/api/orders/42',
        headers: { 'X-Note': longArgsText }
      },
      status: 'started'
    }
    const observationPayload = JSON.stringify({
      result: '观察结果：返回 200 且包含他人订单数据 🚀',
      tool_call_id: 'call-9027',
      status: 'ok'
    })
    const evidencePayload = {
      evidence_id: 'ev-order-42',
      evidence_ids: ['ev-order-42', 'ev-http-200'],
      status: 'confirmed',
      summary: '越权证据链路完整 ✅'
    }
    const statePayload = {
      from: 'running',
      to: 'waiting_user',
      actor: 'ai',
      reason: '等待用户确认是否扩大验证范围'
    }
    const toolResultPayload = {
      tool_name: 'http_request',
      tool_call_id: 'call-9027',
      result: { status: 200, body: '👥 用户订单列表\n包含订单 #42' }
    }
    const messagePayload = {
      id: 101,
      taskId: 't-e2e',
      sender: 'assistant',
      content: '我已经找到越权证据，请确认是否继续扩大范围？',
      kind: 'message',
      toolName: null,
      toolCallId: null,
      payload: { question: '继续扩大范围吗？', evidenceId: 'ev-order-42' },
      createdAt: '2026-12-15T10:01:07'
    }

    const wire = [
      frame(1, 'thinking', thinkingPayload, '2026-12-15T10:01:00', '\r\n'),
      frame(2, 'thinking_delta', { delta: '继续检查订单接口的归属校验 🔎' }, '2026-12-15T10:01:01', '\r\n'),
      frame(3, 'action', { action: 'http_request', method: 'GET', url: 'https://target.test/api/orders/42', note: '验证越权读取' }, '2026-12-15T10:01:02', '\n'),
      frame(4, 'tool_call', toolCallPayload, '2026-12-15T10:01:03', '\r\n'),
      frame(5, 'tool_result', toolResultPayload, '2026-12-15T10:01:04', '\n'),
      frame(6, 'observation', observationPayload, '2026-12-15T10:01:05', '\r\n'),
      frame(7, 'evidence', evidencePayload, '2026-12-15T10:01:06', '\n'),
      frame(8, 'state_changed', statePayload, '2026-12-15T10:01:06', '\r\n'),
      frame(9, 'message', messagePayload, '2026-12-15T10:01:07', '\n'),
      frame(10, 'text_delta', { delta: '结论：接口 /api/orders/42 存在越权读取。' }, '2026-12-15T10:01:08', '\r\n'),
      frame(11, 'final_text', { text: '最终回复：证据 ev-order-42 已确认 ✅' }, '2026-12-15T10:01:09', '\n'),
      // 真实缺字段负向事件：payload 为空对象、createdAt 缺失
      frame(12, 'missing_fields', {}, null, '\r\n'),
      'data: {"type":"done","state":"done"}\r\n\r\n'
    ].join('')

    const emitted = []
    const errors = []
    const done = vi.fn()
    const fetchImpl = vi.fn().mockResolvedValue(streamResponse(byteChunks(wire, 7)))

    const Harness = defineComponent({
      components: { TaskEventStream },
      setup() {
        const events = ref([])
        let stream = null
        onMounted(() => {
          stream = createTaskEventStream({
            taskId: 't-e2e',
            fetchImpl,
            onEvent: (event) => {
              emitted.push(event)
              events.value.push(event)
            },
            onDone: done,
            onError: (error) => errors.push(error)
          })
          stream.start()
        })
        onBeforeUnmount(() => stream?.stop())
        return { events }
      },
      template: '<TaskEventStream :events="events" state="open" />'
    })

    const wrapper = mount(Harness, { global: { plugins: [ElementPlus] } })
    await nextPaint()
    await wait(30)
    await nextPaint()

    expect(errors).toEqual([])
    expect(fetchImpl).toHaveBeenCalledTimes(1)
    expect(done).toHaveBeenCalledWith('done')
    expect(emitted.map((event) => event.seq)).toEqual([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12])
    // 原始 payload 未被重序列化/截断：string 仍是完整 string，object 仍是完整 object，额外字段保留。
    expect(emitted[0].payload).toBe(thinkingPayload)
    expect(emitted[3].payload).toEqual(toolCallPayload)
    expect(emitted[3].id).toBe('4')
    expect(emitted[3].event).toBe('tool_call')
    expect(emitted[3].createdAt).toBe('2026-12-15T10:01:03')
    expect(emitted[5].payload).toBe(observationPayload)
    expect(emitted[11].payload).toEqual({})
    expect(emitted[11].createdAt).toBeNull()

    const cards = wrapper.findAll('[data-test="event-card"]')
    expect(cards).toHaveLength(12)
    const fullText = wrapper.text()
    expect(fullText).not.toContain('—')
    expect(fullText).toContain('推理')
    expect(fullText).toContain('推理增量')
    expect(fullText).toContain('工具调用')
    expect(fullText).toContain('工具结果')
    expect(fullText).toContain('任务消息')
    expect(fullText).toContain('最终回复')
    expect(fullText).toContain('先核对 /admin 与订单接口的越权证据 🧠')
    expect(fullText).toContain('继续检查订单接口的归属校验 🔎')
    expect(fullText).toContain('http_request')
    expect(fullText).toContain('tool_call_id: call-9027')
    expect(fullText).toContain('evidence_id: ev-order-42')
    expect(fullText).toContain('ev-http-200')
    expect(fullText).toContain('等待用户确认是否扩大验证范围')
    expect(fullText).toContain('观察结果：返回 200 且包含他人订单数据 🚀')
    expect(fullText).toContain('我已经找到越权证据，请确认是否继续扩大范围？')
    expect(fullText).toContain('结论：接口 /api/orders/42 存在越权读取。')
    expect(fullText).toContain('最终回复：证据 ev-order-42 已确认 ✅')
    expect(fullText).toContain(formatTime('2026-12-15T10:01:00'))
    expect(fullText).toContain('waiting_user')

    // 原始 payload 展开区保留完整中文长文本与 emoji，不截断。
    const rawPayloads = wrapper.findAll('[data-test="event-payload"]').map((node) => node.text()).join('\n')
    expect(rawPayloads).toContain(longArgsText)
    expect(rawPayloads).toContain('"tool_call_id": "call-9027"')
    expect(rawPayloads).toContain('👥 用户订单列表')
    expect(rawPayloads).toContain('"question": "继续扩大范围吗？"')

    // 缺字段事件必须明确写“暂无内容/字段缺失”和“时间缺失”，而不是横线或空白。
    const missingCard = cards[11]
    expect(missingCard.find('[data-test="event-summary"]').text()).toBe('暂无内容（字段缺失）')
    expect(missingCard.find('[data-test="event-time"]').text()).toBe('时间缺失')
    expect(missingCard.find('[data-test="event-type"]').text()).toBe('missing_fields')

    wrapper.unmount()
  })
})
