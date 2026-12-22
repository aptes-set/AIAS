import { mount, flushPromises } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import WelcomeView from '@/views/WelcomeView.vue'
import pkg from '../package.json'

const { listTasksMock, tokenMock } = vi.hoisted(() => ({
  listTasksMock: vi.fn(),
  tokenMock: vi.fn()
}))

vi.mock('@/api/tasks', () => ({
  listTasks: (...args) => listTasksMock(...args)
}))

vi.mock('@/utils/auth', () => ({
  getAccessToken: (...args) => tokenMock(...args)
}))

function mountWelcome() {
  return mount(WelcomeView, {
    global: {
      stubs: {
        RouterLink: { template: '<a><slot /></a>' }
      }
    }
  })
}

beforeEach(() => {
  listTasksMock.mockReset()
  tokenMock.mockReset()
})

describe('WelcomeView 功能页', () => {
  it('shows real task entries and recent tasks from the API without promotional copy', async () => {
    tokenMock.mockReturnValue('token')
    listTasksMock.mockResolvedValue({
      code: 200,
      data: {
        items: [
          {
            taskId: 'task-001',
            target: 'https://target.test',
            state: 'done',
            mode: 'auto',
            updatedAt: '2026-12-17T10:00:00'
          }
        ],
        total: 1,
        page: 1,
        size: 5
      }
    })

    const wrapper = mountWelcome()
    await flushPromises()

    expect(listTasksMock).toHaveBeenCalledWith({ page: 1, size: 5 })
    const entry = wrapper.find('[data-test="welcome-entry"]')
    expect(entry.text()).toContain('开始扫描')
    expect(entry.text()).toContain('全部任务')
    const list = wrapper.find('[data-test="welcome-list"]')
    expect(list.exists()).toBe(true)
    expect(list.text()).toContain('https://target.test')
    expect(list.text()).toContain('已完成')

    const text = wrapper.text()
    for (const slogan of [
      '把安全工作整理成可以复现的任务',
      '概览不是指标墙',
      '只回答三个问题',
      '不把思考过程伪装成最终结论',
      '报告不是总结，是证据的排版',
      '按真人方式处理',
      '石墨层级，不使用纯黑霓虹'
    ]) {
      expect(text).not.toContain(slogan)
    }
    expect(wrapper.find('#flow').exists()).toBe(false)
    expect(wrapper.find('#capabilities').exists()).toBe(false)
    expect(wrapper.find('#boundaries').exists()).toBe(false)
    expect(wrapper.find('#deploy').exists()).toBe(false)

    const version = wrapper.find('[data-test="welcome-version"]')
    expect(version.exists()).toBe(true)
    expect(version.text()).toContain(pkg.version)
    expect(wrapper.html()).not.toMatch(/TODO/i)
    expect(wrapper.html()).not.toMatch(/lorem/i)
    wrapper.unmount()
  })

  it('asks for login instead of calling the task API without a session', async () => {
    tokenMock.mockReturnValue('')
    const wrapper = mountWelcome()
    await flushPromises()

    expect(listTasksMock).not.toHaveBeenCalled()
    expect(wrapper.find('[data-test="welcome-need-login"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="welcome-list"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="welcome-error"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('shows real empty state after a successful empty response', async () => {
    tokenMock.mockReturnValue('token')
    listTasksMock.mockResolvedValue({ code: 200, data: { items: [], total: 0, page: 1, size: 5 } })
    const wrapper = mountWelcome()
    await flushPromises()

    expect(wrapper.find('[data-test="welcome-empty"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="welcome-empty"]').text()).toContain('还没有任务')
    expect(wrapper.find('[data-test="welcome-error"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('shows an explicit error and retries instead of pretending there are no tasks', async () => {
    tokenMock.mockReturnValue('token')
    listTasksMock.mockRejectedValueOnce(new Error('任务服务不可用'))
    const wrapper = mountWelcome()
    await flushPromises()

    const error = wrapper.find('[data-test="welcome-error"]')
    expect(error.exists()).toBe(true)
    expect(error.text()).toContain('任务服务不可用')
    expect(wrapper.find('[data-test="welcome-empty"]').exists()).toBe(false)

    listTasksMock.mockResolvedValueOnce({
      code: 200,
      data: {
        items: [{ taskId: 'task-002', target: 'https://retry.test', state: 'running', mode: 'auto' }],
        total: 1,
        page: 1,
        size: 5
      }
    })
    await wrapper.find('[data-test="welcome-error"] button').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="welcome-error"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('https://retry.test')
    expect(wrapper.text()).toContain('运行中')
    wrapper.unmount()
  })

  it('shows the AIAS greeting, task entry and report CTA with the dragon brand mark', async () => {
    tokenMock.mockReturnValue('')
    const wrapper = mountWelcome()
    await flushPromises()

    const entry = wrapper.find('[data-test="welcome-entry"]')
    expect(entry.exists()).toBe(true)
    expect(entry.text()).toContain('欢迎使用')
    expect(entry.text()).toContain('AIAS')
    expect(entry.text()).toContain('任务入口')
    expect(entry.text()).toContain('开始扫描')
    expect(entry.text()).toContain('全部任务')
    expect(entry.text()).toContain('报告')
    expect(wrapper.find('[data-test="welcome-recent"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="welcome-need-login"]').exists()).toBe(true)

    const marks = wrapper.findAll('[data-test="dragon-mark"]')
    expect(marks.length).toBeGreaterThanOrEqual(1)
    expect(marks[0].element.tagName.toLowerCase()).toBe('svg')
    expect(wrapper.html()).not.toMatch(/TODO/i)
    expect(wrapper.html()).not.toMatch(/lorem/i)
    wrapper.unmount()
  })
})
