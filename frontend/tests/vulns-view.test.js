import { mount, flushPromises } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ElementPlus from 'element-plus'
import VulnsView from '@/views/VulnsView.vue'

const { api } = vi.hoisted(() => ({
  api: { list: vi.fn(), create: vi.fn(), update: vi.fn(), status: vi.fn(), remove: vi.fn() }
}))

vi.mock('@/router', () => ({ default: { push: vi.fn(), replace: vi.fn() } }))

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: vi.fn() })
}))

vi.mock('@/api/vuln', async (importOriginal) => {
  const actual = await importOriginal()
  return {
    ...actual,
    listVulns: (...args) => api.list(...args),
    createVuln: (...args) => api.create(...args),
    updateVuln: (...args) => api.update(...args),
    updateVulnStatus: (...args) => api.status(...args),
    deleteVuln: (...args) => api.remove(...args)
  }
})

function mountVulns() {
  return mount(VulnsView, { global: { plugins: [ElementPlus] }, attachTo: document.body })
}

beforeEach(() => {
  Object.values(api).forEach((mock) => mock.mockReset())
  document.body.innerHTML = ''
})

describe('VulnsView 漏洞台账', () => {
  it('renders vulnerability rows and opens the detail drawer', async () => {
    api.list.mockResolvedValue({
      code: 200,
      data: {
        records: [
          {
            id: 5,
            vulnName: '缺少安全响应头: X-Frame-Options',
            level: 'HIGH',
            status: 'OPEN',
            taskId: 7,
            description: '响应缺少点击劫持防护',
            evidence: 'GET https://portal.test',
            fixSuggestion: '添加 X-Frame-Options: SAMEORIGIN',
            createTime: '2026-12-09T10:00:00'
          }
        ],
        total: 1
      }
    })

    const wrapper = mountVulns()
    await flushPromises()

    expect(wrapper.text()).toContain('缺少安全响应头: X-Frame-Options')
    expect(wrapper.text()).toContain('高危')
    expect(wrapper.text()).toContain('待处理')

    await wrapper.find('.el-table__row').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('响应缺少点击劫持防护')
    expect(wrapper.text()).toContain('添加 X-Frame-Options: SAMEORIGIN')

    wrapper.unmount()
  })

  it('shows the empty state with a create entry', async () => {
    api.list.mockResolvedValue({ code: 200, data: { records: [], total: 0 } })

    const wrapper = mountVulns()
    await flushPromises()

    const empty = wrapper.find('[data-test="vuln-empty"]')
    expect(empty.exists()).toBe(true)
    expect(empty.text()).toContain('还没有漏洞')
    expect(wrapper.find('[data-test="new-vuln"]').exists()).toBe(true)

    wrapper.unmount()
  })
})
