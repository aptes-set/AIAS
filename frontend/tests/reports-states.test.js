/**
 * P9 / N-28 残留：reports 页的空态 / 错态。
 *
 * 三个硬要求：
 *   1. 没有 report 的任务进 /reports 显示"还没有报告"，不白屏；
 *   2. 后端报错（HTTP 200 + code=50000 或真 5xx）时给错误提示 + 可点的重试按钮；
 *   3. 错态与空态互斥（v-if / v-else-if），DOM 里不允许同时出现两个块；
 *      错态横条限宽，不横跨整行。
 */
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

const ONE_REPORT = {
  code: 200,
  data: { records: [{ id: 3, reportName: '门户扫描报告', taskId: 7, createTime: '2026-12-10T10:00:00' }], total: 1 }
}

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

describe('ReportsView 空态', () => {
  it('没有报告时渲染空态文案与生成入口，不白屏', async () => {
    const wrapper = mountReports()
    await flushPromises()

    const empty = wrapper.find('[data-test="report-empty"]')
    expect(empty.exists()).toBe(true)
    expect(empty.text()).toContain('还没有报告')
    // 空态时不应该有错误块
    expect(wrapper.find('[data-test="report-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="report-loading"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="open-generate"]').exists()).toBe(true)

    wrapper.unmount()
  })
})

describe('ReportsView 错态', () => {
  it('HTTP 200 + code=50000：显示错误提示与重试按钮，且不渲染空态块', async () => {
    requestMock.get.mockImplementation((path) => {
      if (path === '/reports') {
        return Promise.resolve({ code: 50000, message: '报告服务繁忙，请稍后重试', data: null })
      }
      return Promise.resolve({ code: 200, data: [] })
    })

    const wrapper = mountReports()
    await flushPromises()

    const errorBox = wrapper.find('[data-test="report-error"]')
    expect(errorBox.exists()).toBe(true)
    expect(errorBox.text()).toContain('报告服务繁忙')
    expect(errorBox.find('[data-test="report-retry"]').exists()).toBe(true)

    // 关键断言：错态时 DOM 里不存在空态块（不是靠 CSS 隐藏）
    expect(wrapper.find('[data-test="report-empty"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('还没有报告')
    expect(wrapper.findAll('[data-test="report-error"]')).toHaveLength(1)

    wrapper.unmount()
  })

  it('真 5xx（请求被拒）也能出错误块 + 重试，点重试后恢复列表', async () => {
    requestMock.get.mockImplementation((path) => {
      if (path === '/reports') return Promise.reject(new Error('服务暂时不可用（HTTP 500），请稍后重试'))
      return Promise.resolve({ code: 200, data: [] })
    })

    const wrapper = mountReports()
    await flushPromises()

    const errorBox = wrapper.find('[data-test="report-error"]')
    expect(errorBox.exists()).toBe(true)
    expect(errorBox.text()).toContain('HTTP 500')
    expect(wrapper.find('[data-test="report-empty"]').exists()).toBe(false)

    // 后端恢复 → 点重试
    requestMock.get.mockImplementation((path) => {
      if (path === '/reports') return Promise.resolve(ONE_REPORT)
      if (path === '/report-templates') return Promise.resolve({ code: 200, data: [] })
      return Promise.resolve({ code: 200, data: null })
    })
    await wrapper.find('[data-test="report-retry"]').trigger('click')
    await flushPromises()

    expect(requestMock.get.mock.calls.filter(([path]) => path === '/reports').length).toBe(2)
    expect(wrapper.find('[data-test="report-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="report-empty"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('门户扫描报告')

    wrapper.unmount()
  })

  it('错态横条是限宽容器（不横跨整行），错误文字可换行', async () => {
    requestMock.get.mockImplementation((path) => {
      if (path === '/reports') return Promise.reject(new Error('报告接口返回 code=50000'))
      return Promise.resolve({ code: 200, data: [] })
    })

    const wrapper = mountReports()
    await flushPromises()

    const errorBox = wrapper.find('[data-test="report-error"]')
    expect(errorBox.exists()).toBe(true)
    expect(errorBox.classes()).toContain('state-notice')
    // 错误正文单独一段，短消息不会被撑成横跨整行的单行文本
    const text = wrapper.find('[data-test="report-error-text"]')
    expect(text.exists()).toBe(true)
    expect(text.text()).toContain('code=50000')

    wrapper.unmount()
  })
})
