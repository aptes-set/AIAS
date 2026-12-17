import { mount, flushPromises } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ElementPlus from 'element-plus'
import TaskDetailView from '@/views/TaskDetailView.vue'

const { api, streamOptions, streamStart, streamStop } = vi.hoisted(() => {
  const fn = () => vi.fn()
  return {
    api: {
      getTask: fn(),
      getTaskEvents: fn(),
      getTaskMessages: fn(),
      sendTaskMessage: fn(),
      getTaskTimeline: fn(),
      getTaskTree: fn(),
      getTaskFrontier: fn(),
      getTaskAttackChain: fn(),
      getTaskEvidence: fn(),
      getTaskReport: fn(),
      getTaskEvidenceItem: fn(),
      sendTaskIntervention: fn(),
      updateTaskAuthorization: fn(),
      stopTask: fn(),
      resumeTask: fn(),
      getTaskAuthAdapters: fn(),
      createTaskAuthChallenge: fn(),
      refreshTaskAuthCaptcha: fn(),
      sendTaskAuthCode: fn(),
      submitTaskAuth: fn(),
      openTaskBrowser: fn()
    },
    streamOptions: [],
    streamStart: fn(),
    streamStop: fn()
  }
})

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { taskId: 't1' }, query: {} }),
  useRouter: () => ({ push: vi.fn() })
}))

vi.mock('@/api/tasks', () => ({
  getTask: (...args) => api.getTask(...args),
  getTaskEvents: (...args) => api.getTaskEvents(...args),
  getTaskMessages: (...args) => api.getTaskMessages(...args),
  sendTaskMessage: (...args) => api.sendTaskMessage(...args),
  getTaskTimeline: (...args) => api.getTaskTimeline(...args),
  getTaskTree: (...args) => api.getTaskTree(...args),
  getTaskFrontier: (...args) => api.getTaskFrontier(...args),
  getTaskAttackChain: (...args) => api.getTaskAttackChain(...args),
  getTaskEvidence: (...args) => api.getTaskEvidence(...args),
  getTaskReport: (...args) => api.getTaskReport(...args),
  getTaskEvidenceItem: (...args) => api.getTaskEvidenceItem(...args),
  sendTaskIntervention: (...args) => api.sendTaskIntervention(...args),
  updateTaskAuthorization: (...args) => api.updateTaskAuthorization(...args),
  stopTask: (...args) => api.stopTask(...args),
  resumeTask: (...args) => api.resumeTask(...args),
  getTaskAuthAdapters: (...args) => api.getTaskAuthAdapters(...args),
  createTaskAuthChallenge: (...args) => api.createTaskAuthChallenge(...args),
  refreshTaskAuthCaptcha: (...args) => api.refreshTaskAuthCaptcha(...args),
  sendTaskAuthCode: (...args) => api.sendTaskAuthCode(...args),
  submitTaskAuth: (...args) => api.submitTaskAuth(...args),
  openTaskBrowser: (...args) => api.openTaskBrowser(...args)
}))

vi.mock('@/utils/taskStream', () => ({
  createTaskEventStream: (options) => {
    streamOptions.push(options)
    return { start: streamStart, stop: streamStop, cursor: 0, finished: false }
  }
}))

const TASK = {
  taskId: 't1',
  target: 'https://target.test',
  mode: 'auto',
  state: 'running',
  scope: { allow_hosts: ['target.test', 'api.target.test'] },
  treeVersion: 7,
  reportId: 'r1',
  reportKind: 'final',
  findingCount: 3,
  createdAt: '2026-01-01T00:00:00',
  updatedAt: '2026-01-01T00:10:00'
}

function mountDetail() {
  return mount(TaskDetailView, { global: { plugins: [ElementPlus] }, attachTo: document.body })
}

