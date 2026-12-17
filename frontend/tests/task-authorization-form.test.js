import { mount, flushPromises } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ElementPlus from 'element-plus'
import TasksView from '@/views/TasksView.vue'
import {
  authorizationFormFromTask,
  buildAuthorizationPayload,
  emptyAuthorizationForm,
  splitHostList
} from '@/utils/taskAuthorization'

const { listTasksMock, createTaskMock, pushMock } = vi.hoisted(() => ({
  listTasksMock: vi.fn(),
  createTaskMock: vi.fn(),
  pushMock: vi.fn()
}))

vi.mock('vue-router', () => ({
  useRoute: () => ({ query: {}, params: {} }),
  useRouter: () => ({ push: pushMock })
}))

vi.mock('@/api/tasks', () => ({
  listTasks: (...args) => listTasksMock(...args),
  createTask: (...args) => createTaskMock(...args)
}))

function setNative(selector, value) {
  const el = document.querySelector(selector)
  if (!el) throw new Error(`missing element ${selector}`)
  el.value = value
  el.dispatchEvent(new Event('input', { bubbles: true }))
  el.dispatchEvent(new Event('change', { bubbles: true }))
}

beforeEach(() => {
  listTasksMock.mockReset()
  createTaskMock.mockReset()
  pushMock.mockReset()
  document.body.innerHTML = ''
  listTasksMock.mockResolvedValue({ code: 200, data: { items: [], total: 0, page: 1, size: 20 } })
  createTaskMock.mockResolvedValue({ code: 200, data: { taskId: 't-auth' } })
})

describe('authorization form fields', () => {
  it('normalizes explicit whitelist/hosts and round-trips task authorization fields', () => {
    expect(splitHostList('www.example.com, *.example.com\napi.example.com')).toEqual([
      'www.example.com', '*.example.com', 'api.example.com'
    ])
    const payload = buildAuthorizationPayload({
      ...emptyAuthorizationForm(),
      authorizationRef: 'SRC-001',
      engagementId: '42',
      allowHosts: 'www.example.com, api.example.com',
      excludeHosts: 'pay.example.com',
      authorizer: 'Example SRC',
      authorizerContact: 'security@example.com',
      authorizationUrl: 'https://src.example.com/project/1',
      authorizationWindowStart: '2026-12-16T09:00',
      authorizationWindowEnd: '2026-12-16T18:00',
      authorizationNotes: '仅只读验证，禁止 SQL 注入'
    })
    expect(payload).toEqual({
      authorizationRef: 'SRC-001',
      engagementId: 42,
      scope: {
        allow_hosts: ['www.example.com', 'api.example.com'],
        exclude_hosts: ['pay.example.com'],
        authorizer: 'Example SRC',
        authorizer_contact: 'security@example.com',
        authorization_url: 'https://src.example.com/project/1',
        authorization_notes: '仅只读验证，禁止 SQL 注入',
        authorization_window_start: '2026-12-16T09:00',
        authorization_window_end: '2026-12-16T18:00'
      }
    })
    const form = authorizationFormFromTask({
      authorizationRef: 'SRC-001',
      engagementId: 42,
      scope: payload.scope
    })
    expect(form.allowHosts).toBe('www.example.com, api.example.com')
    expect(form.engagementId).toBe('42')
    expect(form.authorizationNotes).toContain('禁止 SQL 注入')
  })

  it('shows real authorization inputs in the task create dialog and submits them with the task', async () => {
    const wrapper = mount(TasksView, {
      global: { plugins: [ElementPlus] },
      attachTo: document.body
    })
    await flushPromises()
    await wrapper.find('[data-test="task-create-open"]').trigger('click')
    await flushPromises()

    expect(document.querySelector('[data-test="authorization-fields"]')).toBeTruthy()
    expect(document.querySelector('[data-test="auth-ref-input"]')).toBeTruthy()
    expect(document.querySelector('[data-test="auth-allow-hosts-input"]')).toBeTruthy()
    expect(document.querySelector('[data-test="auth-engagement-input"]')).toBeTruthy()
    expect(document.querySelector('[data-test="auth-authorizer-input"]')).toBeTruthy()
    expect(document.querySelector('[data-test="auth-window-start-input"]')).toBeTruthy()
    expect(document.querySelector('[data-test="auth-notes-input"]')).toBeTruthy()

    setNative('[data-test="auth-ref-input"]', 'SRC-2026-77')
    setNative('[data-test="auth-engagement-input"]', '19')
    setNative('[data-test="auth-allow-hosts-input"]', 'www.example.com, api.example.com')
    setNative('[data-test="auth-authorizer-input"]', 'Example SRC')
    setNative('[data-test="auth-notes-input"]', '仅只读')

    const targetInput = [...document.querySelectorAll('.el-dialog input')]
      .find((input) => input.placeholder?.includes('https://example.com'))
    expect(targetInput).toBeTruthy()
    targetInput.value = 'https://www.example.com/'
    targetInput.dispatchEvent(new Event('input', { bubbles: true }))
    const hintArea = [...document.querySelectorAll('.el-dialog textarea')]
      .find((input) => input.placeholder?.includes('描述要验证什么'))
    expect(hintArea).toBeTruthy()
    hintArea.value = '检查登录页只读响应'
    hintArea.dispatchEvent(new Event('input', { bubbles: true }))
    await flushPromises()

    document.querySelector('[data-test="task-create-submit"]').click()
    await flushPromises()
    await flushPromises()

    expect(createTaskMock).toHaveBeenCalledTimes(1)
    expect(createTaskMock).toHaveBeenCalledWith(expect.objectContaining({
      target: 'https://www.example.com/',
      hint: '检查登录页只读响应',
      authorizationRef: 'SRC-2026-77',
      engagementId: 19,
      scope: expect.objectContaining({
        allow_hosts: ['www.example.com', 'api.example.com'],
        authorizer: 'Example SRC',
        authorization_notes: '仅只读'
      })
    }))
    wrapper.unmount()
  })

  it('blocks task creation when authorization reference or explicit host whitelist is missing', async () => {
    const wrapper = mount(TasksView, {
      global: { plugins: [ElementPlus] },
      attachTo: document.body
    })
    await flushPromises()
    await wrapper.find('[data-test="task-create-open"]').trigger('click')
    await flushPromises()
    const targetInput = [...document.querySelectorAll('.el-dialog input')]
      .find((input) => input.placeholder?.includes('https://example.com'))
    targetInput.value = 'https://www.example.com/'
    targetInput.dispatchEvent(new Event('input', { bubbles: true }))
    await flushPromises()
    document.querySelector('[data-test="task-create-submit"]').click()
    await flushPromises()
    await flushPromises()
    expect(createTaskMock).not.toHaveBeenCalled()
    expect(document.body.textContent).toContain('请填写授权凭证引用')
    wrapper.unmount()
  })
})
