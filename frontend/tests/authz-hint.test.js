/**
 * Phase 1.2：越权提示（authz_need_detected）+ 多会话登录位。
 *
 * 覆盖三件事：
 *   1. 事件流里没有 authz_need_detected 时，只有 1 个登录位、没有提示条；
 *   2. 注入事件后出现提示条（不是弹窗），点「加一个对比账号」长出第二个登录位；
 *   3. 「不再提示」写 localStorage.authz_hint_dismissed，刷新后不再渲染。
 * 另外覆盖 4 个 label 上限与"删除只删该 label"、以及事件流→提示条的接线
 * （TaskDetailView 用同一个 events 状态喂 AuthPanel）。
 */
import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ElementPlus from 'element-plus'
import AuthPanel from '@/components/AuthPanel.vue'
import { extractAuthzHint, AUTHZ_HINT_DISMISS_KEY } from '@/store/authzHint'

const { api, streamState } = vi.hoisted(() => {
  const fn = () => vi.fn()
  return {
    api: {
      // TaskDetailView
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
      stopTask: fn(),
      resumeTask: fn(),
      // AuthPanel
      getTaskAuthAdapters: fn(),
      createTaskAuthChallenge: fn(),
      refreshTaskAuthCaptcha: fn(),
      sendTaskAuthCode: fn(),
      submitTaskAuth: fn(),
      openTaskBrowser: fn(),
      startLoginHandoff: fn(),
      showLoginHandoffScreen: fn(),
      closeLoginHandoffScreen: fn(),
      fetchLoginHandoffScreenCookies: fn(),
      grabLoginHandoffCaptcha: fn(),
      refreshLoginHandoff: fn(),
      finishLoginHandoff: fn(),
      answerLoginHandoff: fn(),
      fetchLocalLoginCaptcha: fn(),
      submitLocalLogin: fn(),
      openBrowserHandoff: fn(),
      browserHandoffStatus: fn(),
      closeBrowserHandoff: fn()
    },
    streamState: { options: [] }
  }
})

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: { taskId: 't1' }, query: {} }),
  useRouter: () => ({ push: vi.fn() })
}))

vi.mock('@/api/tasks', () => api)

vi.mock('@/utils/taskStream', () => ({
  createTaskEventStream: (options) => {
    streamState.options.push(options)
    return { start: vi.fn(), stop: vi.fn(), cursor: 0, finished: false }
  }
}))

import TaskDetailView from '@/views/TaskDetailView.vue'

const HANDOFF = {
  session_id: 'handoff-1',
  url: 'https://lab.example/login',
  title: '靶场登录',
  roles: { username: '#email', password: '#password' },
  captcha: { kind: 'none' }
}

/** 后端 authz_hint.py 的真实 payload 形状。 */
const AUTHZ_EVENT_PAYLOAD = {
  reason: 'required_capability=authz.idor; object_id_in_endpoint',
  endpoint: 'http://127.0.0.1:18182/api/users/bob/orders',
  suggested: 'add_second_session'
}

const AUTHZ_HINT = {
  seq: 7,
  endpoint: AUTHZ_EVENT_PAYLOAD.endpoint,
  reason: AUTHZ_EVENT_PAYLOAD.reason,
  suggested: AUTHZ_EVENT_PAYLOAD.suggested
}

const TASK = {
  taskId: 't1',
  target: 'https://lab.example',
  mode: 'login',
  state: 'waiting_login',
  scope: { allow_hosts: ['lab.example'] },
  treeVersion: 1,
  reportKind: 'draft',
  findingCount: 0,
  createdAt: '2026-12-10T00:00:00',
  updatedAt: '2026-12-10T00:05:00'
}

const AUTH_STEP_EVENT = {
  seq: 3,
  type: 'auth_step',
  payload: JSON.stringify({
    source: 'url_probe',
    session_id: 'handoff-1',
    url: 'https://lab.example/login',
    title: '靶场登录',
    roles: { username: '#email', password: '#password' },
    captcha: { kind: 'none' }
  }),
  createdAt: '2026-12-10T00:00:02'
}

