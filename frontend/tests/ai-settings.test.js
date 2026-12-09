import { mount, flushPromises } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ElementPlus from 'element-plus'
import AiSettingsView from '@/views/AiSettingsView.vue'

const { api } = vi.hoisted(() => ({
  api: { list: vi.fn(), save: vi.fn(), setDefault: vi.fn(), remove: vi.fn(), models: vi.fn() }
}))

vi.mock('@/router', () => ({ default: { push: vi.fn(), replace: vi.fn() } }))

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: vi.fn() })
}))

vi.mock('@/api/aiConfig', async (importOriginal) => {
  const actual = await importOriginal()
  return {
    ...actual,
    listAiConfigs: (...args) => api.list(...args),
    saveAiConfig: (...args) => api.save(...args),
    setDefaultAiConfig: (...args) => api.setDefault(...args),
    deleteAiConfig: (...args) => api.remove(...args),
    listAiModels: (...args) => api.models(...args)
  }
})

function mountSettings() {
  return mount(AiSettingsView, { global: { plugins: [ElementPlus] } })
}

beforeEach(() => {
  Object.values(api).forEach((mock) => mock.mockReset())
  api.models.mockResolvedValue({ code: 200, data: [{ id: 1, modelName: 'deepseek-chat' }] })
})

describe('AiSettingsView AI 设置', () => {
  it('lists saved providers with a masked key and default badge', async () => {
    api.list.mockResolvedValue({
      code: 200,
      data: [
        {
          id: 3,
          provider: 'deepseek',
          baseUrl: 'https://api.deepseek.com',
          model: 'deepseek-chat',
          enabled: 1,
          isDefault: 1
        }
      ]
    })

    const wrapper = mountSettings()
    await flushPromises()

    const row = wrapper.find('[data-test="ai-config-row"]')
    expect(row.exists()).toBe(true)
    const text = row.text()
    expect(text).toContain('DeepSeek')
    expect(text).toContain('deepseek-chat')
    expect(text).toContain('••••••••')
    expect(text).toContain('默认')
    expect(wrapper.find('[data-test="ai-form"]').exists()).toBe(true)

    wrapper.unmount()
  })

  it('shows the empty state before the first configuration', async () => {
    api.list.mockResolvedValue({ code: 200, data: [] })

    const wrapper = mountSettings()
    await flushPromises()

    const empty = wrapper.find('[data-test="ai-empty"]')
    expect(empty.exists()).toBe(true)
    expect(empty.text()).toContain('还没有 AI 配置')

    wrapper.unmount()
  })

  it('saves the provider config and probes the AI gateway', async () => {
    api.list.mockResolvedValue({ code: 200, data: [] })
    api.save.mockResolvedValue({
      code: 200,
      data: { id: 9, provider: 'deepseek', model: 'deepseek-chat' }
    })

    const wrapper = mountSettings()
    await flushPromises()

    const apiKeyInput = wrapper.find('input[type="password"]')
    expect(apiKeyInput.exists()).toBe(true)
    await apiKeyInput.setValue('sk-test-key')
    await wrapper.find('[data-test="ai-save"]').trigger('click')
    await flushPromises()

    expect(api.save).toHaveBeenCalledWith(
      expect.objectContaining({
        provider: 'deepseek',
        apiKey: 'sk-test-key',
        model: 'deepseek-chat',
        isDefault: 1
      })
    )
    expect(api.models).toHaveBeenCalled()
    expect(wrapper.find('[data-test="ai-test-result"]').text()).toContain('连通正常')

    wrapper.unmount()
  })
})
