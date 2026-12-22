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
      getTaskInvestigation: fn(),
      getTaskReport: fn(),
      getTaskEvidenceItem: fn(),
      sendTaskIntervention: fn(),
      updateTaskAuthorization: fn(),
      stopTask: fn(),
      resumeTask: fn(),
      getTaskAuthAdapters: fn(),
      createTaskAuthChallenge: fn(),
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
  getTaskInvestigation: (...args) => api.getTaskInvestigation(...args),
  getTaskReport: (...args) => api.getTaskReport(...args),
  getTaskEvidenceItem: (...args) => api.getTaskEvidenceItem(...args),
  sendTaskIntervention: (...args) => api.sendTaskIntervention(...args),
  updateTaskAuthorization: (...args) => api.updateTaskAuthorization(...args),
  stopTask: (...args) => api.stopTask(...args),
  resumeTask: (...args) => api.resumeTask(...args),
  getTaskAuthAdapters: (...args) => api.getTaskAuthAdapters(...args),
  createTaskAuthChallenge: (...args) => api.createTaskAuthChallenge(...args),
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
  api.getTaskInvestigation.mockResolvedValue({
    code: 200,
    data: {
      task: { ...TASK },
      agents: [],
      attempts: [],
      evidence: [],
      hypotheses: [],
      findings: [],
      graph: { nodes: [], edges: [] }
    }
  })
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

  it('loads the real investigation ledger and renders agents, attempts, evidence, hypotheses and findings', async () => {
    api.getTaskInvestigation.mockResolvedValue({
      code: 200,
      data: {
        task: { ...TASK },
        agents: [
          {
            id: 'main',
            name: '主执行单元',
            role: 'supervisor',
            status: 'running',
            created_at: '2026-01-01T00:00:00',
            result: { summary: '正在核对越权订单证据' }
          }
        ],
        attempts: [
          {
            id: 'a1',
            tool: 'http_request',
            status: 'success',
            agent_id: 'main',
            target: 'https://target.test/api/orders/42',
            error: null,
            evidence_ids: ['EV-42'],
            content_sha256: 'abcdef1234567890abcdef',
            created_at: '2026-01-01T00:01:00'
          }
        ],
        evidence: [
          {
            evidence_id: 'EV-42',
            type: 'tool_result',
            source: 'http_request',
            summary: '订单 42 返回 200',
            payload: { status: 200 },
            agent_id: 'main',
            tool_call_id: 'call-42',
            content_sha256: 'abcdef1234567890abcdef',
            created_at: '2026-01-01T00:01:00'
          }
        ],
        hypotheses: [
          {
            id: 'h-real',
            claim: '普通用户可越权读取订单',
            status: 'open',
            confidence: null,
            evidence_ids: ['EV-42'],
            dimension: 'authz'
          }
        ],
        findings: [
          {
            id: 'f1',
            title: '越权读取订单',
            severity: 'high',
            status: 'confirmed',
            ai_verdict: 'confirmed',
            verification_level: 'ai_confirmed',
            evidence_ids: ['EV-42']
          }
        ]
      }
    })
    const wrapper = mountDetail()
    await flushPromises()

    expect(api.getTaskInvestigation).toHaveBeenCalledWith('t1')
    const text = wrapper.text()
    expect(text).toContain('主执行单元')
    expect(text).toContain('supervisor')
    expect(text).toContain('运行中')
    expect(text).toContain('正在核对越权订单证据')
    expect(text).toContain('http_request')
    expect(text).toContain('https://target.test/api/orders/42')
    expect(text).toContain('EV-42')
    expect(text).toContain('普通用户可越权读取订单')
    expect(text).toContain('置信度：—')
    expect(text).toContain('越权读取订单')
    expect(text).toContain('AI 结论（未独立验证）')
    expect(wrapper.find('[data-test="agent-card"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="attempt-row"]').text()).toContain('EV-42')

    const findingsTab = wrapper.findAll('.detail-tab').find((tab) => tab.text() === '发现')
    await findingsTab.trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="findings-pane"]').text()).toContain('AI 结论（未独立验证）')
    expect(wrapper.find('[data-test="findings-pane"]').text()).toContain('EV-42')
    wrapper.unmount()
  })

  it('shows an empty hypothesis state without any seeded H1 or fabricated confidence', async () => {
    const wrapper = mountDetail()
    await flushPromises()

    expect(wrapper.find('[data-test="hypotheses-empty"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="hypotheses-section"]').text()).toContain('暂无假设记录')
    expect(wrapper.find('[data-test="agents-empty"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="attempts-empty"]').exists()).toBe(true)
    expect(wrapper.find('.detail-tab').exists()).toBe(true)
    expect(wrapper.findAll('.detail-tab').some((tab) => tab.text() === '树')).toBe(false)
    expect(wrapper.text()).not.toContain('未建立目标模型')
    expect(wrapper.text()).not.toContain('0%')
    wrapper.unmount()
  })

  it('shows an investigation error with retry and does not fall back to fake rows', async () => {
    api.getTaskInvestigation.mockRejectedValueOnce(new Error('调查账本不可用'))
    const wrapper = mountDetail()
    await flushPromises()

    const error = wrapper.find('[data-test="investigation-error"]')
    expect(error.exists()).toBe(true)
    expect(error.text()).toContain('调查账本不可用')
    expect(wrapper.find('[data-test="hypotheses-row"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="agents-empty"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('暂无假设记录')

    api.getTaskInvestigation.mockResolvedValueOnce({
      code: 200,
      data: {
        task: { ...TASK },
        agents: [],
        attempts: [],
        evidence: [],
        hypotheses: [{ id: 'h2', claim: '重试后读取到的真实假设', status: 'open', evidence_ids: [] }],
        findings: []
      }
    })
    await wrapper.find('[data-test="investigation-retry"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="investigation-error"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('重试后读取到的真实假设')
    wrapper.unmount()
  })

  it('opens evidence detail from the real investigation payload without the legacy detail endpoint', async () => {
    api.getTaskInvestigation.mockResolvedValue({
      code: 200,
      data: {
        task: { ...TASK },
        agents: [],
        attempts: [],
        evidence: [
          {
            evidence_id: 'EV-9',
            type: 'tool_result',
            source: 'http_request',
            summary: '订单接口返回',
            payload: { status: 200, body: '订单详情' },
            agent_id: 'main',
            tool_call_id: 'call-9',
            content_sha256: 'fedcba0987654321',
            created_at: '2026-01-01T00:02:00'
          }
        ],
        hypotheses: [],
        findings: []
      }
    })
    const wrapper = mountDetail()
    await flushPromises()

    const evidenceTab = wrapper.findAll('.detail-tab').find((tab) => tab.text() === '证据')
    await evidenceTab.trigger('click')
    await flushPromises()
    const card = wrapper.find('[data-test="evidence-card"]')
    expect(card.exists()).toBe(true)
    expect(card.text()).toContain('EV-9')
    await card.trigger('click')
    await flushPromises()

    const drawer = wrapper.find('[data-test="evidence-drawer"]')
    expect(drawer.exists()).toBe(true)
    expect(drawer.text()).toContain('订单接口返回')
    expect(drawer.text()).toContain('订单详情')
    expect(api.getTaskEvidenceItem).not.toHaveBeenCalled()
    wrapper.unmount()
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

  it('shows the task blackboard graph from investigation.graph in the visible overview and keeps one instance on the investigation tab', async () => {
    const assetTarget = 'https://target.test/api/orders/42'
    api.getTaskInvestigation.mockResolvedValue({
      code: 200,
      data: {
        task: { ...TASK },
        agents: [],
        attempts: [],
        evidence: [],
        hypotheses: [],
        findings: [],
        graph: {
          nodes: [
            {
              id: 'n-main',
              key: 'agent:main',
              type: 'agent',
              label: '主执行单元 · supervisor',
              status: 'running',
              data: { agent_id: 'main', name: '主执行单元', role: 'supervisor' }
            },
            {
              id: 'n-intent',
              key: 'intent:sub1',
              type: 'intent',
              label: '检查订单接口越权',
              status: 'running',
              data: { agent_id: 'sub1', name: '子执行单元 A', role: 'worker', brief: '检查订单接口越权' }
            },
            {
              id: 'n-sub',
              key: 'agent:sub1',
              type: 'agent',
              label: '子执行单元 A · worker',
              status: 'done',
              data: { agent_id: 'sub1', name: '子执行单元 A', role: 'worker', parent_agent_id: 'main' }
            },
            {
              id: 'n-asset',
              key: `asset:${assetTarget}`,
              type: 'asset',
              label: assetTarget,
              status: 'observed',
              data: { target: assetTarget, last_tool: 'http_request' }
            },
            {
              id: 'n-ev',
              key: 'evidence:EV-42',
              type: 'evidence',
              label: 'http_request · 订单 42 返回 200',
              status: 'ok',
              data: { evidence_id: 'EV-42', tool: 'http_request', agent_id: 'sub1', target: assetTarget, ok: true }
            }
          ],
          edges: [
            { id: 'e1', source: 'agent:main', target: 'intent:sub1', relation: 'spawned' },
            { id: 'e2', source: 'intent:sub1', target: 'agent:sub1', relation: 'assigned_to' },
            { id: 'e3', source: 'agent:sub1', target: 'evidence:EV-42', relation: 'produced' },
            { id: 'e4', source: `asset:${assetTarget}`, target: 'evidence:EV-42', relation: 'observed_by' }
          ]
        }
      }
    })
    const wrapper = mountDetail()
    await flushPromises()

    // 默认“概览”标签页的 InvestigationPanel 顶部直接可见任务黑板图。
    const overview = wrapper.find('[data-test="investigation-overview"]')
    expect(overview.exists()).toBe(true)
    expect(overview.find('[data-test="graph-panel"]').exists()).toBe(true)
    expect(wrapper.findAll('[data-test="graph-panel"]')).toHaveLength(1)
    expect(wrapper.findAll('[data-test="graph-node-card"]')).toHaveLength(5)
    expect(wrapper.findAll('[data-test="graph-edge"]')).toHaveLength(4)

    const overviewText = overview.text()
    expect(overviewText).toContain('任务黑板')
    expect(overviewText).toContain('检查订单接口越权')
    expect(overviewText).toContain('子执行单元 A · worker')
    expect(overviewText).toContain('产出')
    expect(overviewText).toContain('http_request · 订单 42 返回 200')
    expect(overviewText.indexOf('任务黑板')).toBeLessThan(overviewText.indexOf('假设'))

    // 状态来自真实节点：运行中、已完成、成功、已观测分别对应各自节点。
    const mainRow = wrapper
      .findAll('[data-test="graph-status-row"]')
      .find((row) => row.text().includes('主执行单元 · supervisor'))
    expect(mainRow.attributes('data-status')).toBe('running')
    expect(mainRow.text()).toContain('运行中')
    const subCard = wrapper
      .findAll('[data-test="graph-node-card"]')
      .find((card) => card.text().includes('子执行单元 A · worker'))
    expect(subCard.attributes('data-status')).toBe('done')
    expect(subCard.find('[data-test="graph-node-status"]').text()).toBe('已完成')
    expect(wrapper.find('[data-test="graph-asset-row"]').text()).toContain('已观测')
    expect(wrapper.find('[data-test="graph-asset-row"]').text()).toContain(assetTarget)
    expect(wrapper.find('[data-test="graph-panel"]').text()).toContain('节点 5')
    expect(wrapper.find('[data-test="graph-panel"]').text()).toContain('关系边 4')
    expect(api.getTaskInvestigation).toHaveBeenCalledWith('t1')

    const investigationTab = wrapper.findAll('.detail-tab').find((tab) => tab.text() === '调查')
    expect(investigationTab).toBeTruthy()
    await investigationTab.trigger('click')
    await flushPromises()

    const pane = wrapper.find('[data-test="investigation-pane"]')
    expect(pane.exists()).toBe(true)
    expect(pane.find('[data-test="graph-panel"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="investigation-overview"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-test="graph-panel"]')).toHaveLength(1)
    expect(wrapper.findAll('[data-test="graph-node-card"]')).toHaveLength(5)
    expect(wrapper.findAll('[data-test="graph-edge"]')).toHaveLength(4)
    expect(pane.find('[data-test="graph-panel"]').text()).toContain('检查订单接口越权')
    wrapper.unmount()
  })

  it('shows the empty blackboard hint when the investigation payload has no graph', async () => {
    api.getTaskInvestigation.mockResolvedValue({
      code: 200,
      data: {
        task: { ...TASK },
        agents: [],
        attempts: [],
        evidence: [],
        hypotheses: [],
        findings: []
      }
    })
    const wrapper = mountDetail()
    await flushPromises()

    expect(wrapper.findAll('[data-test="graph-panel"]')).toHaveLength(1)
    expect(wrapper.find('[data-test="graph-empty"]').text()).toBe('暂无任务黑板节点')
    expect(wrapper.find('[data-test="graph-node-card"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="graph-edge"]').exists()).toBe(false)
    wrapper.unmount()
  })
})
