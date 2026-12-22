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

  it('classifies results from explicit status/error fields and never treats an empty result as success', async () => {
    api.list.mockResolvedValue({
      code: 200,
      data: {
        records: [
          { id: 1, username: 'a', path: '/a', result: '异常说明只是正文内容', status: 'SUCCESS' },
          { id: 2, username: 'b', path: '/b', result: '{"code":200}', status: 'FAILED' },
          { id: 3, username: 'c', path: '/c', result: '' },
          { id: 4, username: 'd', path: '/d', result: null },
          { id: 5, username: 'e', path: '/e', result: '{"code":50000}' },
          { id: 6, username: 'f', path: '/f', result: '{"success":false,"error":"写入失败"}' },
          { id: 7, username: 'g', path: '/g', result: '{"code":200}' },
          { id: 8, username: 'h', path: '/h', result: 'ok', errorMsg: '超时' },
          { id: 9, username: 'i', path: '/i', result: '普通说明文本' }
        ],
        total: 9
      }
    })

    const wrapper = mountLogs()
    await flushPromises()

    const labels = wrapper.findAll('[data-test="log-result-state"]').map((node) => node.text())
    expect(labels).toEqual(['成功', '失败', '未知', '未知', '失败', '失败', '成功', '失败', '未知'])
    wrapper.unmount()
  })

  it('shows an explicit error with retry and no empty state when logs fail to load', async () => {
    api.list.mockRejectedValueOnce(new Error('日志服务不可用'))
    const wrapper = mountLogs()
    await flushPromises()

    const error = wrapper.find('[data-test="log-error"]')
    expect(error.exists()).toBe(true)
    expect(error.text()).toContain('日志服务不可用')
    expect(wrapper.find('[data-test="log-empty"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('还没有操作日志')
    expect(wrapper.find('[data-test="log-count"]').text()).toBe('—')

    api.list.mockResolvedValueOnce({
      code: 200,
      data: { records: [{ id: 1, username: 'admin', result: '{"code":200}', path: '/x' }], total: 1 }
    })
    await error.find('button').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="log-error"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('admin')
    wrapper.unmount()
  })
})
