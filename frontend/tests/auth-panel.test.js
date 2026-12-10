import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ElementPlus from 'element-plus'
import AuthPanel from '@/components/AuthPanel.vue'

// 2026-12-10：面板已删账号密码表单（登录统一走"真实画面"），这里同步把 mock 扩到
// handoff/finish 这组 API —— 旧测试还在找 [data-test="auth-form"]，导致 6 条恒红。
const {
  adaptersMock, challengeMock, refreshMock, sendCodeMock, submitMock, browserMock,
  handoffStartMock, handoffScreenMock, handoffFinishMock, handoffAnswerMock,
  handoffRefreshMock, handoffCaptchaMock, screensMock
} = vi.hoisted(() => ({
  adaptersMock: vi.fn(),
  challengeMock: vi.fn(),
  refreshMock: vi.fn(),
  sendCodeMock: vi.fn(),
  submitMock: vi.fn(),
  browserMock: vi.fn(),
  handoffStartMock: vi.fn(),
  handoffScreenMock: vi.fn(),
  handoffFinishMock: vi.fn(),
  handoffAnswerMock: vi.fn(),
  handoffRefreshMock: vi.fn(),
  handoffCaptchaMock: vi.fn(),
  screensMock: vi.fn()
}))

vi.mock('@/api/tasks', () => ({
  getTaskAuthAdapters: (...args) => adaptersMock(...args),
  createTaskAuthChallenge: (...args) => challengeMock(...args),
  refreshTaskAuthCaptcha: (...args) => refreshMock(...args),
  sendTaskAuthCode: (...args) => sendCodeMock(...args),
  submitTaskAuth: (...args) => submitMock(...args),
  openTaskBrowser: (...args) => browserMock(...args),
  startLoginHandoff: (...args) => handoffStartMock(...args),
  showLoginHandoffScreen: (...args) => handoffScreenMock(...args),
  finishLoginHandoff: (...args) => handoffFinishMock(...args),
  answerLoginHandoff: (...args) => handoffAnswerMock(...args),
  refreshLoginHandoff: (...args) => handoffRefreshMock(...args),
  grabLoginHandoffCaptcha: (...args) => handoffCaptchaMock(...args),
  fetchLoginHandoffScreens: (...args) => screensMock(...args)
}))

const ADAPTERS = [{ id: 'lab', label: '靶场登录', login_url: 'https://lab.example/login' }]

const FIELDS = [
  { key: 'email', label: '邮箱', label_orig: 'Email', type: 'email', required: true },
  { key: 'password', label: '密码', label_orig: 'Password', type: 'password', required: true },
  { key: 'captcha', label: '图形验证码', label_orig: 'Captcha', type: 'captcha', required: true }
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

const HANDOFF = {
  session_id: 'handoff-1',
  url: 'https://lab.example/login',
  title: '靶场登录',
  roles: { username: '#email', password: '#password', captcha: '#captchaCode' },
  captcha: { kind: 'image', imgs: [], input_selector: '#captchaCode' }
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
  handoffStartMock.mockReset()
  handoffScreenMock.mockReset().mockResolvedValue({ code: 200, data: { ok: true } })
  handoffFinishMock.mockReset()
  handoffAnswerMock.mockReset()
  handoffRefreshMock.mockReset()
  handoffCaptchaMock.mockReset()
  // N-36：默认"别的任务里没有会话"，避免每个用例都被跨任务下拉干扰
  screensMock.mockReset().mockResolvedValue({ code: 200, data: [] })
  storage = memoryStorage()
  vi.stubGlobal('localStorage', storage)
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
})