function memoryStorage() {
  const map = new Map()
  return {
    getItem: (key) => (map.has(key) ? map.get(key) : null),
    setItem: (key, value) => map.set(key, String(value)),
    removeItem: (key) => map.delete(key),
    clear: () => map.clear(),
    key: (index) => [...map.keys()][index] ?? null,
    get length() {
      return map.size
    }
  }
}

function mountPanel(props = {}) {
  return mount(AuthPanel, {
    props: {
      taskId: 't1',
      state: 'waiting_login',
      mode: 'login',
      target: 'https://lab.example',
      handoff: HANDOFF,
      ...props
    },
    global: { plugins: [ElementPlus] },
    attachTo: document.body
  })
}

function sessionRows(wrapper) {
  return wrapper.findAll('[data-test="session-row"]')
}

function sessionLabels(wrapper) {
  return sessionRows(wrapper).map((row) => row.attributes('data-session-label'))
}

let storage

beforeEach(() => {
  Object.values(api).forEach((mock) => mock.mockReset())
  streamState.options.length = 0
  api.getTask.mockResolvedValue({ code: 200, data: { ...TASK } })
  api.getTaskEvents.mockResolvedValue({
    code: 200,
    data: { events: [AUTH_STEP_EVENT], nextSince: 3, total: 1, state: 'waiting_login' }
  })
  api.getTaskTimeline.mockResolvedValue({ code: 200, data: [] })
  api.getTaskTree.mockResolvedValue({ code: 200, data: { hypotheses: [], edges: [] } })
  api.getTaskFrontier.mockResolvedValue({ code: 200, data: [] })
  api.getTaskAttackChain.mockResolvedValue({ code: 200, data: { candidate: [], confirmed: [], dead: [], edges: [] } })
  api.getTaskEvidence.mockResolvedValue({ code: 200, data: [] })
  api.getTaskReport.mockResolvedValue({ code: 200, data: null })
  api.showLoginHandoffScreen.mockResolvedValue({ code: 200, data: { ok: true, label: 'primary' } })
  api.closeLoginHandoffScreen.mockResolvedValue({ code: 200, data: { ok: true, closed: true } })
  api.finishLoginHandoff.mockResolvedValue({ code: 200, data: { ok: true, stored: true, resumed: true, cookie_count: 1 } })
  api.getTaskAuthAdapters.mockResolvedValue({ code: 200, data: [] })
  storage = memoryStorage()
  vi.stubGlobal('localStorage', storage)
  vi.spyOn(window, 'open').mockImplementation(() => null)
  document.body.innerHTML = ''
})

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
})

describe('authz hint · 事件解析', () => {
  it('extractAuthzHint 取最后一条 authz_need_detected，忽略其它事件', () => {
    expect(extractAuthzHint([])).toBeNull()
    expect(extractAuthzHint([
      { seq: 1, type: 'decision_frame', payload: '{}' },
      { seq: 2, type: 'tool_route', payload: '{}' }
    ])).toBeNull()

    const events = [
      { seq: 1, type: 'decision_frame', payload: '{"frame_id":"f1"}' },
      { seq: 2, type: 'authz_need_detected', payload: JSON.stringify({ ...AUTHZ_EVENT_PAYLOAD, endpoint: 'http://a/old' }) },
      { seq: 3, type: 'tool_route', payload: '{}' },
      { seq: 4, type: 'authz_need_detected', payload: JSON.stringify(AUTHZ_EVENT_PAYLOAD) }
    ]
    const hint = extractAuthzHint(events)
    expect(hint.endpoint).toBe(AUTHZ_EVENT_PAYLOAD.endpoint)
    expect(hint.reason).toContain('authz.idor')
    expect(hint.seq).toBe(4)
  })
})

