import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import ElementPlus from 'element-plus'

// mock axios 封装：ApprovalCenter 通过 request 调后端
vi.mock('@/utils/request', () => ({
  default: {
    get: vi.fn(),
    post: vi.fn()
  }
}))

import request from '@/utils/request'
import ApprovalCenter from '@/views/ApprovalCenter.vue'

const mountOptions = { global: { plugins: [ElementPlus] } }

describe('ApprovalCenter（P1 待审批面板）', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    vi.useRealTimers()
  })

  it('加载待审批列表并渲染动作', async () => {
    request.get.mockResolvedValue({
      data: [
        { id: 1, taskId: 91, action: 'execute_code', riskLevel: 'high', phase: '验证与利用' }
      ]
    })

    const wrapper = mount(ApprovalCenter, mountOptions)
    await flushPromises()

    expect(request.get).toHaveBeenCalledWith('/approvals/pending')
    expect(wrapper.html()).toContain('execute_code')
    wrapper.unmount()
  })

  it('无数据时显示空状态', async () => {
    request.get.mockResolvedValue({ data: [] })
    const wrapper = mount(ApprovalCenter, mountOptions)
    await flushPromises()
    expect(wrapper.text()).toContain('没有待审批的动作')
    wrapper.unmount()
  })

  it('拒绝时必须填写原因（不发请求）', async () => {
    request.get.mockResolvedValue({ data: [] })
    const wrapper = mount(ApprovalCenter, mountOptions)
    await flushPromises()

    const vm = wrapper.vm
    vm.current = { id: 5, action: 'cmd.exec', riskLevel: 'critical', taskId: 9 }
    vm.decision = 'reject'
    vm.reason = '   '
    await vm.submit()

    expect(request.post).not.toHaveBeenCalled()
    wrapper.unmount()
  })
})
