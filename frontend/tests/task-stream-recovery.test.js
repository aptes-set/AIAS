import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ElementPlus from 'element-plus'

const { api } = vi.hoisted(() => {
  const fn = () => vi.fn()
  return {
    api: {
      getTask: fn(),
      getTaskEvents: fn(),
      getTaskTimeline: fn(),
      getTaskTree: fn(),
      getTaskFrontier: fn(),
      getTaskAttackChain: fn(),
      getTaskEvidence: fn(),
      getTaskReport: fn(),
      getTaskEvidenceItem: fn(),
      getTaskFindings: fn(),
      getTaskMessages: fn(),
      sendTaskMessage: fn(),
      sendTaskIntervention: fn(),
      stopTask: fn(),
      resumeTask: fn()
    }
  }
})

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { taskId: 't1' }, query: {} }),
  useRouter: () => ({ push: vi.fn() })
}))

vi.mock('@/api/tasks', () => api)

import TaskDetailView from '@/views/TaskDetailView.vue'

const encoder = new TextEncoder()

const TASK = {
  taskId: 't1',
  target: 'https://target.test',
  mode: 'auto',
  state: 'running',
  scope: { allow_hosts: ['target.test'] },
  treeVersion: 3,
  reportId: 'r1',
  reportKind: 'final',
  findingCount: 1,
  createdAt: '2026-12-15T10:00:00',
  updatedAt: '2026-12-15T10:00:00'
}

const POLLED_EVENT = {
  seq: 1,
  type: 'thinking',
  payload: JSON.stringify({ text: '轮询兜底读到的中文事件 📡' }),
  createdAt: '2026-12-15T10:01:00'
}

const SSE_EVENT_2 =
  'id: 2\r\nevent: thinking\r\ndata: ' +
  JSON.stringify({
    seq: 2,
    type: 'thinking',
    payload: JSON.stringify({ text: 'SSE 恢复后的真实中文推理 🚀' }),
    createdAt: '2026-12-15T10:02:00'
  }) +
  '\r\n\r\n'

const SSE_DONE = 'data: {"type":"done","state":"done"}\r\n\r\n'

async function settle() {
  await flushPromises()
  await Promise.resolve()
  await flushPromises()
}

