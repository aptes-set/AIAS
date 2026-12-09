import { mount, flushPromises } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ElementPlus from 'element-plus'
import ScanNewView from '@/views/ScanNewView.vue'
import { SCAN_TYPES } from '@/api/scan'

const { api, pushMock } = vi.hoisted(() => ({
  api: { create: vi.fn() },
  pushMock: vi.fn()
}))

vi.mock('@/router', () => ({ default: { push: vi.fn(), replace: vi.fn() } }))

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: pushMock })
}))

vi.mock('@/api/scan', async (importOriginal) => {
  const actual = await importOriginal()
  return { ...actual, createScanTask: (...args) => api.create(...args) }
})

function mountForm() {
  return mount(ScanNewView, { global: { plugins: [ElementPlus] } })
}

beforeEach(() => {
  api.create.mockReset()
  pushMock.mockReset()
})

describe('ScanNewView 新建扫描', () => {
  it('starts from an empty form and offers 18 scan types', async () => {
    const wrapper = mountForm()
    await flushPromises()

    expect(SCAN_TYPES).toHaveLength(18)
    const inputs = wrapper.findAll('input.el-input__inner')
    expect(inputs[0].element.value).toBe('')
    expect(inputs[1].element.value).toBe('')
    expect(wrapper.find('[data-test="scan-form"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="scan-new-error"]').exists()).toBe(false)

    wrapper.unmount()
  })

  it('posts the contract payload and navigates to the detail page', async () => {
    api.create.mockResolvedValue({ code: 200, data: 42 })
    const wrapper = mountForm()
    await flushPromises()

    const inputs = wrapper.findAll('input.el-input__inner')
    await inputs[0].setValue('安全头核查')
    await inputs[1].setValue('https://portal.test')

    await wrapper.find('[data-test="submit-scan"]').trigger('click')
    await flushPromises()

    expect(api.create).toHaveBeenCalledWith({
      taskName: '安全头核查',
      target: 'https://portal.test',
      scanType: 'http_header',
      options: {},
      autoReport: true
    })
    expect(pushMock).toHaveBeenCalledWith('/scans/42')

    wrapper.unmount()
  })
})
