// 人工研判面板组件测试（模块六）：记录列表渲染 + 保存提交载荷校验
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

vi.mock('@/utils/request', () => ({
  default: {
    get: vi.fn(),
    post: vi.fn(),
    put: vi.fn(),
    delete: vi.fn(),
  },
}))
vi.mock('@/store/user', () => ({
  useUserStore: () => ({ hasPermission: () => true }),
}))
vi.mock('element-plus', async () => {
  const actual = await vi.importActual('element-plus')
  return { ...actual, ElMessageBox: { confirm: vi.fn().mockResolvedValue(true) } }
})

import ElementPlus from 'element-plus'
import request from '@/utils/request'
import ExpertAnalysisPanel from '@/components/ExpertAnalysisPanel.vue'

// Element Plus 表格需要 ResizeObserver
global.ResizeObserver = global.ResizeObserver || class { observe() {} unobserve() {} disconnect() {} }

const sampleRecords = {
  code: 200,
  data: {
    total: 1,
    records: [{
      id: 1,
      vulnId: 10,
      vulnType: 'idor',
      conclusion: 'confirmed',
      attackChain: JSON.stringify([
        { step: 1, action: '登录普通用户 A', result: '获取 session' },
        { step: 2, action: '替换 id=123 为 id=124', result: '越权确认' },
      ]),
      keyParams: '[]',
      keyEvidence: '[]',
      createTime: '2026-09-06 10:00:00',
    }],
  },
}

describe('ExpertAnalysisPanel（人工研判面板）', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    request.get.mockResolvedValue(sampleRecords)
  })

  it('渲染已有研判记录列表（类型与结论标签）', async () => {
    const wrapper = mount(ExpertAnalysisPanel, {
      props: { vulnId: 10 },
      global: { plugins: [ElementPlus] },
    })
    await flushPromises()
    expect(request.get).toHaveBeenCalledWith('/expert-analysis', {
      params: { pageNum: 1, pageSize: 5, vulnId: 10 },
    })
    const rows = wrapper.findAll('.el-table__row')
    expect(rows.length).toBe(1)
    expect(wrapper.text()).toContain('水平越权')
    expect(wrapper.text()).toContain('已确认')
  })

  it('保存研判：提交完整载荷并刷新列表', async () => {
    request.post.mockResolvedValue({ code: 200, data: { id: 2 } })
    const wrapper = mount(ExpertAnalysisPanel, {
      props: { vulnId: 10 },
      global: { plugins: [ElementPlus] },
    })
    await flushPromises()

    // 填写攻击链步骤动作
    const actionInput = wrapper.find('.chain-step-row input')
    if (actionInput.exists()) {
      await actionInput.setValue('替换订单 ID')
    } else {
      wrapper.vm.form.attackChain[0].action = '替换订单 ID'
    }
    wrapper.vm.form.vulnType = 'idor'
    wrapper.vm.form.conclusion = 'confirmed'

    await wrapper.vm.handleSave()
    await flushPromises()

    expect(request.post).toHaveBeenCalledTimes(1)
    const [url, payload] = request.post.mock.calls[0]
    expect(url).toBe('/expert-analysis')
    expect(payload.vulnId).toBe(10)
    expect(payload.vulnType).toBe('idor')
    expect(payload.attackChain.length).toBeGreaterThanOrEqual(1)
    expect(payload.attackChain[0].action).toContain('订单')
    expect(request.get).toHaveBeenCalledTimes(2) // 初始加载 + 保存后刷新
  })

  it('攻击链为空时拒绝提交', async () => {
    const wrapper = mount(ExpertAnalysisPanel, {
      props: { vulnId: null },
      global: { plugins: [ElementPlus] },
    })
    await flushPromises()
    wrapper.vm.form.attackChain = [{ action: '  ', result: '' }]
    await wrapper.vm.handleSave()
    expect(request.post).not.toHaveBeenCalled()
  })
})
