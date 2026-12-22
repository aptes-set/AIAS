import { mount, flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import ElementPlus from 'element-plus'
import { createPinia } from 'pinia'
import pkg from '../package.json'
import SettingsView from '@/views/SettingsView.vue'

const { applyThemeMock, pushMock } = vi.hoisted(() => ({
  applyThemeMock: vi.fn(),
  pushMock: vi.fn()
}))

vi.mock('@/utils/theme', () => ({ applyTheme: (...args) => applyThemeMock(...args) }))

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: pushMock })
}))

vi.mock('@/router', () => ({ default: { push: pushMock, replace: vi.fn() } }))

function memoryStorage() {
  const map = new Map()
  return {
    getItem: (key) => (map.has(key) ? map.get(key) : null),
    setItem: (key, value) => map.set(key, String(value)),
    removeItem: (key) => map.delete(key),
    clear: () => map.clear(),
    key: (index) => [...map.keys()][index] ?? null,
    get length() {
      return map.size
    }
  }
}

function mountSettings() {
  return mount(SettingsView, {
    global: { plugins: [ElementPlus, createPinia()] },
    attachTo: document.body
  })
}

beforeEach(() => {
  applyThemeMock.mockReset()
  pushMock.mockReset()
  document.body.innerHTML = ''
  vi.stubGlobal('localStorage', memoryStorage())
  vi.stubGlobal('sessionStorage', memoryStorage())
})

afterEach(() => {
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
})

describe('SettingsView 设置', () => {
  it('版本取 package.json，不再展示硬编码的旧版本或伪运行态', async () => {
    const wrapper = mountSettings()
    await flushPromises()

    expect(wrapper.find('[data-test="app-version"]').text()).toBe(`v${pkg.version}`)
    expect(pkg.version).not.toBe('8.0')
    const text = wrapper.text()
    expect(text).not.toContain('AIAS 8.0')
    expect(text).not.toContain('任务运行时')
    expect(text).not.toContain('本地 / Docker')
    expect(text).not.toContain('waiting_*')
    expect(text).not.toContain('finalizing')

    wrapper.unmount()
  })

  it('保留主题设置并可切换深色', async () => {
    const wrapper = mountSettings()
    await flushPromises()

    const text = wrapper.text()
    expect(text).toContain('浅色')
    expect(text).toContain('深色')
    expect(text).toContain('跟随系统')

    const group = wrapper.findComponent({ name: 'ElRadioGroup' })
    expect(group.exists()).toBe(true)
    group.vm.$emit('change', 'dark')
    await nextTick()
    expect(applyThemeMock).toHaveBeenCalledWith('dark')

    wrapper.unmount()
  })
})
