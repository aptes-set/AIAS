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
  it('starts from an empty form and offers all 24 engine scan types', async () => {
    const wrapper = mountForm()
    await flushPromises()

    expect(SCAN_TYPES).toHaveLength(24)
    expect(SCAN_TYPES.map((item) => item.value)).toContain('auto_scan_asset')
    expect(SCAN_TYPES.map((item) => item.value)).toContain('weak_password')
    const inputs = wrapper.findAll('input.el-input__inner')
    expect(inputs[0].element.value).toBe('')
    expect(inputs[1].element.value).toBe('')
    expect(wrapper.find('[data-test="scan-form"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="scan-new-error"]').exists()).toBe(false)

    wrapper.unmount()
  })

  it('shows the port range control for asset scan and posts options.ports', async () => {
    api.create.mockResolvedValue({ code: 200, data: 43 })
    const wrapper = mountForm()
    await flushPromises()

    wrapper.vm.form.scanType = 'auto_scan_asset'
    wrapper.vm.form.portPreset = 'custom'
    wrapper.vm.form.ports = '1-1024,3306'
    await flushPromises()
    expect(wrapper.find('[data-test="port-range"]').exists()).toBe(true)

    const inputs = wrapper.findAll('input.el-input__inner')
    await inputs[0].setValue('资产扫描')
    await inputs[1].setValue('https://portal.test')
    await wrapper.find('[data-test="submit-scan"]').trigger('click')
    await flushPromises()

    expect(api.create).toHaveBeenCalledWith({
      taskName: '资产扫描',
      target: 'https://portal.test',
      scanType: 'auto_scan_asset',
      options: { ports: '1-1024,3306' },
      autoReport: true
    })
    expect(pushMock).toHaveBeenCalledWith('/scans/43')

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
