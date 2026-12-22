import { mount, flushPromises } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ElementPlus from 'element-plus'
import AssetsView from '@/views/AssetsView.vue'
import FindingsView from '@/views/FindingsView.vue'
import VulnsView from '@/views/VulnsView.vue'
import ScanTasksView from '@/views/ScanTasksView.vue'

const { requestMock, vulnList, scanList, pushMock } = vi.hoisted(() => ({
  requestMock: { get: vi.fn(), post: vi.fn() },
  vulnList: vi.fn(),
  scanList: vi.fn(),
  pushMock: vi.fn()
}))

vi.mock('@/utils/request', () => ({ default: requestMock }))

vi.mock('@/router', () => ({ default: { push: pushMock, replace: vi.fn() } }))

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: pushMock }),
  useRoute: () => ({ params: {}, query: {} })
}))

vi.mock('@/api/vuln', async (importOriginal) => {
  const actual = await importOriginal()
  return { ...actual, listVulns: (...args) => vulnList(...args) }
})

vi.mock('@/api/scan', async (importOriginal) => {
  const actual = await importOriginal()
  return { ...actual, listScanTasks: (...args) => scanList(...args) }
})

function mountView(component) {
  return mount(component, { global: { plugins: [ElementPlus] }, attachTo: document.body })
}

beforeEach(() => {
  requestMock.get.mockReset()
  requestMock.post.mockReset()
  vulnList.mockReset()
  scanList.mockReset()
  pushMock.mockReset()
  document.body.innerHTML = ''
})

const CASES = [
  {
    name: 'AssetsView',
    component: AssetsView,
    mount: () => mountView(AssetsView),
    reject: () => requestMock.get.mockRejectedValueOnce(new Error('资产服务不可用')),
    resolve: () => requestMock.get.mockResolvedValueOnce({
      code: 200,
      data: { records: [{ id: 1, assetName: '恢复后的资产', target: 'https://asset.test', status: 1 }], total: 1 }
    }),
    error: 'assets-error',
    empty: 'assets-empty',
    count: 'asset-count',
    emptyText: '还没有资产',
    rowText: '恢复后的资产'
  },
  {
    name: 'FindingsView',
    component: FindingsView,
    mount: () => mountView(FindingsView),
    reject: () => requestMock.get.mockRejectedValueOnce(new Error('发现服务不可用')),
    resolve: () => requestMock.get.mockResolvedValueOnce({
      code: 200,
      data: { records: [{ id: 1, vulnName: '恢复后的发现', level: 'HIGH', status: 'CONFIRMED' }], total: 1 }
    }),
    error: 'findings-error',
    empty: 'findings-empty',
    count: 'findings-count',
    emptyText: '还没有发现',
    rowText: '恢复后的发现'
  },
  {
    name: 'VulnsView',
    component: VulnsView,
    mount: () => mountView(VulnsView),
    reject: () => vulnList.mockRejectedValueOnce(new Error('漏洞服务不可用')),
    resolve: () => vulnList.mockResolvedValueOnce({
      code: 200,
      data: { records: [{ id: 1, vulnName: '恢复后的漏洞', level: 'HIGH', status: 'OPEN' }], total: 1 }
    }),
    error: 'vuln-error',
    empty: 'vuln-empty',
    count: 'vuln-count',
    emptyText: '还没有漏洞',
    rowText: '恢复后的漏洞'
  },
  {
    name: 'ScanTasksView',
    component: ScanTasksView,
    mount: () => mountView(ScanTasksView),
    reject: () => scanList.mockRejectedValueOnce(new Error('扫描任务服务不可用')),
    resolve: () => scanList.mockResolvedValueOnce({
      code: 200,
      data: { records: [{ id: 1, taskName: '恢复后的扫描任务', target: 'https://scan.test', status: 'FINISHED', progress: 100 }], total: 1 }
    }),
    error: 'scan-error',
    empty: 'scan-empty',
    count: 'scan-tasks-count',
    emptyText: '还没有扫描任务',
    rowText: '恢复后的扫描任务'
  }
]

describe.each(CASES)('$name 真实错误态', (item) => {
  it('shows the error with retry and does not render empty state or zero count', async () => {
    item.reject()
    const wrapper = item.mount()
    await flushPromises()

    const error = wrapper.find(`[data-test="${item.error}"]`)
    expect(error.exists()).toBe(true)
    expect(error.text()).toContain('服务不可用')
    expect(error.find('button').exists()).toBe(true)
    expect(wrapper.find(`[data-test="${item.empty}"]`).exists()).toBe(false)
    expect(wrapper.text()).not.toContain(item.emptyText)
    expect(wrapper.find(`[data-test="${item.count}"]`).text()).toBe('—')

    item.resolve()
    await error.find('button').trigger('click')
    await flushPromises()
    expect(wrapper.find(`[data-test="${item.error}"]`).exists()).toBe(false)
    expect(wrapper.text()).toContain(item.rowText)
    wrapper.unmount()
  })
})