describe('authz hint · 提示条与会话位', () => {
  it('没有事件时只有 1 个登录位，也不渲染提示条', async () => {
    const wrapper = mountPanel()
    await flushPromises()

    expect(sessionRows(wrapper)).toHaveLength(1)
    expect(sessionLabels(wrapper)).toEqual(['primary'])
    expect(wrapper.find('[data-test="authz-hint"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="session-new"]').exists()).toBe(true)

    wrapper.unmount()
  })

  it('注入 authz_need_detected 后出现提示条，点「加一个对比账号」长出第二位', async () => {
    const wrapper = mountPanel({ authzHint: AUTHZ_HINT })
    await flushPromises()

    const hint = wrapper.find('[data-test="authz-hint"]')
    expect(hint.exists()).toBe(true)
    // 提示条，不是弹窗：没有 dialog 容器
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    const text = wrapper.find('[data-test="authz-hint-text"]').text()
    expect(text).toContain('检测到可能需要验证越权')
    expect(text).toContain(AUTHZ_EVENT_PAYLOAD.endpoint)
    expect(text).toContain('要验证"用户 A 能否访问用户 B 的数据"需要两个账号')

    // 三个按钮都在
    expect(wrapper.find('[data-test="authz-add-compare"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="authz-not-now"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="authz-never"]').exists()).toBe(true)

    expect(sessionRows(wrapper)).toHaveLength(1)
    await wrapper.find('[data-test="authz-add-compare"]').trigger('click')
    await flushPromises()

    expect(sessionRows(wrapper)).toHaveLength(2)
    expect(sessionLabels(wrapper)).toEqual(['primary', 'secondary'])
    // 需求已满足，提示条收起
    expect(wrapper.find('[data-test="authz-hint"]').exists()).toBe(false)

    wrapper.unmount()
  })

  it('没有探测会话（无 handoff）时点「加一个对比账号」也能长出第二位', async () => {
    const wrapper = mountPanel({ handoff: null, authzHint: AUTHZ_HINT })
    await flushPromises()

    expect(wrapper.find('[data-test="session-list"]').exists()).toBe(false)
    await wrapper.find('[data-test="authz-add-compare"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-test="session-list"]').exists()).toBe(true)
    expect(sessionLabels(wrapper)).toEqual(['primary', 'secondary'])

    wrapper.unmount()
  })

  it('「暂不需要」只收起本次提示，不写 localStorage', async () => {
    const wrapper = mountPanel({ authzHint: AUTHZ_HINT })
    await flushPromises()

    await wrapper.find('[data-test="authz-not-now"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-test="authz-hint"]').exists()).toBe(false)
    expect(storage.getItem(AUTHZ_HINT_DISMISS_KEY)).toBeNull()
    expect(sessionRows(wrapper)).toHaveLength(1)

    wrapper.unmount()
  })

  it('「不再提示」写 localStorage，刷新后（重新挂载）不再渲染提示条', async () => {
    const first = mountPanel({ authzHint: AUTHZ_HINT })
    await flushPromises()
    await first.find('[data-test="authz-never"]').trigger('click')
    await flushPromises()

    expect(storage.getItem(AUTHZ_HINT_DISMISS_KEY)).toBe('1')
    expect(first.find('[data-test="authz-hint"]').exists()).toBe(false)
    first.unmount()

    // 重新挂载 = 刷新页面；事件还在，但用户已经选了不再提示
    const second = mountPanel({ authzHint: AUTHZ_HINT })
    await flushPromises()
    expect(second.find('[data-test="authz-hint"]').exists()).toBe(false)
    expect(sessionRows(second)).toHaveLength(1)
    second.unmount()
  })

  it('达 4 个 label 时新建按钮 disabled，并提示先删除不用的会话', async () => {
    const wrapper = mountPanel()
    await flushPromises()

    const newButton = () => wrapper.find('[data-test="session-new"]')
    for (let i = 0; i < 3; i += 1) {
      await newButton().trigger('click')
      await flushPromises()
    }

    expect(sessionRows(wrapper)).toHaveLength(4)
    expect(sessionLabels(wrapper)).toEqual(['primary', 'secondary', 'tertiary', 'quaternary'])
    expect(newButton().element.disabled).toBe(true)
    expect(wrapper.find('[data-test="session-limit-hint"]').text()).toContain('先删除不用的会话')
    expect(wrapper.find('[data-test="session-limit-hint"]').text()).toContain('4')

    wrapper.unmount()
  })

  it('每个 label 的按钮带自己的 label；删除只删该 label', async () => {
    const wrapper = mountPanel()
    await flushPromises()
    await wrapper.find('[data-test="session-new"]').trigger('click')
    await flushPromises()
    expect(sessionLabels(wrapper)).toEqual(['primary', 'secondary'])

    // 第二个登录位打开/完成都用自己的 label（后端 sessionId = screen-login-<label>）
    await wrapper.find('[data-test="open-real-screen-secondary"]').trigger('click')
    await flushPromises()
    expect(api.showLoginHandoffScreen).toHaveBeenCalledWith('t1', { url: HANDOFF.url, label: 'secondary' })

    await wrapper.find('[data-test="capture-cookies-secondary"]').trigger('click')
    await flushPromises()
    expect(api.finishLoginHandoff).toHaveBeenCalledWith(
      't1',
      expect.objectContaining({ label: 'secondary', resume: true })
    )

    // 删除 secondary：只调用这一个 label，primary 还在
    await wrapper.find('[data-test="session-delete-secondary"]').trigger('click')
    await flushPromises()
    expect(api.closeLoginHandoffScreen).toHaveBeenCalledWith('t1', { label: 'secondary' })
    expect(api.closeLoginHandoffScreen).toHaveBeenCalledTimes(1)
    expect(sessionLabels(wrapper)).toEqual(['primary'])

    wrapper.unmount()
  })

  it('后端返回 labels 时以服务端为准（screen-login- 前缀归一成 label）', async () => {
    api.showLoginHandoffScreen.mockResolvedValue({
      code: 200,
      data: { ok: true, labels: ['screen-login-alice', 'screen-login-bob'] }
    })
    const wrapper = mountPanel()
    await flushPromises()

    await wrapper.find('[data-test="open-real-screen"]').trigger('click')
    await flushPromises()

    expect(sessionLabels(wrapper)).toEqual(['alice', 'bob'])

    wrapper.unmount()
  })

  it('只剩一个登录位时删除按钮 disabled（不会把自己删空）', async () => {
    const wrapper = mountPanel()
    await flushPromises()

    const del = wrapper.find('[data-test="session-delete-primary"]')
    expect(del.element.disabled).toBe(true)

    wrapper.unmount()
  })
})

