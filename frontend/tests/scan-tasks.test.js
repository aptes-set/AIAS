import { mount, flushPromises } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ElementPlus from 'element-plus'
import ScanTasksView from '@/views/ScanTasksView.vue'

const { api, pushMock } = vi.hoisted(() => ({
  api: { list: vi.fn() },
  pushMock: vi.fn()
}))

vi.mock('@/router', () => ({ default: { push: vi.fn(), replace: vi.fn() } }))

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: pushMock })
}))

vi.mock('@/api/scan', async (importOriginal) => {
  const actual = await importOriginal()
  return { ...actual, listScanTasks: (...args) => api.list(...args) }
})

function mountList() {
  return mount(ScanTasksView, {
    global: { plugins: [ElementPlus], mocks: { $router: { push: pushMock } } }
  })
}

beforeEach(() => {
  api.list.mockReset()
  pushMock.mockReset()
})

describe('ScanTasksView 扫描任务列表', () => {
  it('renders task rows with type, status, progress and failure reason', async () => {
    api.list.mockResolvedValue({
      code: 200,
      data: {
        records: [
          {
            id: 11,
            taskName: '门户安全头核查',
            target: 'https://portal.test',
            scanType: 'http_header',
            status: 'FAILED',
            progress: 40,
            errorMsg: '引擎心跳丢失',
            createTime: '2026-12-09T10:00:00'
          }
        ],
        total: 1
      }
    })

    const wrapper = mountList()
    await flushPromises()

    const text = wrapper.text()
    expect(text).toContain('门户安全头核查')
    expect(text).toContain('HTTP 安全头检测')
    expect(text).toContain('失败')
    expect(wrapper.find('[data-test="scan-error-msg"]').text()).toContain('引擎心跳丢失')
    expect(api.list).toHaveBeenCalledWith(
      { pageNum: 1, pageSize: 20, status: undefined, keyword: undefined },
      {}
    )

    wrapper.unmount()
  })

  it('shows the empty state with a create entry', async () => {
    api.list.mockResolvedValue({ code: 200, data: { records: [], total: 0 } })

    const wrapper = mountList()
    await flushPromises()

    const empty = wrapper.find('[data-test="scan-empty"]')
    expect(empty.exists()).toBe(true)
    expect(empty.text()).toContain('还没有扫描任务')
    await wrapper.find('[data-test="new-scan"]').trigger('click')
    expect(pushMock).toHaveBeenCalledWith('/scans/new')

    wrapper.unmount()
  })
})
