/**
 * B1 / 报告面 A + 下拉 C：
 *
 * 1) 两个 tab（扫描报告 / AI 任务报告）各自的载 / 错 / 空三态互不串；
 * 2) AI tab 预览必须复用 TaskReportPanel（markdown + DOMPurify），即 DOM 里出现它的
 *    [data-test="report-body"]，不在 ReportsView 里写第二套渲染；
 * 3) 「生成报告」按钮只在扫描 tab 出现（AI 报告由 finalize 自动生成）；
 * 4) 生成对话框的任务下拉：失败出 inline-error + 重试（A1-9）、中文状态文案（A1-10）、
 *    分页加载第 2 页（A1-10）、已停止且无结果的任务选择前置灰并提示。
 */
import { mount, flushPromises } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ElementPlus from 'element-plus'
import ReportsView from '@/views/ReportsView.vue'

const { requestMock, scanApi, taskReportApi, pushMock } = vi.hoisted(() => ({
  requestMock: { get: vi.fn(), post: vi.fn(), put: vi.fn() },
  scanApi: { list: vi.fn() },
  taskReportApi: { list: vi.fn(), content: vi.fn(), download: vi.fn(), pdf: vi.fn() },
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

vi.mock('@/api/taskReports', () => ({
  list: (...args) => taskReportApi.list(...args),
  content: (...args) => taskReportApi.content(...args),
  download: (...args) => taskReportApi.download(...args),
  pdf: (...args) => taskReportApi.pdf(...args)
}))

function mountReports() {
  return mount(ReportsView, { global: { plugins: [ElementPlus] }, attachTo: document.body })
}

/** 切 tab：el-radio-group 的 v-model 走 update:modelValue，测试里直接发事件最稳。 */
async function switchTab(wrapper, tab) {
  const group = wrapper.findComponent({ name: 'ElRadioGroup' })
  expect(group.exists()).toBe(true)
  group.vm.$emit('update:modelValue', tab)
  await flushPromises()
}

function scanTask(id, status, resultJson = JSON.stringify({ finished: true })) {
  return { id, taskName: `任务${id}`, target: `target${id}.test`, status, resultJson }
}

const ONE_AI_REPORT = {
  code: 200,
  data: {
    items: [
      {
        reportId: 'r-100',
        taskId: 7,
        kind: 'ai_task_report',
        createdAt: '2026-12-11T10:00:00',
        finalReason: 'done',
        targetUrl: 'https://portal.test',
        title: '门户任务报告'
      }
    ],
    total: 1,
    page: 1,
    size: 20
  }
}

beforeEach(() => {
  requestMock.get.mockReset()
  requestMock.post.mockReset()
  requestMock.put.mockReset()
  scanApi.list.mockReset()
  Object.values(taskReportApi).forEach((mock) => mock.mockReset())
  pushMock.mockReset()
  document.body.innerHTML = ''

  requestMock.get.mockImplementation((path) => {
    if (path === '/reports') return Promise.resolve({ code: 200, data: { records: [], total: 0 } })
    if (path === '/report-templates') return Promise.resolve({ code: 200, data: [] })
    return Promise.resolve({ code: 200, data: null })
  })
  scanApi.list.mockResolvedValue({ code: 200, data: { records: [], total: 0 } })
  taskReportApi.list.mockResolvedValue({ code: 200, data: { items: [], total: 0, page: 1, size: 20 } })
  taskReportApi.content.mockResolvedValue('# 任务报告\n\n正文一段。')
  taskReportApi.download.mockResolvedValue(new Blob(['# md'], { type: 'text/markdown' }))
  taskReportApi.pdf.mockResolvedValue({ blob: new Blob(['%PDF-1.4'], { type: 'application/pdf' }), degraded: false })

  // 下载路径用不到真实 URL / 真实点击
  globalThis.URL.createObjectURL = vi.fn(() => 'blob:mock')
  globalThis.URL.revokeObjectURL = vi.fn()
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
})

describe('ReportsView 两 tab（扫描报告 / AI 任务报告）', () => {
  it('扫描 tab 默认可见；AI tab 的载态与错态独立，不与扫描 tab 串台', async () => {
    let rejectAi
    taskReportApi.list.mockImplementation(() => new Promise((resolve, reject) => {
      rejectAi = reject
    }))

    const wrapper = mountReports()
    await flushPromises()

    // 扫描 tab：自己的空态
    expect(wrapper.find('[data-test="report-empty"]').exists()).toBe(true)
    // 还没切 tab 就不该请求 AI 报告接口
    expect(taskReportApi.list).not.toHaveBeenCalled()

    await switchTab(wrapper, 'ai')
    expect(wrapper.find('[data-test="ai-report-loading"]').exists()).toBe(true)
    // tab 切换是 v-if，不是 CSS 隐藏：扫描 tab 的块已经从 DOM 里消失
    expect(wrapper.find('[data-test="report-empty"]').exists()).toBe(false)

    rejectAi(new Error('AI 报告接口不可用'))
    await flushPromises()

    const aiError = wrapper.find('[data-test="ai-report-error"]')
    expect(aiError.exists()).toBe(true)
    expect(aiError.text()).toContain('AI 报告接口不可用')
    expect(wrapper.find('[data-test="ai-report-retry"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="ai-report-loading"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="ai-report-empty"]').exists()).toBe(false)

    // 切回扫描 tab：扫描侧仍是自己的空态，没有被 AI 的错误污染
    await switchTab(wrapper, 'scan')
    expect(wrapper.find('[data-test="report-empty"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="ai-report-error"]').exists()).toBe(false)

    wrapper.unmount()
  })

  it('AI tab 成功但无数据时只出 AI 空态', async () => {
    const wrapper = mountReports()
    await flushPromises()

    await switchTab(wrapper, 'ai')

    expect(wrapper.find('[data-test="ai-report-empty"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="ai-report-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="ai-report-loading"]').exists()).toBe(false)

    wrapper.unmount()
  })

  it('AI tab 预览复用 TaskReportPanel 渲染 markdown（出现 report-body）', async () => {
    taskReportApi.list.mockResolvedValue(ONE_AI_REPORT)

    const wrapper = mountReports()
    await flushPromises()
    await switchTab(wrapper, 'ai')

    // 表格四列：报告类型 / 任务 / 生成时间 / 操作
    expect(wrapper.text()).toContain('ai_task_report')
    expect(wrapper.text()).toContain('门户任务报告')

    await wrapper.find('[data-test="ai-report-preview"]').trigger('click')
    await flushPromises()

    expect(taskReportApi.content).toHaveBeenCalledWith('r-100')
    // TaskReportPanel 的正文容器（且只可能来自它，ReportsView 没有第二套 markdown 渲染）
    expect(wrapper.find('[data-test="report-body"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('正文一段。')
    // 抽屉里也有下载 md / PDF 两个动作
    expect(wrapper.find('[data-test="ai-drawer-md"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="ai-drawer-pdf"]').exists()).toBe(true)

    wrapper.unmount()
  })

  it('PDF 响应头 degraded 时页面标注 degraded（A1-8 / N-14 口径）', async () => {
    taskReportApi.list.mockResolvedValue(ONE_AI_REPORT)
    taskReportApi.pdf.mockResolvedValue({
      blob: new Blob(['%PDF-1.4 degraded'], { type: 'application/pdf' }),
      degraded: true
    })

    const wrapper = mountReports()
    await flushPromises()
    await switchTab(wrapper, 'ai')

    await wrapper.find('[data-test="ai-report-pdf"]').trigger('click')
    await flushPromises()
    expect(taskReportApi.pdf).toHaveBeenCalledWith('r-100')

    await wrapper.find('[data-test="ai-report-preview"]').trigger('click')
    await flushPromises()
    const degraded = wrapper.find('[data-test="ai-report-degraded"]')
    expect(degraded.exists()).toBe(true)
    expect(degraded.text()).toContain('降级')

    wrapper.unmount()
  })

  it('「生成报告」按钮只在扫描 tab 出现（A1-11）', async () => {
    const wrapper = mountReports()
    await flushPromises()
    expect(wrapper.find('[data-test="open-generate"]').exists()).toBe(true)

    await switchTab(wrapper, 'ai')
    expect(wrapper.find('[data-test="open-generate"]').exists()).toBe(false)

    await switchTab(wrapper, 'scan')
    expect(wrapper.find('[data-test="open-generate"]').exists()).toBe(true)

    wrapper.unmount()
  })
})

describe('生成对话框的任务下拉（下拉 C）', () => {
  it('下拉接口失败时出 inline-error + 重试，重试成功后出中文状态（A1-9 / A1-10）', async () => {
    scanApi.list.mockRejectedValueOnce(new Error('扫描任务接口不可用'))

    const wrapper = mountReports()
    await flushPromises()

    await wrapper.find('[data-test="open-generate"]').trigger('click')
    await flushPromises()

    const errorBox = wrapper.find('[data-test="generate-task-error"]')
    expect(errorBox.exists()).toBe(true)
    expect(errorBox.text()).toContain('扫描任务接口不可用')
    expect(wrapper.find('[data-test="generate-task-retry"]').exists()).toBe(true)

    scanApi.list.mockResolvedValue({
      code: 200,
      data: { records: [scanTask(7, 'FINISHED')], total: 1 }
    })
    await wrapper.find('[data-test="generate-task-retry"]').trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-test="generate-task-error"]').exists()).toBe(false)
    // 选项文案带中文状态（同一个 taskOptionLabel 驱动选项与"已选"）
    const selected = wrapper.find('[data-test="generate-task-selected"]')
    expect(selected.exists()).toBe(true)
    expect(selected.text()).toContain('已完成')

    wrapper.unmount()
  })

  it('选项状态中文映射 + 已停止且无结果置灰并前置提示 + 分页加载第 2 页（A1-10）', async () => {
    const page1 = [
      scanTask(1, 'FINISHED'),
      scanTask(2, 'FAILED'),
      scanTask(3, 'STOPPED', null),
      ...Array.from({ length: 17 }, (_, index) => scanTask(index + 4, 'FINISHED'))
    ]
    const page2 = Array.from({ length: 5 }, (_, index) => scanTask(index + 21, 'FINISHED'))
    scanApi.list
      .mockResolvedValueOnce({ code: 200, data: { records: page1, total: 25 } })
      .mockResolvedValueOnce({ code: 200, data: { records: page2, total: 25 } })

    const wrapper = mountReports()
    await flushPromises()

    await wrapper.find('[data-test="open-generate"]').trigger('click')
    await flushPromises()

    // 首屏 20 条（pageSize=20），且带总数
    expect(scanApi.list.mock.calls[0][0]).toMatchObject({ pageNum: 1, pageSize: 20 })
    expect(wrapper.find('[data-test="generate-task-more"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="generate-task-more"]').text()).toContain('20 / 25')

    // 已停止且没有结果 → 选择前就提示（不是点了才报错）
    const hint = wrapper.find('[data-test="generate-task-hint"]')
    expect(hint.exists()).toBe(true)
    expect(hint.text()).toContain('已停止且没有产生结果')

    // 默认选中第一个可选任务（已完成），不落在置灰项上
    expect(wrapper.find('[data-test="generate-task-selected"]').text()).toContain('已完成')

    // 滚动到底 / 点"加载更多" → 第 2 页
    await wrapper.find('[data-test="generate-task-more"]').trigger('click')
    await flushPromises()
    expect(scanApi.list.mock.calls[1][0]).toMatchObject({ pageNum: 2, pageSize: 20 })
    expect(wrapper.find('[data-test="generate-task-more"]').exists()).toBe(false)

    // 选中置灰任务：显示已停止文案，且生成前就被前端拦下（不发请求）
    const selects = wrapper.findAllComponents({ name: 'ElSelect' })
    selects[0].vm.$emit('update:modelValue', 3)
    await flushPromises()
    expect(wrapper.find('[data-test="generate-task-selected"]').text()).toContain('已停止')

    await wrapper.find('[data-test="generate-submit"]').trigger('click')
    await flushPromises()
    expect(requestMock.post).not.toHaveBeenCalled()

    wrapper.unmount()
  })
})
