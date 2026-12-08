import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ElementPlus from 'element-plus'
import AuthPanel from '@/components/AuthPanel.vue'

const { adaptersMock, challengeMock, refreshMock, sendCodeMock, submitMock, browserMock } = vi.hoisted(() => ({
  adaptersMock: vi.fn(),
  challengeMock: vi.fn(),
  refreshMock: vi.fn(),
  sendCodeMock: vi.fn(),
  submitMock: vi.fn(),
  browserMock: vi.fn()
}))

vi.mock('@/api/tasks', () => ({
  getTaskAuthAdapters: (...args) => adaptersMock(...args),
  createTaskAuthChallenge: (...args) => challengeMock(...args),
  refreshTaskAuthCaptcha: (...args) => refreshMock(...args),
  sendTaskAuthCode: (...args) => sendCodeMock(...args),
  submitTaskAuth: (...args) => submitMock(...args),
  openTaskBrowser: (...args) => browserMock(...args)
}))

const ADAPTERS = [{ id: 'lab', label: '靶场登录', login_url: 'https://lab.example/login' }]

const FIELDS = [
  { key: 'email', label: '邮箱', label_orig: 'Email', type: 'email', required: true },
  { key: 'password', label: '密码', label_orig: 'Password', type: 'password', required: true },
  { key: 'phone', label: '手机号', label_orig: 'Phone', type: 'tel', required: false },
  { key: 'role', label: '角色', label_orig: 'Role', type: 'select', options: ['admin', 'user'] },
  { key: 'remember', label: '记住我', label_orig: 'Remember me', type: 'checkbox' },
  { key: 'note', label: '备注', label_orig: 'Note', type: 'textarea' },
  { key: 'captcha', label: '图形验证码', label_orig: 'Captcha', type: 'captcha', required: true },
  { key: 'code', label: '邮箱验证码', label_orig: 'Email code', type: 'sms_code', required: true }
]

const CHALLENGE = {
  adapter_id: 'lab',
  label: '靶场登录',
  login_url: 'https://lab.example/login',
  session_token: 'sess-1',
  step: { id: 'step-1', title: '账号密码' },
  steps: [
    { id: 'step-1', title: '账号密码' },
    { id: 'step-2', title: '邮箱验证码' }
  ],
  fields: FIELDS,
  captcha: { id: 'cap-1', image: 'base64image', refreshable: true },
  send_code: { label: '发送验证码', cooldown_seconds: 30 },
  browser: { fallback: 'window' }
}

function mountPanel(props = {}) {
  return mount(AuthPanel, {
    props: { taskId: 't1', state: 'waiting_login', mode: 'login', target: 'https://lab.example', ...props },
    global: { plugins: [ElementPlus] },
    attachTo: document.body
  })
}

// happy-dom/Node 混用时的存储替身，只用于断言“没有写本地存储”。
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

let storage

beforeEach(() => {
  adaptersMock.mockReset().mockResolvedValue({ code: 200, data: ADAPTERS })
  challengeMock.mockReset().mockResolvedValue({ code: 200, data: JSON.parse(JSON.stringify(CHALLENGE)) })
  refreshMock.mockReset()
  sendCodeMock.mockReset()
  submitMock.mockReset()
  browserMock.mockReset()
  storage = memoryStorage()
  vi.stubGlobal('localStorage', storage)
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
})

describe('AuthPanel 动态字段', () => {
  it('renders adapter fields, login url, bilingual labels and step progress', async () => {
    const wrapper = mountPanel()
    await flushPromises()

    expect(adaptersMock).toHaveBeenCalledWith('t1')
    expect(challengeMock).toHaveBeenCalledWith('t1', 'lab')
    expect(wrapper.find('[data-test="login-url"]').text()).toContain('https://lab.example/login')
    expect(wrapper.find('[data-test="step-progress"]').text()).toContain('步骤 1/2')

    expect(wrapper.text()).toContain('邮箱')
    expect(wrapper.text()).toContain('Email')
    expect(wrapper.find('input[type="email"]').exists()).toBe(true)
    expect(wrapper.find('input[type="tel"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="field-password"] input').attributes('type')).toBe('password')
    expect(wrapper.find('[data-test="field-role"] .el-select').exists()).toBe(true)
    expect(wrapper.find('[data-test="field-note"] textarea').exists()).toBe(true)
    expect(wrapper.find('[data-test="field-remember"] .el-checkbox').exists()).toBe(true)
    expect(wrapper.find('[data-test="captcha-image"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="send-code"]').exists()).toBe(true)

    // 不自动发送验证码、不自动提交
    expect(sendCodeMock).not.toHaveBeenCalled()
    expect(submitMock).not.toHaveBeenCalled()
  })

  it('refreshes the captcha image without submitting', async () => {
    refreshMock.mockResolvedValue({ code: 200, data: { id: 'cap-2', image: 'bmV3', refreshable: true } })
    const wrapper = mountPanel()
    await flushPromises()

    await wrapper.find('[data-test="captcha-refresh"]').trigger('click')
    await flushPromises()

    expect(refreshMock).toHaveBeenCalledWith('t1', { adapter_id: 'lab', session_token: 'sess-1' })
    expect(wrapper.find('[data-test="captcha-image"]').attributes('src')).toContain('bmV3')
    expect(submitMock).not.toHaveBeenCalled()
  })
})