describe('AuthPanel 表单已删除（登录只走真实画面）', () => {
  it('adapter 模式只渲染进度与说明，不再有账号密码输入框', async () => {
    const wrapper = mountPanel()
    await flushPromises()

    // 进度条还在（多步登录的进度仍然是信息）
    expect(wrapper.find('[data-test="step-progress"]').text()).toContain('步骤 1/2')
    // 2026-12-10 起：不再渲染任何表单控件
    expect(wrapper.find('[data-test="auth-form"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="field-password"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="field-email"]').exists()).toBe(false)
    expect(wrapper.find('input[type="password"]').exists()).toBe(false)
    // 面板仍然给出"怎么才能登录"的入口：重新探测真实页面（探测成功后切到真实画面）
    expect(wrapper.text()).toContain('重新探测真实页面')
  })

  it('自由 URL（handoff）模式：两个按钮 + 不弹账号密码框', async () => {
    const wrapper = mountPanel({ handoff: HANDOFF })
    await flushPromises()

    const hint = wrapper.find('[data-test="real-screen-hint"]')
    expect(hint.exists()).toBe(true)
    expect(hint.text()).toContain('真实画面')
    expect(wrapper.find('[data-test="open-real-screen"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="capture-cookies"]').exists()).toBe(true)
    // 旧表单的所有痕迹都必须消失
    expect(wrapper.find('[data-test="auth-form"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-test^="field-"]').length).toBe(0)
    expect(wrapper.findAll('input').length).toBe(0)
  })

  it('不会自己提交：挂载后没有任何 submit/answer 调用', async () => {
    mountPanel({ handoff: HANDOFF })
    await flushPromises()

    expect(handoffAnswerMock).not.toHaveBeenCalled()
    expect(submitMock).not.toHaveBeenCalled()
    expect(handoffFinishMock).not.toHaveBeenCalled()
  })
})