describe('TaskDetailView 真实 SSE：断线 → 轮询兜底 → 恢复流并停止轮询 → done 后不再重连', () => {
  let wrapper = null
  let fetchImpl
  let streamController
  let currentState
  let polled
  let sseFetchCount
  let eventPageCalls
  let eventPageCallsAtRecovery

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
    Object.values(api).forEach((mock) => mock.mockReset())
    currentState = 'running'
    polled = false
    sseFetchCount = 0
    eventPageCalls = []
    eventPageCallsAtRecovery = 0
    streamController = null
    document.body.innerHTML = ''

    api.getTask.mockImplementation(async () => ({ code: 200, data: { ...TASK, state: currentState } }))
    api.getTaskEvents.mockImplementation(async (_taskId, since) => {
      eventPageCalls.push(Number(since))
      if (Number(since) === 0) {
        return { code: 200, data: { events: [], nextSince: 1, total: 0, state: currentState } }
      }
      if (Number(since) === 1 && !polled) {
        polled = true
        return { code: 200, data: { events: [POLLED_EVENT], nextSince: 2, total: 1, state: currentState } }
      }
      return { code: 200, data: { events: [], nextSince: Number(since), total: 0, state: currentState } }
    })
    api.getTaskTimeline.mockResolvedValue({ code: 200, data: [] })
    api.getTaskTree.mockResolvedValue({ code: 200, data: { hypotheses: [], edges: [] } })
    api.getTaskFrontier.mockResolvedValue({ code: 200, data: [] })
    api.getTaskAttackChain.mockResolvedValue({
      code: 200,
      data: { candidate: [], confirmed: [], dead: [], edges: [] }
    })
    api.getTaskEvidence.mockResolvedValue({ code: 200, data: [] })
    api.getTaskReport.mockResolvedValue({ code: 200, data: null })
    api.getTaskFindings.mockResolvedValue({ code: 200, data: [] })
    api.getTaskMessages.mockResolvedValue({ code: 200, data: { items: [], nextSince: 0, total: 0 } })
    api.sendTaskMessage.mockResolvedValue({ code: 200, data: null })
    api.sendTaskIntervention.mockResolvedValue({ code: 200, data: {} })

    fetchImpl = vi.fn((url, init) => {
      sseFetchCount += 1
      if (sseFetchCount <= 2) {
        return Promise.reject(new Error(`network disconnected #${sseFetchCount}`))
      }
      if (sseFetchCount === 3) {
        const responseStream = new ReadableStream({
          start(controller) {
            streamController = controller
            controller.enqueue(encoder.encode(SSE_EVENT_2))
          }
        })
        init?.signal?.addEventListener('abort', () => {
          try {
            streamController?.close()
          } catch {
            /* 已关闭 */
          }
        })
        return Promise.resolve({ ok: true, status: 200, body: responseStream })
      }
      return Promise.reject(new Error('unexpected extra SSE connection'))
    })
    vi.stubGlobal('fetch', fetchImpl)
  })

  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    vi.unstubAllGlobals()
    vi.useRealTimers()
    document.body.innerHTML = ''
  })

  it('polls after two SSE errors, stops polling on recovery, resumes from polled cursor, and never reconnects after done', async () => {
    wrapper = mount(TaskDetailView, {
      global: { plugins: [ElementPlus] },
      attachTo: document.body
    })
    await settle()

    // 初始 REST 拉到 nextSince=1，SSE 首次连接使用 since=1，然后网络失败。
    expect(api.getTaskEvents).toHaveBeenCalledWith('t1', 0)
    expect(sseFetchCount).toBe(1)
    expect(fetchImpl.mock.calls[0][0]).toBe('/api/v1/tasks/t1/events/stream?since=1')
    expect(fetchImpl.mock.calls[0][1].headers['Last-Event-ID']).toBeUndefined()

    // 第一次错误只进入指数退避（1200ms），尚未轮询。
    expect(wrapper.find('[data-test="recent-event"]').exists()).toBe(false)

    await vi.advanceTimersByTimeAsync(1200)
    await settle()

    // 第二次错误→立即轮询兜底，REST 拉到 seq=1 的真实中文事件。
    expect(sseFetchCount).toBe(2)
    expect(eventPageCalls).toEqual([0, 1])
    const recentAfterPoll = wrapper.findAll('[data-test="recent-summary"]').map((node) => node.text()).join('\n')
    expect(recentAfterPoll).toContain('轮询兜底读到的中文事件 📡')
    expect(wrapper.text()).toContain('轮询兜底读到的中文事件 📡')

    // 第二次失败后的退避为 2400ms；恢复连接必须带轮询推进后的 since=2 / Last-Event-ID=1。
    await vi.advanceTimersByTimeAsync(2400)
    await settle()

    expect(sseFetchCount).toBe(3)
    expect(fetchImpl.mock.calls[2][0]).toBe('/api/v1/tasks/t1/events/stream?since=2')
    expect(fetchImpl.mock.calls[2][1].headers['Last-Event-ID']).toBe('1')
    const recentAfterRecovery = wrapper.findAll('[data-test="recent-summary"]').map((node) => node.text()).join('\n')
    expect(recentAfterRecovery).toContain('SSE 恢复后的真实中文推理 🚀')
    expect(recentAfterRecovery).toContain('轮询兜底读到的中文事件 📡')
    expect(wrapper.text()).not.toContain('—')

    // onOpen 已停止轮询：再走多个 3s 周期也不应新增 REST 拉取或 SSE 重连。
    eventPageCallsAtRecovery = eventPageCalls.length
    const sseCountAtRecovery = sseFetchCount
    await vi.advanceTimersByTimeAsync(9000)
    await settle()
    expect(eventPageCalls).toHaveLength(eventPageCallsAtRecovery)
    expect(sseFetchCount).toBe(sseCountAtRecovery)
    expect(wrapper.findAll('[data-test="recent-summary"]').filter((node) => node.text().includes('SSE 恢复后的真实中文推理 🚀'))).toHaveLength(1)

    // 流内 done：立即收尾、拉一次最终状态，不再重连/轮询。
    currentState = 'done'
    streamController.enqueue(encoder.encode(SSE_DONE))
    await settle()
    expect(wrapper.text()).toContain('已完成')

    const pagesAtDone = eventPageCalls.length
    const sseAtDone = sseFetchCount
    await vi.advanceTimersByTimeAsync(9000)
    await settle()
    expect(sseFetchCount).toBe(sseAtDone)
    expect(eventPageCalls).toHaveLength(pagesAtDone)
    expect(wrapper.findAll('[data-test="recent-summary"]').filter((node) => node.text().includes('SSE 恢复后的真实中文推理 🚀'))).toHaveLength(1)
  })
})
