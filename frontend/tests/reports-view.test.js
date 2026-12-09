import { mount, flushPromises } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ElementPlus from 'element-plus'
import ReportsView from '@/views/ReportsView.vue'

const { requestMock, scanApi, pushMock } = vi.hoisted(() => ({
  requestMock: { get: vi.fn(), post: vi.fn(), put: vi.fn() },
  scanApi: { list: vi.fn() },
  pushMock: vi.fn()
}))

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: pushMock }),
  useRoute: () => ({ params: {}, query: {} })
}))

vi.mock('@/utils/request', () => ({ default: requestMock }))

vi.mock('@/api/scan', async (importOriginal) => {
  const actual = await importOriginal()
  return { ...actual, listScanTasks: (...args) => scanApi.list(...args) }
})

function mountReports() {
  return mount(ReportsView, { global: { plugins: [ElementPlus] }, attachTo: document.body })
}

beforeEach(() => {
  requestMock.get.mockReset()
  requestMock.post.mockReset()
  requestMock.put.mockReset()
  scanApi.list.mockReset()
  pushMock.mockReset()
  document.body.innerHTML = ''
  requestMock.get.mockImplementation((path) => {
    if (path === '/reports') return Promise.resolve({ code: 200, data: { records: [], total: 0 } })
    if (path === '/report-templates') return Promise.resolve({ code: 200, data: [] })
    return Promise.resolve({ code: 200, data: null })
  })
})

describe('ReportsView 报告', () => {
  it('shows the empty state with a generate entry', async () => {
    const wrapper = mountReports()
    await flushPromises()

    const empty = wrapper.find('[data-test="report-empty"]')
    expect(empty.exists()).toBe(true)
    expect(empty.text()).toContain('还没有报告')
    expect(wrapper.find('[data-test="open-generate"]').exists()).toBe(true)

    wrapper.unmount()
  })

  it('renders reports and shows the default template name', async () => {
    requestMock.get.mockImplementation((path) => {
      if (path === '/reports') {
        return Promise.resolve({
          code: 200,
          data: {
            records: [{ id: 3, reportName: '门户扫描报告', taskId: 7, createTime: '2026-12-09T10:00:00' }],
            total: 1
          }
        })
      }
      if (path === '/report-templates') {
        return Promise.resolve({ code: 200, data: [{ id: 1, templateName: '标准模板', isDefault: 1 }] })
      }
      return Promise.resolve({ code: 200, data: null })
    })

    const wrapper = mountReports()
    await flushPromises()

    expect(wrapper.text()).toContain('门户扫描报告')
    expect(wrapper.text()).toContain('标准模板')
    expect(wrapper.text()).toContain('PDF')

    wrapper.unmount()
  })

  it('opens the preview inside the paper viewport with meta and toolbar', async () => {
    requestMock.get.mockImplementation((path) => {
      if (path === '/reports') {
        return Promise.resolve({
          code: 200,
          data: { records: [{ id: 5, reportName: '资产扫描报告', taskId: 9, createTime: '2026-12-09T10:00:00' }], total: 1 }
        })
      }
      if (path === '/reports/5/content') {
        return Promise.resolve({ code: 200, data: "<!DOCTYPE html><html><body><h2>报告</h2></body></html>" })
      }
      return Promise.resolve({ code: 200, data: null })
    })

    const wrapper = mountReports()
    await flushPromises()

    await wrapper.find('tbody tr').trigger('click')
    await flushPromises()

    const paper = wrapper.find('[data-test="report-paper"]')
    expect(paper.exists()).toBe(true)
    expect(paper.find('[data-test="report-frame"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('任务 #9')
    expect(wrapper.find('[data-test="report-frame"]').attributes('srcdoc')).toContain('<h2>')
  })

  it('shows an in-drawer error with retry when the report body fails to load', async () => {
    requestMock.get.mockImplementation((path) => {
      if (path === '/reports') {
        return Promise.resolve({
          code: 200,
          data: { records: [{ id: 8, reportName: '失败报告', taskId: 11, createTime: '2026-12-09T10:00:00' }], total: 1 }
        })
      }
      if (path === '/reports/8/content') return Promise.reject(new Error('报告内容不可用'))
      return Promise.resolve({ code: 200, data: null })
    })

    const wrapper = mountReports()
    await flushPromises()

    await wrapper.find('tbody tr').trigger('click')
    await flushPromises()

    const drawerError = wrapper.find('[data-test="report-drawer-error"]')
    expect(drawerError.exists()).toBe(true)
    expect(drawerError.text()).toContain('报告内容不可用')
    expect(wrapper.find('[data-test="report-frame"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="report-loading"]').exists()).toBe(false)

    await drawerError.find('button').trigger('click')
    await flushPromises()
    expect(requestMock.get.mock.calls.filter(([path]) => path === '/reports/8/content').length).toBe(2)

    wrapper.unmount()
  })

  it('shows the empty-paper state when the backend returns an empty body', async () => {
    requestMock.get.mockImplementation((path) => {
      if (path === '/reports') {
        return Promise.resolve({
          code: 200,
          data: { records: [{ id: 9, reportName: '空报告', taskId: 12, createTime: '2026-12-09T10:00:00' }], total: 1 }
        })
      }
      if (path === '/reports/9/content') return Promise.resolve({ code: 200, data: '' })
      return Promise.resolve({ code: 200, data: null })
    })

    const wrapper = mountReports()
    await flushPromises()

    await wrapper.find('tbody tr').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-test="report-empty-paper"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="report-paper"]').exists()).toBe(true)

    wrapper.unmount()
  })

  it('generates a report for the selected scan task', async () => {
    scanApi.list.mockResolvedValue({
      code: 200,
      data: { records: [{ id: 7, taskName: '门户安全头核查', status: 'FINISHED' }], total: 1 }
    })
    requestMock.post.mockResolvedValue({ code: 200, data: 3 })

    const wrapper = mountReports()
    await flushPromises()

    await wrapper.find('[data-test="open-generate"]').trigger('click')
    await flushPromises()
    expect(scanApi.list).toHaveBeenCalled()

    await wrapper.find('[data-test="generate-submit"]').trigger('click')
    await flushPromises()

    expect(requestMock.post).toHaveBeenCalledWith('/reports/generate/7')

    wrapper.unmount()
  })
})
