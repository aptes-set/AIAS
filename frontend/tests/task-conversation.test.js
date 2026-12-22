import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ElementPlus from 'element-plus'
import TaskConversation from '@/components/TaskConversation.vue'
import { formatTime } from '@/utils/taskState'

const { getTaskMessages, sendTaskMessage } = vi.hoisted(() => ({
  getTaskMessages: vi.fn(),
  sendTaskMessage: vi.fn()
}))

vi.mock('@/api/tasks', () => ({
  getTaskMessages: (...args) => getTaskMessages(...args),
  sendTaskMessage: (...args) => sendTaskMessage(...args)
}))

function message(id, sender, content, kind = 'message', extra = {}) {
  return {
    id,
    taskId: 't1',
    sender,
    content,
    kind,
    toolName: null,
    toolCallId: null,
    payload: null,
    createdAt: `2026-12-15T10:00:0${Math.min(Number(id) || 0, 9)}`,
    ...extra
  }
}

function page(items, nextSince, total = items.length) {
  return { code: 200, data: { items, nextSince, total } }
}

async function settle() {
  await flushPromises()
  await nextTick()
  await flushPromises()
}

function mountConversation(props = {}) {
  return mount(TaskConversation, {
    props: { taskId: 't1', liveEvents: [], ...props },
    global: { plugins: [ElementPlus] },
    attachTo: document.body
  })
}

beforeEach(() => {
  getTaskMessages.mockReset()
  sendTaskMessage.mockReset()
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
  document.body.innerHTML = ''
})

afterEach(() => {
  vi.useRealTimers()
  document.body.innerHTML = ''
})