beforeEach(() => {
  Object.values(api).forEach((mock) => mock.mockReset())
  streamOptions.length = 0
  streamStart.mockReset()
  streamStop.mockReset()

  api.getTask.mockResolvedValue({ code: 200, data: { ...TASK } })
  api.getTaskEvents.mockResolvedValue({
    code: 200,
    data: {
      events: [{ seq: 1, type: 'thinking', payload: '{"text":"推理一下"}', createdAt: '2026-01-01T00:00:01' }],
      nextSince: 2,
      total: 1,
      state: 'running'
    }
  })
  api.getTaskTimeline.mockResolvedValue({ code: 200, data: [] })
  api.getTaskMessages.mockResolvedValue({
    code: 200,
    data: { items: [], nextSince: 0, total: 0 }
  })
  api.sendTaskMessage.mockResolvedValue({
    code: 200,
    data: {
      id: 'm-new',
      taskId: 't1',
      sender: 'user',
      content: '测试消息',
      kind: 'text',
      createdAt: '2026-01-01T00:00:03'
    }
  })
  api.getTaskTree.mockResolvedValue({ code: 200, data: { hypotheses: [], edges: [] } })
  api.getTaskFrontier.mockResolvedValue({ code: 200, data: [] })
  api.getTaskAttackChain.mockResolvedValue({
    code: 200,
    data: { candidate: [], confirmed: [], dead: [], edges: [] }
  })
  api.getTaskEvidence.mockResolvedValue({ code: 200, data: [] })
  api.getTaskReport.mockResolvedValue({
    code: 200,
    data: { reportId: 'r1', taskId: 't1', kind: 'final', markdown: '# 结论\n\n测试报告正文' }
  })
  api.sendTaskIntervention.mockResolvedValue({ code: 200, data: { seq: 9, type: 'intervention', payload: '{}' } })
  document.body.innerHTML = ''
})

