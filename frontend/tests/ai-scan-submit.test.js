import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import ElementPlus from 'element-plus'

const { createTaskMock, listTasksMock, getTaskEventsMock, stopTaskMock, pushMock } = vi.hoisted(() => ({
  createTaskMock: vi.fn(),
  listTasksMock: vi.fn(),
  getTaskEventsMock: vi.fn(),
  stopTaskMock: vi.fn(),
  pushMock: vi.fn()
}))

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: pushMock })
}))

vi.mock('@/api/tasks', () => ({
  createTask: (...args) => createTaskMock(...args),
  listTasks: (...args) => listTasksMock(...args),
  getTaskEvents: (...args) => getTaskEventsMock(...args),
  stopTask: (...args) => stopTaskMock(...args),
  startLoginHandoff: vi.fn()
}))

import AiScanView from '@/views/AiScanView.vue'

function setNative(selector, value) {
  const el = document.querySelector(selector)
  if (!el) throw new Error(`missing element ${selector}`)
  el.value = value
  el.dispatchEvent(new Event('input', { bubbles: true }))
  el.dispatchEvent(new Event('change', { bubbles: true }))
}

async function fillValidForm() {
  setNative('input[placeholder="https://example.com"]', 'https://example.com')
  setNative('[data-test="auth-ref-input"]', 'SRC-2026-01')
  setNative('[data-test="auth-allow-hosts-input"]', 'example.com')
  await flushPromises()
}

async function clickStart(wrapper) {
  const button = wrapper.findAll('button').find((item) => item.text().includes('开始扫描'))
  expect(button).toBeTruthy()
  await button.trigger('click')
  await flushPromises()
  await flushPromises()
  await flushPromises()
}

function mountView() {
  return mount(AiScanView, {
    global: { plugins: [ElementPlus] },
    attachTo: document.body
  })
}

beforeEach(() => {
  document.body.innerHTML = ''
  createTaskMock.mockReset()
  listTasksMock.mockReset()
  getTaskEventsMock.mockReset()
  stopTaskMock.mockReset()
  pushMock.mockReset()
  listTasksMock.mockResolvedValue({ code: 200, data: { items: [], total: 0, page: 1, size: 50 } })
  getTaskEventsMock.mockResolvedValue({ code: 200, data: { events: [], nextSince: 0, total: 0 } })
})

afterEach(() => {
  document.body.innerHTML = ''
})

describe('AiScanView 提交结果', () => {
  it('成功后显示任务创建响应里的任务 id 与实际状态', async () => {
    createTaskMock.mockResolvedValue({
      code: 200,
      data: { taskId: 'task-real-1', state: 'created', target: 'https://example.com', mode: 'auto' }
    })

    const wrapper = mountView()
    await flushPromises()
    expect(wrapper.text()).not.toContain('已提交，等待执行')
    await fillValidForm()
    await clickStart(wrapper)

    expect(createTaskMock).toHaveBeenCalledTimes(1)
    const result = wrapper.find('[data-test="ai-scan-submit-result"]')
    expect(result.exists()).toBe(true)
    expect(wrapper.find('[data-test="ai-scan-created-id"]').text()).toBe('task-real-1')
    expect(wrapper.find('[data-test="ai-scan-created-state"]').text()).toBe('已创建')
    expect(wrapper.find('[data-test="ai-scan-submit-error"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('已提交，等待执行')
    // 页面内选中的也是刚创建的真实任务，而不是写死的 planning 占位对象。
    expect(wrapper.text()).toContain('task-real-1')

    wrapper.unmount()
  })

  it('提交失败时显示后端返回的真实错误，不显示成功或固定状态', async () => {
    createTaskMock.mockRejectedValue(new Error('授权白名单未覆盖目标主机'))

    const wrapper = mountView()
    await flushPromises()
    await fillValidForm()
    await clickStart(wrapper)

    const error = wrapper.find('[data-test="ai-scan-submit-error"]')
    expect(error.exists()).toBe(true)
    expect(error.text()).toContain('授权白名单未覆盖目标主机')
    expect(wrapper.find('[data-test="ai-scan-submit-result"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('已提交，等待执行')

    wrapper.unmount()
  })

  it('创建响应缺少 taskId 时显示明确错误而不是假装成功', async () => {
    createTaskMock.mockResolvedValue({ code: 200, data: {} })

    const wrapper = mountView()
    await flushPromises()
    await fillValidForm()
    await clickStart(wrapper)

    const error = wrapper.find('[data-test="ai-scan-submit-error"]')
    expect(error.exists()).toBe(true)
    expect(error.text()).toContain('任务创建响应缺少 taskId')
    expect(wrapper.find('[data-test="ai-scan-submit-result"]').exists()).toBe(false)

    wrapper.unmount()
  })
})