describe('AuthPanel 多步登录（2A/T3：提交后自动进入第二步）', () => {
  // 第一步：分析器给出账号 + 密码（analyzed fields 才会渲染表单）
  const STEP1 = {
    ...HANDOFF,
    fields: [
      { key: 'username', label: '邮箱', selector: '#email', type: 'text', required: true },
      { key: 'password', label: '密码', selector: '#password', type: 'password', required: true }
    ],
    captcha: { kind: 'none' },
    step: 1
  }

  it('分析器给出字段时才渲染表单（纯 roles 兜底不渲染）', async () => {
    const withFields = mountPanel({ handoff: STEP1 })
    await flushPromises()
    expect(withFields.find('[data-test="handoff-form"]').exists()).toBe(true)
    expect(withFields.find('[data-test="field-username"]').exists()).toBe(true)
    expect(withFields.find('[data-test="field-password"]').exists()).toBe(true)
    expect(withFields.text()).toContain('第 1 步')
    withFields.unmount()

    const rolesOnly = mountPanel({ handoff: HANDOFF })
    await flushPromises()
    expect(rolesOnly.find('[data-test="handoff-form"]').exists()).toBe(false)
  })

  it('提交第一步 → answer 返回 step_advanced → 面板自动出现第二步字段且保留已填值', async () => {
    handoffAnswerMock.mockResolvedValue({
      code: 200,
      data: {
        ok: true,
        outcome: 'still_login',
        step: 2,
        step_advanced: true,
        site_message: { kind: 'unknown', text: '第一步通过，请继续完成验证码/安全问题/邀请码' },
        fields: [
          { key: 'email_code', label: '邮箱验证码', selector: '#email_code', type: 'text', required: true },
          { key: 'captcha', label: '图形验证码', selector: '#captchaCode', type: 'captcha', required: true },
          { key: 'question', label: '安全问题', selector: '#question', type: 'select', required: true,
            options: ['母亲的名字', '第一所学校'] },
          { key: 'invite', label: '邀请码', selector: '#invite', type: 'text', required: true }
        ],
        captcha: { kind: 'image', imgs: [], input_selector: '#captchaCode' }
      }
    })
    handoffCaptchaMock.mockResolvedValue({ code: 200, data: { ok: true, image: 'data:image/png;base64,AAA', source: 'api-json' } })

    const wrapper = mountPanel({ handoff: STEP1 })
    await flushPromises()
    // 填第一步
    const username = wrapper.find('[data-test="field-username"] input')
    const password = wrapper.find('[data-test="field-password"] input')
    await username.setValue('lab@aias.local')
    await password.setValue('Lab@12345')

    await wrapper.find('[data-test="handoff-submit"]').trigger('submit')
    await flushPromises()

    // ① 自动进入第二步：字段是第二步的（email_code / captchaCode / question / invite）
    expect(handoffAnswerMock).toHaveBeenCalledTimes(1)
    const [, body] = handoffAnswerMock.mock.calls[0]
    expect(body.fields.username).toMatchObject({ value: 'lab@aias.local', selector: '#email' })
    expect(body.fields.password).toMatchObject({ value: 'Lab@12345', selector: '#password' })
    expect(wrapper.find('[data-test="field-email_code"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="field-captchaCode"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="field-question"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="field-password"]').exists()).toBe(false)
    // ② 第二步的验证码图自动加载（复用 grab，不再 reload 页面）
    expect(handoffCaptchaMock).toHaveBeenCalled()
    expect(handoffCaptchaMock.mock.calls.at(-1)[1]).toMatchObject({ reload: false })
    expect(wrapper.find('[data-test="captcha-image"]').exists()).toBe(true)
    // ③ 面板没卸载，站点原文可见
    expect(wrapper.text()).toContain('第一步通过')
    expect(wrapper.find('[data-test="handoff-form"]').exists()).toBe(true)
  })

  it('错码提交（无 step_advanced）→ 面板保留、显示站点原文、不重复刷新', async () => {
    handoffAnswerMock.mockResolvedValue({
      code: 200,
      data: {
        ok: true,
        outcome: 'still_login',
        step: 1,
        step_advanced: false,
        site_message: { kind: 'failed', text: '图形验证码错误或已失效，请刷新后重试' }
      }
    })
    const wrapper = mountPanel({ handoff: STEP1 })
    await flushPromises()
    await wrapper.find('[data-test="field-username"] input').setValue('lab@aias.local')
    await wrapper.find('[data-test="field-password"] input').setValue('bad')
    await wrapper.find('[data-test="handoff-submit"]').trigger('submit')
    await flushPromises()

    expect(wrapper.find('[data-test="handoff-form"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('图形验证码错误')
    expect(handoffRefreshMock).not.toHaveBeenCalled()
  })
})

describe('AuthPanel 画面登录完成（finish）', () => {
  it('点「我已在画面里登录完成」调用 finish 并回显 cookie 数量', async () => {
    handoffFinishMock.mockResolvedValue({
      code: 200,
      data: {
        ok: true,
        stored: true,
        resumed: true,
        cookie_count: 2,
        cookie_names: ['SESSION', 'LAB_CAPTCHA_ID']
      }
    })
    const wrapper = mountPanel({ handoff: HANDOFF })
    await flushPromises()

    await wrapper.find('[data-test="capture-cookies"]').trigger('click')
    await flushPromises()

    expect(handoffFinishMock).toHaveBeenCalledTimes(1)
    const [taskArg, bodyArg] = handoffFinishMock.mock.calls[0]
    expect(taskArg).toBe('t1')
    expect(bodyArg).toMatchObject({ url: HANDOFF.url, resume: true })

    const text = wrapper.find('[data-test="auth-status"]').text()
    expect(text).toContain('2 个 cookie')
    expect(text).toContain('running')
    // 成功路径必须通知父组件刷新任务状态（任务已回到 running）
    expect(wrapper.emitted('refresh')).toBeTruthy()
  })

  it('抓不到 cookie 时给出可读原因，且不假装成功', async () => {
    handoffFinishMock.mockResolvedValue({
      code: 200,
      data: { ok: true, stored: false, resumed: false, cookie_count: 0, reason: '画面里没有可用 cookie' }
    })
    const wrapper = mountPanel({ handoff: HANDOFF })
    await flushPromises()

    await wrapper.find('[data-test="capture-cookies"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-test="auth-error"]').text()).toContain('没有 cookie')
    expect(wrapper.emitted('refresh')).toBeFalsy()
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

  // N-36 后半：跨任务枚举出来的 label 必须能在面板里被复用（否则接口白做）
  it('跨任务 label 出现在会话面板并可被复用（N-36）', async () => {
    screensMock.mockResolvedValue({
      code: 200,
      data: [{ task_id: 'other-task', label: 'alice', usable: true }]
    })
    const wrapper = mountPanel({ handoff: HANDOFF, state: 'waiting_login' })
    await flushPromises()

    expect(screensMock).toHaveBeenCalledWith({ limit: 50 })
    const block = wrapper.find('[data-test="session-remote"]')
    expect(block.exists()).toBe(true)
    // el-option 的文本在 popper 里懒渲染，这里直接看 select 的选项数据
    const select = wrapper.findComponent({ name: 'ElSelect' })
    expect(JSON.stringify(select.props('placeholder') || '')).toContain('label')

    // 复用 -> 多出一个登录位（session-row 数量 +1）
    const before = wrapper.findAll('[data-test="session-row"]').length
    wrapper.findComponent({ name: 'ElSelect' }).vm.$emit('change', 'alice')
    await flushPromises()
    expect(wrapper.findAll('[data-test="session-row"]').length).toBe(before + 1)
  })
})