describe('authz hint · 事件流接线（TaskDetailView）', () => {
  it('task_event 流里的 authz_need_detected 让 AuthPanel 长出提示条', async () => {
    api.getTaskEvents.mockResolvedValue({
      code: 200,
      data: {
        events: [
          { seq: 1, type: 'decision_frame', payload: '{"frame_id":"f1","required_capability":"authz.idor"}' },
          {
            seq: 2,
            type: 'authz_need_detected',
            payload: JSON.stringify(AUTHZ_EVENT_PAYLOAD),
            createdAt: '2026-12-10T00:00:02'
          },
          AUTH_STEP_EVENT
        ],
        nextSince: 4,
        total: 3,
        state: 'waiting_login'
      }
    })

    const wrapper = mount(TaskDetailView, {
      global: { plugins: [ElementPlus] },
      attachTo: document.body
    })
    await flushPromises()

    const panel = wrapper.find('[data-test="auth-panel"]')
    expect(panel.exists()).toBe(true)

    const hint = panel.find('[data-test="authz-hint"]')
    expect(hint.exists()).toBe(true)
    expect(hint.text()).toContain(AUTHZ_EVENT_PAYLOAD.endpoint)
    expect(panel.findAll('[data-test="session-row"]')).toHaveLength(1)

    await hint.find('[data-test="authz-add-compare"]').trigger('click')
    await flushPromises()
    expect(panel.findAll('[data-test="session-row"]')).toHaveLength(2)

    wrapper.unmount()
  })

  it('没有该事件时 TaskDetailView 不渲染提示条', async () => {
    const wrapper = mount(TaskDetailView, {
      global: { plugins: [ElementPlus] },
      attachTo: document.body
    })
    await flushPromises()

    expect(wrapper.find('[data-test="auth-panel"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="authz-hint"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-test="session-row"]')).toHaveLength(1)

    wrapper.unmount()
  })
})
