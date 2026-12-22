import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import ElementPlus, { ElMessage } from 'element-plus'
import pkg from '../package.json'

const {
  getMock,
  postMock,
  saveSessionMock,
  setUserMock,
  pushMock,
  successMock,
  warningMock,
  errorMock
} = vi.hoisted(() => ({
  getMock: vi.fn(),
  postMock: vi.fn(),
  saveSessionMock: vi.fn(),
  setUserMock: vi.fn(),
  pushMock: vi.fn(),
  successMock: vi.fn(),
  warningMock: vi.fn(),
  errorMock: vi.fn()
}))

vi.mock('@/router', () => ({
  default: { push: (...args) => pushMock(...args) }
}))

vi.mock('@/utils/request', () => ({
  default: {
    get: (...args) => getMock(...args),
    post: (...args) => postMock(...args)
  }
}))

vi.mock('@/utils/auth', () => ({
  saveSession: (...args) => saveSessionMock(...args)
}))

vi.mock('@/store/user', () => ({
  useUserStore: () => ({ setUser: (...args) => setUserMock(...args) })
}))

import LoginView from '@/views/LoginView.vue'

const CAPTCHA_IMAGE = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=='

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

function mountLogin() {
  return mount(LoginView, {
    global: {
      plugins: [ElementPlus],
      stubs: {
        RouterLink: { template: '<a><slot /></a>' }
      }
    },
    attachTo: document.body
  })
}

async function setInput(wrapper, testId, value) {
  // Element Plus 的 el-input 把透传属性落在内层原生 input 上。
  const input = wrapper.find(`[data-test="${testId}"]`)
  expect(input.exists()).toBe(true)
  expect(input.element.tagName.toLowerCase()).toBe('input')
  await input.setValue(value)
}

async function fillCredentials(wrapper) {
  await setInput(wrapper, 'login-username', 'alice')
  await setInput(wrapper, 'login-password', 'S3cret!pass')
  await setInput(wrapper, 'login-captcha', '8x2k')
  await flushPromises()
}

async function clickSubmit(wrapper) {
  const button = wrapper.find('[data-test="login-submit"]')
  expect(button.exists()).toBe(true)
  await button.trigger('click')
  await flushPromises()
  await flushPromises()
}

beforeEach(() => {
  document.body.innerHTML = ''
  vi.stubGlobal('localStorage', memoryStorage())
  vi.stubGlobal('sessionStorage', memoryStorage())
  getMock.mockReset()
  postMock.mockReset()
  saveSessionMock.mockReset()
  setUserMock.mockReset()
  pushMock.mockReset()
  successMock.mockReset()
  warningMock.mockReset()
  errorMock.mockReset()
  vi.spyOn(ElMessage, 'success').mockImplementation((...args) => successMock(...args))
  vi.spyOn(ElMessage, 'warning').mockImplementation((...args) => warningMock(...args))
  vi.spyOn(ElMessage, 'error').mockImplementation((...args) => errorMock(...args))

  getMock.mockImplementation((url) => {
    if (url === '/captcha') {
      return Promise.resolve({ captchaId: 'cap-001', image: CAPTCHA_IMAGE })
    }
    if (url === '/user/permissions') {
      return Promise.resolve({ code: 200, data: ['task:view'] })
    }
    return Promise.reject(new Error(`unexpected GET ${url}`))
  })
})