describe('TaskDetailView 任务闭环', () => {
  it('renders the contract facts and opens the event stream', async () => {
    const wrapper = mountDetail()
    await flushPromises()

    const facts = wrapper.find('[data-test="task-facts"]')
    expect(facts.exists()).toBe(true)
    expect(facts.text()).toContain('https://target.test')
    expect(facts.text()).toContain('target.test, api.target.test')
    expect(facts.text()).toContain('7')
    expect(facts.text()).toContain('final')
    expect(facts.text()).toContain('3')
    expect(api.getTaskEvents).toHaveBeenCalledWith('t1', 0)
    expect(streamOptions).toHaveLength(1)
    expect(streamStart).toHaveBeenCalledTimes(1)
  })

  it('stops reconnecting after the stream reports done', async () => {
    mountDetail()
    await flushPromises()
    expect(streamOptions).toHaveLength(1)

    api.getTask.mockResolvedValue({ code: 200, data: { ...TASK, state: 'done' } })
    streamOptions[0].onDone('done')
    await flushPromises()

    expect(streamStop).toHaveBeenCalled()
    expect(api.getTask).toHaveBeenCalled()
  })

  it('sends a note intervention from the overview form', async () => {
    const wrapper = mountDetail()
    await flushPromises()

    await wrapper.find('textarea').setValue('优先看 /admin')
    await wrapper.find('[data-test="intervene-note"]').trigger('click')
    await flushPromises()

    expect(api.sendTaskIntervention).toHaveBeenCalledWith('t1', { action: 'note', message: '优先看 /admin' })
  })

  it('loads the report when the report tab is opened', async () => {
    const wrapper = mountDetail()
    await flushPromises()

    const reportTab = wrapper.findAll('.detail-tab').find((tab) => tab.text() === '报告')
    expect(reportTab).toBeTruthy()
    await reportTab.trigger('click')
    await flushPromises()

    expect(api.getTaskReport).toHaveBeenCalledWith('t1')
    expect(wrapper.find('[data-test="report-body"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="report-body"]').text()).toContain('测试报告正文')
  })

  it('renders the frontier queue from /frontier on the tree tab', async () => {
    api.getTaskFrontier.mockResolvedValue({
      code: 200,
      data: [
        { id: 'h1', claim: '普通用户可越权读取订单', score: 0.732, rank_reason: 'confidence=0.72 impact=0.85 cost=0.20 freshness=1.00' },
        { id: 'h2', claim: '下单接口缺少幂等', score: 0.51, rank_reason: 'confidence=0.50 impact=0.70 cost=0.40 freshness=1.00' }
      ]
    })
    const wrapper = mountDetail()
    await flushPromises()

    const treeTab = wrapper.findAll('.detail-tab').find((tab) => tab.text() === '树')
    await treeTab.trigger('click')
    await flushPromises()

    expect(api.getTaskFrontier).toHaveBeenCalledWith('t1')
    const panel = wrapper.find('[data-test="frontier-panel"]')
    expect(panel.exists()).toBe(true)
    const rows = wrapper.findAll('[data-test="frontier-list"] .frontier-row')
    expect(rows).toHaveLength(2)
    expect(rows[0].text()).toContain('普通用户可越权读取订单')
    expect(rows[0].text()).toContain('0.732')
    expect(wrapper.find('[data-test="frontier-empty"]').exists()).toBe(false)
  })

  it('keeps the tree usable when /frontier fails (error shown, no fake ranking)', async () => {
    api.getTaskFrontier.mockRejectedValue(new Error('frontier 不可用'))
    api.getTaskTree.mockResolvedValue({
      code: 200,
      data: {
        hypotheses: [
          { id: 'h1', claim: '待验证分支', status: 'open', confidence: 0.4, evidence_ids: [] }
        ],
        edges: []
      }
    })
    const wrapper = mountDetail()
    await flushPromises()

    const treeTab = wrapper.findAll('.detail-tab').find((tab) => tab.text() === '树')
    await treeTab.trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-test="frontier-error"]').exists()).toBe(true)
    // 回落：仍用树里的 open 节点，只是不带任何 fabricate 的 score 排序
    expect(wrapper.find('[data-test="frontier-list"]').exists()).toBe(true)
    expect(api.getTaskFrontier).toHaveBeenCalledWith('t1')
  })

  it('opens an independent chat window that stays beside task events and excludes tool trace rows', async () => {
    api.getTaskMessages.mockResolvedValue({
      code: 200,
      data: {
        items: [
          {
            id: 1,
            taskId: 't1',
            sender: 'user',
            content: '现在证据是什么？',
            kind: 'message',
            createdAt: '2026-12-15T10:00:00'
          },
          {
            id: 2,
            taskId: 't1',
            sender: 'assistant',
            content: '已确认越权读取证据 ev-order-42。',
            kind: 'message',
            createdAt: '2026-12-15T10:00:01'
          },
          {
            id: 3,
            taskId: 't1',
            sender: 'tool',
            content: '调用 http_request 获取订单',
            kind: 'tool_call',
            toolName: 'http_request',
            toolCallId: 'call-1',
            payload: { url: 'https://target.test/api/orders/42' },
            createdAt: '2026-12-15T10:00:02'
          }
        ],
        nextSince: 3,
        total: 3
      }
    })
    const wrapper = mountDetail()
    await flushPromises()

    expect(api.getTaskMessages).toHaveBeenCalledWith('t1', 0, 100)
    // Chat is a separate window/tab-free surface, not another detail tab.
    expect(wrapper.findAll('.detail-tab').some((tab) => tab.text() === '对话')).toBe(false)
    expect(wrapper.find('[data-test="task-chat-window"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="task-conversation"]').exists()).toBe(true)
    const chat = wrapper.find('[data-test="task-conversation"]')
    expect(chat.text()).toContain('现在证据是什么？')
    expect(chat.text()).toContain('已确认越权读取证据 ev-order-42。')
    expect(chat.text()).not.toContain('http_request')
    expect(chat.text()).not.toContain('tool_call')
    expect(chat.text()).not.toContain('https://target.test/api/orders/42')

    // Switching the left pane to task events keeps the chat window open side-by-side.
    const eventsTab = wrapper.findAll('.detail-tab').find((tab) => tab.text() === '事件')
    expect(eventsTab).toBeTruthy()
    await eventsTab.trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="event-list"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="task-chat-window"]').exists()).toBe(true)

    // 任务 SSE 的 message 事件经 TaskDetailView 的 events 传给 TaskConversation，实时合并进同一对话。
    expect(streamOptions).toHaveLength(1)
    streamOptions[0].onEvent({
      seq: 8,
      type: 'message',
      payload: {
        id: 4,
        taskId: 't1',
        sender: 'assistant',
        content: '通过任务 SSE 合并进对话的新回复 ✅',
        kind: 'message',
        payload: { evidenceId: 'ev-order-42' },
        createdAt: '2026-12-15T10:00:03'
      },
      createdAt: '2026-12-15T10:00:03'
    })
    await flushPromises()
    expect(wrapper.findAll('[data-test="message-card"]')).toHaveLength(3)
    expect(wrapper.text()).toContain('通过任务 SSE 合并进对话的新回复 ✅')
    expect(chat.text()).not.toContain('"evidenceId": "ev-order-42"')

    // Closing the window hides it; the always-available toggle reopens it.
    await wrapper.find('[data-test="conversation-close"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="task-chat-window"]').exists()).toBe(false)
    await wrapper.find('[data-test="chat-toggle"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="task-chat-window"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('keeps polling and retries SSE creation after retry-limit closes the stream', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] })
    try {
      api.getTaskEvents.mockResolvedValue({
        code: 200,
        data: { events: [], nextSince: 1, total: 0, state: 'running' }
      })
      const wrapper = mountDetail()
      await flushPromises()
      expect(streamOptions).toHaveLength(1)

      streamOptions[0].onClose({ reason: 'retry-limit' })
      await flushPromises()
      expect(streamStop).toHaveBeenCalled()
      // 进入轮询时立即拉一次事件兜底。
      expect(api.getTaskEvents.mock.calls.length).toBeGreaterThanOrEqual(2)

      await vi.advanceTimersByTimeAsync(3000)
      await flushPromises()
      expect(streamOptions.length).toBeGreaterThanOrEqual(2)
      expect(streamStart.mock.calls.length).toBeGreaterThanOrEqual(2)
      wrapper.unmount()
    } finally {
      vi.useRealTimers()
    }
  })

  it('shows authorization fields and saves supplementary authorization for an existing task, notifying the AI chat', async () => {
    api.updateTaskAuthorization.mockResolvedValue({
      code: 200,
      data: {
        ...TASK,
        authorizationRef: 'SRC-2026-00123',
        engagementId: 88,
        scope: {
          allow_hosts: ['www.example.com', 'api.example.com'],
          authorizer: '自有 SRC',
          authorization_notes: '仅只读验证'
        }
      }
    })
    const wrapper = mountDetail()
    await flushPromises()

    expect(wrapper.find('[data-test="authorization-summary"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="authorization-missing"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="auth-edit-open"]').exists()).toBe(true)

    await wrapper.find('[data-test="auth-edit-open"]').trigger('click')
    await flushPromises()
    const setNative = (selector, value) => {
      const el = document.querySelector(selector)
      expect(el).toBeTruthy()
      el.value = value
      el.dispatchEvent(new Event('input', { bubbles: true }))
    }
    setNative('[data-test="auth-ref-input"]', 'SRC-2026-00123')
    setNative('[data-test="auth-engagement-input"]', '88')
    setNative('[data-test="auth-allow-hosts-input"]', 'www.example.com, api.example.com')
    setNative('[data-test="auth-authorizer-input"]', '自有 SRC')
    setNative('[data-test="auth-notes-input"]', '仅只读验证')
    await flushPromises()

    document.querySelector('[data-test="auth-save"]').click()
    await flushPromises()
    await flushPromises()

    expect(api.updateTaskAuthorization).toHaveBeenCalledWith('t1', {
      authorizationRef: 'SRC-2026-00123',
      engagementId: 88,
      scope: expect.objectContaining({
        allow_hosts: ['www.example.com', 'api.example.com'],
        authorizer: '自有 SRC',
        authorization_notes: '仅只读验证'
      })
    })
    expect(api.sendTaskMessage).toHaveBeenCalledWith(
      't1',
      expect.stringContaining('SRC-2026-00123')
    )
    expect(api.sendTaskMessage.mock.calls[0][1]).toContain('www.example.com, api.example.com')
    wrapper.unmount()
  })
})
