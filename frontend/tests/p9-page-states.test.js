import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ElementPlus from 'element-plus'
import { createPinia } from 'pinia'

/** happy-dom + Node 22 webstorage 的 localStorage 不保证带 getItem，这里用内存实现。 */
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

const { tasksApi, authApi, requestMock, pushMock } = vi.hoisted(() => ({
  tasksApi: { listTasks: vi.fn(), getTaskEvents: vi.fn() },
  authApi: { listAuthAdapters: vi.fn(), createAuthChallenge: vi.fn(), sendAuthCode: vi.fn(), submitAuth: vi.fn() },
  requestMock: { get: vi.fn(), post: vi.fn(), put: vi.fn() },
  pushMock: vi.fn()
}))

vi.mock('vue-router', () => ({
  useRoute: () => ({ params: {}, query: {} }),
  useRouter: () => ({ push: pushMock })
}))

vi.mock('@/utils/request', () => ({ default: requestMock }))

vi.mock('@/api/tasks', async (importOriginal) => {
  const actual = await importOriginal()
  return {
    ...actual,
    listTasks: (...args) => tasksApi.listTasks(...args),
    getTaskEvents: (...args) => tasksApi.getTaskEvents(...args)
  }
})

vi.mock('@/api/auth', async (importOriginal) => {
  const actual = await importOriginal()
  return {
    ...actual,
    listAuthAdapters: (...args) => authApi.listAuthAdapters(...args),
    createAuthChallenge: (...args) => authApi.createAuthChallenge(...args)
  }
})

import AiScanView from '@/views/AiScanView.vue'
import AccountView from '@/views/AccountView.vue'
import AuthLabView from '@/views/AuthLabView.vue'

function mountView(component) {
  return mount(component, {
    global: { plugins: [ElementPlus, createPinia()] },
    attachTo: document.body
  })
}

function clickButton(wrapper, label) {
  const button = wrapper.findAll('button').find((item) => item.text().includes(label))
  return button ? button.trigger('click') : null
}

beforeEach(() => {
  Object.values(tasksApi).forEach((mock) => mock.mockReset())
  Object.values(authApi).forEach((mock) => mock.mockReset())
  Object.values(requestMock).forEach((mock) => mock.mockReset())
  pushMock.mockReset()
  vi.stubGlobal('localStorage', memoryStorage())
  document.body.innerHTML = ''
})

afterEach(() => {
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
})

describe('P9 页面三态（空/错/载）', () => {
  it('AI 扫描：载态先出骨架，空态给引导，错态给重试入口', async () => {
    let resolveList
    tasksApi.listTasks.mockImplementation(
      () => new Promise((resolve) => { resolveList = resolve })
    )

    const wrapper = mountView(AiScanView)
    await flushPromises()
    expect(wrapper.find('[data-test="ai-scan-loading"]').exists()).toBe(true)

    resolveList({ code: 200, data: { items: [], total: 0 } })
    await flushPromises()
    expect(wrapper.find('[data-test="ai-scan-loading"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="ai-scan-empty"]').exists()).toBe(true)

    tasksApi.listTasks.mockRejectedValue(new Error('扫描列表不可用'))
    await clickButton(wrapper, '刷新')
    await flushPromises()

    const errorBox = wrapper.find('[data-test="ai-scan-error"]')
    expect(errorBox.exists()).toBe(true)
    expect(errorBox.text()).toContain('扫描列表不可用')
    expect(errorBox.find('button').exists()).toBe(true)
    expect(wrapper.find('[data-test="ai-scan-empty"]').exists()).toBe(true)

    wrapper.unmount()
  })

  it('账户：载态出骨架，成功后显示资料', async () => {
    let resolveProfile
    requestMock.get.mockImplementation(() => new Promise((resolve) => { resolveProfile = resolve }))

    const wrapper = mountView(AccountView)
    await flushPromises()
    expect(wrapper.find('[data-test="account-loading"]').exists()).toBe(true)

    resolveProfile({ code: 200, data: { username: 'e2e_runner', status: 1 } })
    await flushPromises()
    expect(wrapper.find('[data-test="account-loading"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('e2e_runner')

    wrapper.unmount()
  })

  it('账户：错态出 inline-error 且可重试', async () => {
    requestMock.get.mockRejectedValueOnce(new Error('账户接口不可用'))
    requestMock.get.mockResolvedValue({ code: 200, data: { username: 'e2e_runner', status: 1 } })

    const wrapper = mountView(AccountView)
    await flushPromises()

    const errorBox = wrapper.find('[data-test="account-error"]')
    expect(errorBox.exists()).toBe(true)
    expect(errorBox.text()).toContain('账户接口不可用')

    await errorBox.find('button').trigger('click')
    await flushPromises()
    expect(requestMock.get).toHaveBeenCalledTimes(2)
    expect(wrapper.find('[data-test="account-error"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('e2e_runner')

    wrapper.unmount()
  })

  it('登录适配：Adapter 接口失败时出错误态与空态，而不是空白页', async () => {
    authApi.listAuthAdapters.mockRejectedValue(new Error('Adapter 服务不可用'))

    const wrapper = mountView(AuthLabView)
    await flushPromises()

    const errorBox = wrapper.find('[data-test="auth-lab-error"]')
    expect(errorBox.exists()).toBe(true)
    expect(errorBox.text()).toContain('Adapter 服务不可用')
    expect(wrapper.find('[data-test="auth-lab-empty"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="auth-lab-loading"]').exists()).toBe(false)

    wrapper.unmount()
  })
})