afterEach(() => {
  document.body.innerHTML = ''
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe('LoginView 身份校验大屏', () => {
  it('渲染 AIAS 字标、原创龙首 SVG 与身份校验面板，并在挂载时加载验证码', async () => {
    const wrapper = mountLogin()
    await flushPromises()

    expect(getMock).toHaveBeenCalledWith('/captcha')
    expect(wrapper.find('[data-test="login-page"]').exists()).toBe(true)

    const panel = wrapper.find('[data-test="identity-panel"]')
    expect(panel.exists()).toBe(true)
    expect(panel.text()).toContain('身份校验')
    expect(panel.text()).toContain('IDENTITY VERIFICATION')
    expect(panel.text()).toContain('SECURE CHANNEL')
    expect(panel.text()).toContain('记住我（7 天）')
    expect(panel.text()).toContain('返回首页')
    expect(wrapper.text()).toContain('AIAS')

    const dragon = wrapper.find('[data-test="dragon-mark"]')
    expect(dragon.exists()).toBe(true)
    expect(dragon.element.tagName.toLowerCase()).toBe('svg')
    // 高度符号化的单色龙首徽标：并集块面（双角/头骨/下颌/利齿）+ 负形眼窝 + 蓝眼睛
    expect(dragon.find('mask').exists()).toBe(true)
    expect(dragon.find('.dragon-silhouette').exists()).toBe(true)
    expect(dragon.find('.dragon-silhouette').attributes('fill')).toBe('currentColor')
    expect(dragon.findAll('path').length).toBeGreaterThanOrEqual(8)
    expect(dragon.findAll('linearGradient').length).toBe(0)
    expect(dragon.findAll('radialGradient').length).toBe(0)
    expect(dragon.find('.dragon-horn--main').exists()).toBe(true)
    expect(dragon.find('.dragon-horn--rear').exists()).toBe(true)
    expect(dragon.find('.dragon-jaw').exists()).toBe(true)
    expect(dragon.find('.dragon-tooth').exists()).toBe(true)
    expect(dragon.find('.dragon-eye-cut').exists()).toBe(true)
    expect(dragon.find('.dragon-eye').exists()).toBe(true)
    expect(dragon.find('.dragon-eye-iris').exists()).toBe(true)
    expect(dragon.find('.dragon-eye-iris').classes()).toContain('dragon-eye-iris')
    expect(dragon.find('.dragon-eye-halo').attributes('fill')).toBe('var(--blue)')

    // Apple 式舞台：细线轨道、字标下方蓝色进度条
    expect(wrapper.find('.emblem-orbit').exists()).toBe(true)
    expect(wrapper.find('.wordmark-progress').exists()).toBe(true)
    expect(wrapper.find('.wordmark-progress__bar').exists()).toBe(true)

    // 表单四件套：用户名、密码、验证码（图片 + 输入）、remember、提交按钮
    const usernameInput = wrapper.find('[data-test="login-username"]')
    expect(usernameInput.exists()).toBe(true)
    expect(usernameInput.element.tagName.toLowerCase()).toBe('input')
    expect(usernameInput.attributes('autocomplete')).toBe('username')
    expect(wrapper.find('[data-test="login-password"]').attributes('type')).toBe('password')
    expect(wrapper.find('[data-test="login-password"]').attributes('autocomplete')).toBe('current-password')
    expect(wrapper.find('[data-test="login-captcha"]').element.tagName.toLowerCase()).toBe('input')
    expect(wrapper.find('[data-test="login-remember"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="login-submit"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="login-submit"]').text()).toContain('登录')

    const captcha = wrapper.find('[data-test="login-captcha-image"]')
    expect(captcha.exists()).toBe(true)
    expect(captcha.attributes('alt')).toBe('验证码')
    expect(captcha.attributes('src')).toBe(`data:image/png;base64,${CAPTCHA_IMAGE}`)

    // 装饰状态：真实本地时钟格式，版本取自 package.json
    expect(wrapper.find('[data-test="login-channel"]').text()).toContain('SECURE CHANNEL')
    expect(wrapper.find('[data-test="login-clock"]').text()).toMatch(/^\d{2}:\d{2}:\d{2}$/)
    expect(wrapper.find('[data-test="login-version"]').text()).toContain(`v${pkg.version}`)
    expect(wrapper.html()).not.toContain('· 8.0')

    // 点击验证码刷新会重新请求 /captcha
    getMock.mockClear()
    await wrapper.find('.auth-captcha__btn').trigger('click')
    await flushPromises()
    expect(getMock).toHaveBeenCalledWith('/captcha')

    wrapper.unmount()
  })

  it('真实提交 /auth/login：携带表单、验证码与 remember，成功后保存会话并进入工作台', async () => {
    postMock.mockResolvedValue({
      code: 200,
      data: {
        accessToken: 'acc-1',
        refreshToken: 'ref-1',
        username: 'alice',
        mustChangePassword: false
      }
    })

    const wrapper = mountLogin()
    await flushPromises()
    await fillCredentials(wrapper)
    await clickSubmit(wrapper)

    expect(postMock).toHaveBeenCalledTimes(1)
    const [url, payload] = postMock.mock.calls[0]
    expect(url).toBe('/auth/login')
    expect(payload).toMatchObject({
      username: 'alice',
      password: 'S3cret!pass',
      captchaCode: '8x2k',
      captchaId: 'cap-001',
      remember: true
    })

    expect(saveSessionMock).toHaveBeenCalledTimes(1)
    expect(saveSessionMock).toHaveBeenCalledWith(
      { accessToken: 'acc-1', refreshToken: 'ref-1', username: 'alice' },
      true
    )
    expect(getMock).toHaveBeenCalledWith('/user/permissions')
    expect(setUserMock).toHaveBeenCalledWith({ username: 'alice', permissions: ['task:view'] })
    expect(sessionStorage.getItem('must_change_password')).toBe('0')
    expect(successMock).toHaveBeenCalledWith('登录成功')
    expect(pushMock).toHaveBeenCalledWith('/')
    expect(wrapper.find('[data-test="login-error"]').exists()).toBe(false)

    wrapper.unmount()
  })

  it('mustChangePassword 时写入标记、提示改密并跳转账户设置', async () => {
    postMock.mockResolvedValue({
      code: 200,
      data: {
        accessToken: 'acc-2',
        refreshToken: 'ref-2',
        username: 'bob',
        mustChangePassword: true
      }
    })

    const wrapper = mountLogin()
    await flushPromises()
    await fillCredentials(wrapper)
    await clickSubmit(wrapper)

    expect(saveSessionMock).toHaveBeenCalledTimes(1)
    expect(sessionStorage.getItem('must_change_password')).toBe('1')
    expect(warningMock).toHaveBeenCalledWith('请先修改密码')
    expect(successMock).not.toHaveBeenCalled()
    expect(pushMock).toHaveBeenCalledWith('/settings/account')

    wrapper.unmount()
  })

  it('loading 状态在请求返回前保持，返回后恢复并完成跳转', async () => {
    let resolveLogin
    postMock.mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveLogin = resolve
        })
    )

    const wrapper = mountLogin()
    await flushPromises()
    await fillCredentials(wrapper)
    await wrapper.find('[data-test="login-submit"]').trigger('click')
    await flushPromises()

    const button = wrapper.find('[data-test="login-submit"]')
    expect(postMock).toHaveBeenCalledTimes(1)
    expect(button.classes()).toContain('is-loading')
    expect(button.text()).toContain('校验中')

    resolveLogin({
      code: 200,
      data: { accessToken: 'acc-3', refreshToken: 'ref-3', username: 'alice', mustChangePassword: false }
    })
    await flushPromises()
    await flushPromises()

    expect(wrapper.find('[data-test="login-submit"]').classes()).not.toContain('is-loading')
    expect(wrapper.find('[data-test="login-submit"]').text()).toContain('登录')
    expect(pushMock).toHaveBeenCalledWith('/')

    wrapper.unmount()
  })

  it('登录失败展示后端真实错误、刷新验证码，不保存会话也不跳转', async () => {
    postMock.mockResolvedValue({ code: 401, message: '用户名或密码错误' })

    const wrapper = mountLogin()
    await flushPromises()
    await fillCredentials(wrapper)
    const captchaCalls = () => getMock.mock.calls.filter(([url]) => url === '/captcha').length
    const before = captchaCalls()
    await clickSubmit(wrapper)

    expect(postMock).toHaveBeenCalledTimes(1)
    expect(saveSessionMock).not.toHaveBeenCalled()
    expect(pushMock).not.toHaveBeenCalled()
    const alert = wrapper.find('[data-test="login-error"]')
    expect(alert.exists()).toBe(true)
    expect(alert.text()).toBe('用户名或密码错误')
    expect(errorMock).toHaveBeenCalledWith('用户名或密码错误')
    expect(captchaCalls()).toBe(before + 1)
    expect(wrapper.find('[data-test="login-submit"]').classes()).not.toContain('is-loading')

    wrapper.unmount()
  })

  it('请求异常时进入错误分支：展示异常信息并刷新验证码', async () => {
    postMock.mockRejectedValueOnce(new Error('网络连接异常，请检查网络'))

    const wrapper = mountLogin()
    await flushPromises()
    await fillCredentials(wrapper)
    const captchaCalls = () => getMock.mock.calls.filter(([url]) => url === '/captcha').length
    const before = captchaCalls()
    await clickSubmit(wrapper)

    expect(saveSessionMock).not.toHaveBeenCalled()
    expect(pushMock).not.toHaveBeenCalled()
    expect(wrapper.find('[data-test="login-error"]').text()).toBe('网络连接异常，请检查网络')
    expect(captchaCalls()).toBe(before + 1)

    wrapper.unmount()
  })

  it('登录页与龙首组件内置 prefers-reduced-motion 降级，且不引用第三方战队名称或商标文件名', () => {
    const login = readFileSync(resolve(process.cwd(), 'src/views/LoginView.vue'), 'utf8')
    const dragon = readFileSync(resolve(process.cwd(), 'src/components/AiasDragonMark.vue'), 'utf8')
    const welcome = readFileSync(resolve(process.cwd(), 'src/views/WelcomeView.vue'), 'utf8')

    expect(login).toContain('prefers-reduced-motion: reduce')
    expect(dragon).toContain('prefers-reduced-motion: reduce')
    expect(welcome).toContain('prefers-reduced-motion: reduce')

    for (const thirdParty of ['Team Spirit', 'team spirit', 'CS:GO', 'CSGO']) {
      expect(dragon).not.toContain(thirdParty)
      expect(login).not.toContain(thirdParty)
    }
  })

  it('视觉层只使用 apple.css tokens：无旧墨绿/翡翠/熔金配色、无 Impact、无渐变龙首', () => {
    const files = [
      'src/views/LoginView.vue',
      'src/views/WelcomeView.vue',
      'src/components/AiasDragonMark.vue'
    ].map((rel) => readFileSync(resolve(process.cwd(), rel), 'utf8'))

    for (const source of files) {
      expect(source).not.toMatch(/Impact|Haettenschweiler|Arial Black/i)
      expect(source).not.toMatch(/#2ee6a6|#0d845e|#21c98f|#7cf0c6|#e2c26f|#e4c477|#d4b25e|#0d845e/i)
      expect(source).not.toMatch(/emerald|翡翠|熔金|酸绿/i)
    }

    const [login, welcome, dragon] = files
    for (const token of ['var(--bg)', 'var(--surface)', 'var(--text)', 'var(--text-2)', 'var(--blue)', 'var(--line)']) {
      expect(login).toContain(token)
      expect(welcome).toContain(token)
    }
    expect(login).toContain('var(--font)')
    expect(login).toContain('var(--mono)')
    expect(login).toContain('backdrop-filter')
    expect(login).toContain('@supports not')
    expect(welcome).toContain('backdrop-filter')
    expect(welcome).toContain('@supports not')
    expect(dragon).toContain('fill="currentColor"')
    expect(dragon).toContain('var(--blue)')
    expect(login).not.toContain('scanline')
    expect(login).not.toContain('stage-particles')
    expect(welcome).not.toContain('min-height: 100vh;\n  display: flex;\n  flex-direction: column;\n  background: #')
  })
})
