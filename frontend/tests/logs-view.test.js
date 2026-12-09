import { mount, flushPromises } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ElementPlus from 'element-plus'
import LogsView from '@/views/LogsView.vue'

const { api, pushMock } = vi.hoisted(() => ({
  api: { list: vi.fn(), detail: vi.fn() },
  pushMock: vi.fn()
}))

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: pushMock })
}))

vi.mock('@/api/admin', () => ({
  listLogs: (...args) => api.list(...args),
  getLogDetail: (...args) => api.detail(...args)
}))

function mountLogs() {
  return mount(LogsView, { global: { plugins: [ElementPlus] }, attachTo: document.body })
}

beforeEach(() => {
  api.list.mockReset()
  api.detail.mockReset()
  pushMock.mockReset()
})

describe('LogsView 操作日志', () => {
  it('renders log rows with user, ip, action and result', async () => {
    api.list.mockResolvedValue({
      code: 200,
      data: {
        records: [
          {
            id: 1,
            username: 'admin',
            ip: '10.0.0.7',
            method: 'POST',
            path: '/api/scan-tasks',
            operation: '创建扫描任务',
            result: '{"code":200}',
            params: '[]',
            createTime: '2026-12-09T10:00:00'
          }
        ],
        total: 1
      }
    })

    const wrapper = mountLogs()
    await flushPromises()

    const text = wrapper.text()
    expect(text).toContain('admin')
    expect(text).toContain('10.0.0.7')
    expect(text).toContain('创建扫描任务')
    expect(text).toContain('成功')
    expect(api.list).toHaveBeenCalledTimes(1)

    wrapper.unmount()
  })

  it('shows the empty state when there is no log', async () => {
    api.list.mockResolvedValue({ code: 200, data: { records: [], total: 0 } })

    const wrapper = mountLogs()
    await flushPromises()

    const empty = wrapper.find('[data-test="log-empty"]')
    expect(empty.exists()).toBe(true)
    expect(empty.text()).toContain('还没有操作日志')

    wrapper.unmount()
  })
})