describe('TaskConversation 任务对话', () => {
  it('renders only direct user/AI dialogue and keeps tool traces, narration and payloads out of the chat window', async () => {
    const longPayload = {
      arguments: {
        url: 'https://target.test/api/orders/42',
        note: '工具参数完整保留：中文与 emoji 🚀'
      },
      response: { status: 200, body: '敏感订单正文'.repeat(20) }
    }
    getTaskMessages.mockResolvedValue(
      page(
        [
          message(1, 'user', '现在证据是什么？'),
          message(2, 'assistant', '当前已确认越权读取证据。\n中文回复 🚀', 'message'),
          message(3, 'assistant', '我准备调用 http_request（执行旁白，应留在事件流）', 'assistant_text', {
            toolName: 'http_request',
            toolCallId: 'call-1',
            payload: longPayload
          }),
          message(4, 'tool', '工具结果已返回', 'tool_result', {
            toolName: 'http_request',
            toolCallId: 'call-1',
            payload: '{"result":"200 OK ✅","tool_call_id":"call-1"}'
          }),
          message(5, 'system', '系统提示：当前任务会话已连接', 'system')
        ],
        5,
        5
      )
    )

    const wrapper = mountConversation()
    await settle()

    expect(getTaskMessages).toHaveBeenCalledWith('t1', 0, 100)
    const cards = wrapper.findAll('[data-test="message-card"]')
    expect(cards).toHaveLength(3)

    const text = wrapper.text()
    expect(text).not.toContain('—')
    expect(text).toContain('用户')
    expect(text).toContain('AI 助手')
    expect(text).toContain('系统')
    expect(text).toContain('现在证据是什么？')
    expect(text).toContain('当前已确认越权读取证据。\n中文回复 🚀')
    // Tool calls/results, execution narration and raw payloads stay in task events,
    // never mixed into the separate human<->AI chat window.
    expect(text).not.toContain('我准备调用 http_request')
    expect(text).not.toContain('正在调用 http_request 获取订单详情')
    expect(text).not.toContain('工具结果已返回')
    expect(text).not.toContain('tool_call')
    expect(text).not.toContain('tool_result')
    expect(text).not.toContain('http_request')
    expect(text).not.toContain('call-1')
    expect(text).not.toContain('https://target.test/api/orders/42')
    expect(text).not.toContain('敏感订单正文')
    expect(text).not.toContain('200 OK ✅')
    expect(text).toContain('系统提示：当前任务会话已连接')
    expect(text).toContain(formatTime('2026-12-15T10:00:01'))
    expect(text).toContain('3 条对话')
    expect(wrapper.find('[data-test="conversation-empty"]').exists()).toBe(false)
    await wrapper.find('[data-test="conversation-close"]').trigger('click')
    expect(wrapper.emitted('close')).toHaveLength(1)

    wrapper.unmount()
  })

  it('sends content without stopping the task, shows sending state, merges response and picks up new assistant reply on polling without duplicates', async () => {
    const first = message(1, 'assistant', '你好，我已经开始执行。', 'message')
    const sent = message(2, 'user', '现在证据是什么？')
    const answer = message(3, 'assistant', '轮询收到的新回答：证据 ev-order-42 已确认 ✅', 'message')

    getTaskMessages.mockImplementation(async (_taskId, since) => {
      if (Number(since) === 0) return page([first], 1, 1)
      if (Number(since) === 2) return page([sent, answer], 3, 3)
      return page([], Number(since), 3)
    })

    let resolveSend
    sendTaskMessage.mockReturnValue(
      new Promise((resolve) => {
        resolveSend = resolve
      })
    )

    const wrapper = mountConversation()
    await settle()
    expect(wrapper.findAll('[data-test="message-card"]')).toHaveLength(1)

    const textarea = wrapper.find('textarea')
    await textarea.setValue('现在证据是什么？')
    await nextTick()
    await wrapper.find('[data-test="conversation-send"]').trigger('click')
    await nextTick()

    expect(sendTaskMessage).toHaveBeenCalledTimes(1)
    expect(sendTaskMessage).toHaveBeenCalledWith('t1', '现在证据是什么？')
    expect(wrapper.find('[data-test="conversation-sending"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="conversation-send"]').text()).toContain('发送中')

    resolveSend({ code: 200, data: sent })
    await settle()
    expect(wrapper.find('[data-test="conversation-sending"]').exists()).toBe(false)
    expect(textarea.element.value).toBe('')
    expect(wrapper.findAll('[data-test="message-card"]')).toHaveLength(2)
    expect(wrapper.text()).toContain('现在证据是什么？')

    await vi.advanceTimersByTimeAsync(3000)
    await settle()

    // 发送响应 id=2 是最后已见消息 id：下一次轮询 since=2，不是 3；轮询里重发 id=2 也不重复渲染。
    const pollCall = getTaskMessages.mock.calls[getTaskMessages.mock.calls.length - 1]
    expect(pollCall).toEqual(['t1', 2, 100])
    const cards = wrapper.findAll('[data-test="message-card"]')
    expect(cards).toHaveLength(3)
    expect(cards.filter((card) => card.text().includes('现在证据是什么？'))).toHaveLength(1)
    expect(wrapper.text()).toContain('轮询收到的新回答：证据 ev-order-42 已确认 ✅')

    wrapper.unmount()
  })

  it('merges live SSE message payloads (JSON string/object) with persisted polling messages and dedupes by id', async () => {
    const persisted = message(2, 'assistant', '持久化的第二条 AI 回复', 'message')
    const liveDuplicate = {
      seq: 11,
      type: 'message',
      payload: JSON.stringify(persisted),
      createdAt: '2026-12-15T10:00:02'
    }
    getTaskMessages.mockImplementation(async (_taskId, since) => {
      if (Number(since) === 0) {
        return page([message(1, 'user', '第一条用户消息'), persisted], 2, 2)
      }
      if (Number(since) === 2) {
        return page(
          [
            message(3, 'assistant', 'AI 主动提问：是否继续扩大范围？', 'message'),
            message(4, 'assistant', '持久化补充回答', 'message')
          ],
          4,
          4
        )
      }
      return page([], Number(since), 4)
    })

    const wrapper = mountConversation({ liveEvents: [liveDuplicate] })
    await settle()

    // 初始持久消息与 live SSE 同 id=2 只出现一次。
    expect(getTaskMessages.mock.calls[0]).toEqual(['t1', 0, 100])
    expect(wrapper.findAll('[data-test="message-card"]')).toHaveLength(2)
    expect(wrapper.findAll('[data-test="message-card"]').filter((card) => card.text().includes('持久化的第二条 AI 回复'))).toHaveLength(1)

    // 新的 SSE message 使用对象 payload，立即进入对话，不等待下一轮轮询。
    await wrapper.setProps({
      liveEvents: [
        liveDuplicate,
        {
          seq: 12,
          type: 'message',
          payload: {
            id: 3,
            taskId: 't1',
            sender: 'assistant',
            content: 'AI 主动提问：是否继续扩大范围？',
            kind: 'message',
            payload: { choices: ['继续', '停止'] },
            createdAt: '2026-12-15T10:00:03'
          },
          createdAt: '2026-12-15T10:00:03'
        },
        {
          seq: 13,
          type: 'message',
          payload: {
            id: 99,
            taskId: 't1',
            sender: 'assistant',
            content: '{"url":"https://target.test/private"}',
            kind: 'tool_call',
            toolName: 'http_request',
            toolCallId: 'call-live-1',
            createdAt: '2026-12-15T10:00:04'
          },
          createdAt: '2026-12-15T10:00:04'
        },
        {
          seq: 14,
          type: 'message',
          payload: {
            id: 100,
            taskId: 't1',
            sender: 'tool',
            content: '{"result":"RAW-SECRET"}',
            kind: 'tool_result',
            toolName: 'http_request',
            toolCallId: 'call-live-1',
            createdAt: '2026-12-15T10:00:05'
          },
          createdAt: '2026-12-15T10:00:05'
        }
      ]
    })
    await settle()
    expect(wrapper.findAll('[data-test="message-card"]')).toHaveLength(3)
    expect(wrapper.text()).toContain('AI 主动提问：是否继续扩大范围？')
    // Direct chat remains clean: ask_user payload is not dumped into dialogue;
    // live tool_call/tool_result events stay in the task trace.
    expect(wrapper.text()).not.toContain('"choices"')
    expect(wrapper.text()).not.toContain('http_request')
    expect(wrapper.text()).not.toContain('call-live-1')
    expect(wrapper.text()).not.toContain('RAW-SECRET')

    await vi.advanceTimersByTimeAsync(3000)
    await settle()
    const pollCall = getTaskMessages.mock.calls[getTaskMessages.mock.calls.length - 1]
    expect(pollCall).toEqual(['t1', 2, 100])
    const cards = wrapper.findAll('[data-test="message-card"]')
    expect(cards).toHaveLength(4)
    expect(cards.filter((card) => card.text().includes('AI 主动提问：是否继续扩大范围？'))).toHaveLength(1)
    expect(wrapper.text()).toContain('持久化补充回答')

    wrapper.unmount()
  })

  it('loads all pages on initial sync using nextSince as last seen id', async () => {
    const firstPage = Array.from({ length: 100 }, (_, index) => message(index + 1, 'assistant', `历史消息 ${index + 1}`))
    const lastPage = [message(101, 'assistant', '最后一页消息 101')]
    getTaskMessages.mockImplementation(async (_taskId, since) => {
      if (Number(since) === 0) return page(firstPage, 100, 101)
      if (Number(since) === 100) return page(lastPage, 101, 101)
      return page([], Number(since), 101)
    })

    const wrapper = mountConversation()
    await settle()

    expect(getTaskMessages.mock.calls.map((call) => call[1])).toEqual([0, 100])
    expect(wrapper.findAll('[data-test="message-card"]')).toHaveLength(101)
    expect(wrapper.text()).toContain('最后一页消息 101')

    wrapper.unmount()
  })

  it('shows explicit empty and error states, retries successfully, and shows send errors without clearing the draft', async () => {
    getTaskMessages.mockResolvedValueOnce(page([], 0, 0))
    const wrapper = mountConversation()
    await settle()

    expect(wrapper.find('[data-test="conversation-empty"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="conversation-empty"]').text()).toContain('还没有直接对话')
    expect(wrapper.find('[data-test="conversation-error"]').exists()).toBe(false)
    wrapper.unmount()

    getTaskMessages.mockRejectedValueOnce(new Error('消息服务离线'))
    const errored = mountConversation()
    await settle()
    expect(errored.find('[data-test="conversation-error"]').exists()).toBe(true)
    expect(errored.find('[data-test="conversation-error"]').text()).toContain('消息服务离线')
    expect(errored.find('[data-test="conversation-empty"]').exists()).toBe(false)

    getTaskMessages.mockResolvedValueOnce(page([message(1, 'user', '重试后出现的消息')], 1, 1))
    await errored.find('[data-test="conversation-retry"]').trigger('click')
    await settle()
    expect(errored.find('[data-test="conversation-error"]').exists()).toBe(false)
    expect(errored.text()).toContain('重试后出现的消息')

    sendTaskMessage.mockRejectedValueOnce(new Error('发送失败：无权限'))
    const textarea = errored.find('textarea')
    await textarea.setValue('这条不能丢')
    await nextTick()
    await errored.find('[data-test="conversation-send"]').trigger('click')
    await settle()
    expect(errored.find('[data-test="conversation-send-error"]').exists()).toBe(true)
    expect(errored.find('[data-test="conversation-send-error"]').text()).toContain('发送失败：无权限')
    expect(errored.find('[data-test="conversation-sending"]').exists()).toBe(false)
    expect(textarea.element.value).toBe('这条不能丢')

    errored.unmount()
  })

  it('derives concise real tool progress rows from tool_call/tool_result events without leaking payloads', async () => {
    getTaskMessages.mockResolvedValue(page([], 0, 0))
    const toolCall = {
      seq: 11,
      type: 'tool_call',
      payload: {
        tool_call_id: 'call-1',
        name: 'http_request',
        arguments: { url: 'https://target.test/private', token: 'SECRET-TOKEN' },
        raw_arguments: '{"token":"SECRET-TOKEN"}'
      }
    }
    const wrapper = mountConversation({
      liveEvents: [
        { seq: 10, type: 'thinking', payload: { text: '很长的私有推理内容不应显示' } },
        toolCall
      ]
    })
    await settle()

    const progress = wrapper.find('[data-test="tool-progress"]')
    expect(progress.exists()).toBe(true)
    expect(progress.text()).toContain('http_request')
    expect(progress.text()).toContain('进行中')
    expect(progress.text()).not.toContain('SECRET-TOKEN')
    expect(progress.text()).not.toContain('https://target.test/private')
    expect(wrapper.text()).not.toContain('很长的私有推理内容不应显示')

    const withResult = [
      toolCall,
      {
        seq: 12,
        type: 'tool_result',
        payload: {
          tool_call_id: 'call-1',
          name: 'http_request',
          ok: true,
          result: { status: 200, body: 'RAW-RESPONSE-BODY', evidence_id: 'ev-123' }
        }
      }
    ]
    await wrapper.setProps({ liveEvents: withResult })
    await settle()
    let rows = wrapper.findAll('[data-test="tool-progress-row"]')
    expect(rows).toHaveLength(1)
    expect(rows[0].text()).toContain('返回ok')
    expect(rows[0].text()).toContain('ev-123')
    expect(rows[0].attributes('data-state')).toBe('ok')
    expect(rows[0].attributes('data-evidence-id')).toBe('ev-123')
    expect(wrapper.text()).not.toContain('RAW-RESPONSE-BODY')

    await wrapper.setProps({
      liveEvents: [
        ...withResult,
        { seq: 13, type: 'tool_call', payload: { tool_call_id: 'call-2', name: 'file_download' } },
        {
          seq: 14,
          type: 'tool_result',
          payload: {
            tool_call_id: 'call-2',
            name: 'file_download',
            ok: false,
            result: { error: '目标返回 404', evidence_id: 'ev-err' }
          }
        }
      ]
    })
    await settle()
    rows = wrapper.findAll('[data-test="tool-progress-row"]')
    expect(rows).toHaveLength(2)
    expect(rows[1].text()).toContain('file_download')
    expect(rows[1].text()).toContain('错误')
    expect(rows[1].text()).toContain('目标返回 404')
    expect(rows[1].text()).toContain('ev-err')
    wrapper.unmount()
  })

  it('merges assistant_delta text incrementally and removes the transient stream once the final message is persisted', async () => {
    getTaskMessages.mockResolvedValue(page([], 0, 0))
    const deltas = [
      { seq: 20, type: 'assistant_delta', payload: { turn: 1, model_call: 1, delta: '证据' } },
      { seq: 21, type: 'assistant_delta', payload: JSON.stringify({ turn: 1, model_call: 1, delta: '已返回' }) }
    ]
    const wrapper = mountConversation({ liveEvents: deltas })
    await settle()

    let streaming = wrapper.find('[data-test="streaming-message"]')
    expect(streaming.exists()).toBe(true)
    expect(streaming.text()).toContain('证据已返回')
    expect(wrapper.findAll('[data-test="message-card"]')).toHaveLength(0)

    const finalMessage = message(301, 'assistant', '证据已返回', 'message', { payload: { turn: 1 } })
    getTaskMessages.mockResolvedValue(page([finalMessage], 301, 1))
    await vi.advanceTimersByTimeAsync(3000)
    await settle()

    expect(wrapper.find('[data-test="streaming-message"]').exists()).toBe(false)
    let cards = wrapper.findAll('[data-test="message-card"]')
    expect(cards).toHaveLength(1)
    expect(cards[0].text()).toContain('证据已返回')

    // 最终消息也经 SSE 到达时按 id 去重，不会再次出现第二份文本。
    await wrapper.setProps({
      liveEvents: [
        ...deltas,
        {
          seq: 22,
          type: 'message',
          payload: { ...finalMessage }
        }
      ]
    })
    await settle()
    expect(wrapper.find('[data-test="streaming-message"]').exists()).toBe(false)
    cards = wrapper.findAll('[data-test="message-card"]')
    expect(cards).toHaveLength(1)
    expect(cards.filter((card) => card.text().includes('证据已返回'))).toHaveLength(1)
    wrapper.unmount()
  })

  it('caps the in-chat tool progress strip to the latest four calls so messages remain visible', async () => {
    getTaskMessages.mockResolvedValue(page([], 0, 0))
    const liveEvents = []
    for (let i = 1; i <= 9; i += 1) {
      liveEvents.push(
        { seq: i * 2, type: 'tool_call', payload: { tool_call_id: `c-${i}`, name: `tool_${i}` } },
        {
          seq: i * 2 + 1,
          type: 'tool_result',
          payload: {
            tool_call_id: `c-${i}`,
            name: `tool_${i}`,
            ok: i !== 9,
            result: { evidence_id: `ev-${i}`, error: i === 9 ? '目标不可达' : undefined }
          }
        }
      )
    }
    const wrapper = mountConversation({ liveEvents })
    await settle()

    const rows = wrapper.findAll('[data-test="tool-progress-row"]')
    expect(rows).toHaveLength(4)
    expect(rows.map((row) => row.find('[data-test="tool-progress-name"]').text())).toEqual([
      'tool_6', 'tool_7', 'tool_8', 'tool_9'
    ])
    expect(wrapper.find('[data-test="tool-progress-count"]').text()).toContain('4 / 9')
    expect(rows[3].text()).toContain('目标不可达')
    wrapper.unmount()
  })
})