describe('AuthPanel 发送验证码倒计时', () => {
  it('sends only on click and disables the button during cooldown', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    sendCodeMock.mockResolvedValue({ code: 200, data: { ok: true, cooldown_seconds: 30 } })
    const wrapper = mountPanel()
    await flushPromises()

    expect(sendCodeMock).not.toHaveBeenCalled()
    const button = wrapper.find('[data-test="send-code"]')
    expect(button.attributes('disabled')).toBeUndefined()

    await button.trigger('click')
    await flushPromises()

    expect(sendCodeMock).toHaveBeenCalledTimes(1)
    expect(sendCodeMock).toHaveBeenCalledWith('t1', {
      adapter_id: 'lab',
      session_token: 'sess-1',
      values: expect.any(Object)
    })
    expect(wrapper.find('[data-test="send-code"]').attributes('disabled')).toBeDefined()
    expect(wrapper.find('[data-test="send-code"]').text()).toContain('30s')

    vi.advanceTimersByTime(1000)
    await nextTick()
    expect(wrapper.find('[data-test="send-code"]').text()).toContain('29s')

    // 冷却期内再次点击不会重复发送
    await wrapper.find('[data-test="send-code"]').trigger('click')
    await flushPromises()
    expect(sendCodeMock).toHaveBeenCalledTimes(1)

    vi.advanceTimersByTime(30000)
    await nextTick()
    expect(wrapper.find('[data-test="send-code"]').attributes('disabled')).toBeUndefined()
  })
})

describe('AuthPanel 多步骤与提交', () => {
  it('advances to next_step with updated fields', async () => {
    submitMock.mockResolvedValue({
      code: 200,
      data: {
        ok: true,
        next_step: { id: 'step-2', title: '邮箱验证码' },
        fields: [{ key: 'code', label: '邮箱验证码', label_orig: 'Email code', type: 'sms_code', required: true }],
        blocked_biometric: false,
        needs_browser: false,
        message: ''
      }
    })
    const wrapper = mountPanel()
    await flushPromises()

    await wrapper.find('[data-test="auth-form"]').trigger('submit')
    await flushPromises()

    expect(submitMock).toHaveBeenCalledWith('t1', {
      adapter_id: 'lab',
      session_token: 'sess-1',
      step: 'step-1',
      values: expect.any(Object)
    })
    expect(wrapper.find('[data-test="step-progress"]').text()).toContain('步骤 2/2')
    expect(wrapper.find('[data-test="field-code"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="field-email"]').exists()).toBe(false)
  })

  it('keeps the form retryable and clears the password after a failed submit', async () => {
    submitMock.mockResolvedValue({
      code: 200,
      data: { ok: false, message: '验证码错误，请重试', blocked_biometric: false, needs_browser: false }
    })
    const wrapper = mountPanel()
    await flushPromises()

    await wrapper.find('[data-test="field-password"] input').setValue('s3cret-pass')
    await wrapper.find('[data-test="auth-form"]').trigger('submit')
    await flushPromises()

    expect(submitMock).toHaveBeenCalledTimes(1)
    expect(wrapper.find('[data-test="auth-error"]').text()).toContain('验证码错误')
    expect(wrapper.find('[data-test="auth-submit"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="field-password"] input').element.value).toBe('')
    expect(storage.length).toBe(0)

    // 可重试：再次提交仍会调用接口
    await wrapper.find('[data-test="auth-form"]').trigger('submit')
    await flushPromises()
    expect(submitMock).toHaveBeenCalledTimes(2)
  })

  it('surfaces needs_browser without submitting on its own', async () => {
    submitMock.mockResolvedValue({
      code: 200,
      data: { ok: false, needs_browser: true, message: '无法识别字段', blocked_biometric: false }
    })
    const wrapper = mountPanel()
    await flushPromises()

    await wrapper.find('[data-test="auth-form"]').trigger('submit')
    await flushPromises()

    expect(wrapper.find('[data-test="needs-browser"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="needs-browser"]').text()).toContain('浏览器')
    expect(wrapper.find('[data-test="auth-error"]').text()).toContain('无法识别字段')
    expect(browserMock).not.toHaveBeenCalled()
  })
})

describe('AuthPanel blocked_biometric', () => {
  it('shows the biometric banner with a browser handoff entry point', async () => {
    browserMock.mockResolvedValue({
      code: 200,
      data: { mode: 'window', url: 'about:blank', session_id: 'win-1' }
    })
    const wrapper = mountPanel({ state: 'blocked_biometric' })
    await flushPromises()

    const banner = wrapper.find('[data-test="biometric-banner"]')
    expect(banner.exists()).toBe(true)
    expect(banner.text()).toContain('刷脸')
    expect(banner.text()).toContain('不支持')

    await wrapper.find('[data-test="open-browser"]').trigger('click')
    await flushPromises()

    expect(browserMock).toHaveBeenCalledWith('t1', 'https://lab.example/login')
    expect(wrapper.find('[data-test="browser-session"]').text()).toContain('win-1')
  })

  it('renders the noVNC link and iframe when the backend returns novnc mode', async () => {
    browserMock.mockResolvedValue({
      code: 200,
      data: { mode: 'novnc', url: 'https://novnc.example/session/1', session_id: 'n1' }
    })
    const wrapper = mountPanel({ state: 'blocked_biometric' })
    await flushPromises()

    await wrapper.find('[data-test="open-browser"]').trigger('click')
    await flushPromises()

    const iframe = wrapper.find('iframe')
    expect(iframe.exists()).toBe(true)
    expect(iframe.attributes('src')).toBe('https://novnc.example/session/1')
    expect(wrapper.find('[data-test="browser-session"]').text()).toContain('https://novnc.example/session/1')
  })
})
