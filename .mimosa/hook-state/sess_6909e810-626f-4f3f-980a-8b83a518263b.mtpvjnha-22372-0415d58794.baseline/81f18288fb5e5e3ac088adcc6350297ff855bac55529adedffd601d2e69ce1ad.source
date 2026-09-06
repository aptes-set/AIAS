// 数据流分析面板组件测试（模块六）：简化数据流图构建 + 关键词/推理结果渲染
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

import ElementPlus from 'element-plus'
import request from '@/utils/request'
import DataflowPanel from '@/components/DataflowPanel.vue'

global.ResizeObserver = global.ResizeObserver || class { observe() {} unobserve() {} disconnect() {} }

const capturedRequests = JSON.stringify([
  { url: 'http://t.example/api/order/detail?order_id=102', method: 'GET',
    params: { order_id: '102' }, response_status: 200,
    response_body_sample: '{"phone":"138****1234"}', trigger_page: '/order/list' },
  { url: 'http://t.example/api/user/me', method: 'GET',
    params: {}, response_status: 200,
    response_body_sample: '{"id":9}', trigger_page: '/home' },
])

describe('DataflowPanel（数据流分析面板）', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('本地构建简化数据流图（页面 → 接口边表，资源 ID 高亮）', async () => {
    const wrapper = mount(DataflowPanel, {
      props: { vulnId: null },
      global: { plugins: [ElementPlus] },
    })
    await flushPromises()
    wrapper.vm.requestsText = capturedRequests
    await flushPromises()

    expect(wrapper.vm.requestCount).toBe(2)
    const edges = wrapper.vm.flowEdges
    expect(edges.length).toBe(2)
    expect(edges[0].to).toBe('GET /api/order/detail')
    expect(edges[0].from).toBe('/order/list')
    expect(wrapper.vm.isResourceId('order_id')).toBe(true)
    expect(wrapper.vm.isResourceId('token')).toBe(false)
  })

  it('提取关键词：调用 AI 代理并渲染标注结果', async () => {
    request.post.mockResolvedValue({
      code: 200,
      data: {
        keywords: [
          { name: 'order_id', type: 'resource_id', risk_level: 'high', evidence: 'URL 参数，可能用于数据库查询' },
          { name: 'token', type: 'session_credential', risk_level: 'none', evidence: '请求头凭证' },
        ],
      },
    })
    const wrapper = mount(DataflowPanel, {
      props: { vulnId: null },
      global: { plugins: [ElementPlus] },
    })
    await flushPromises()
    wrapper.vm.requestsText = capturedRequests
    await wrapper.vm.handleExtractKeywords()
    await flushPromises()

    expect(request.post).toHaveBeenCalledWith('/ai/extract-keywords',
      expect.objectContaining({ requests: JSON.parse(capturedRequests) }),
      expect.objectContaining({ timeout: 120000 }))
    expect(wrapper.vm.keywords.length).toBe(2)
    expect(wrapper.text()).toContain('order_id')
    expect(wrapper.text()).toContain('资源 ID')
  })

  it('AI 数据流推理：渲染风险发现与测试建议', async () => {
    request.post.mockImplementation((url) => {
      if (url === '/ai/analyze-dataflow') {
        return Promise.resolve({
          code: 200,
          data: {
            risk_findings: [{
              param: 'order_id', endpoint: 'GET /api/order/detail', risk_type: 'idor',
              confidence: 0.82, reasoning: '服务端未做归属校验', test_suggestion: '替换 order_id 观察',
            }],
          },
        })
      }
      return Promise.resolve({ code: 200, data: { keywords: [] } })
    })
    const wrapper = mount(DataflowPanel, {
      props: { vulnId: null },
      global: { plugins: [ElementPlus] },
    })
    await flushPromises()
    wrapper.vm.requestsText = capturedRequests
    wrapper.vm.keywords = [{ name: 'order_id', type: 'resource_id', risk_level: 'high', evidence: '' }]
    await wrapper.vm.handleAnalyzeDataflow()
    await flushPromises()

    expect(request.post).toHaveBeenCalledWith('/ai/analyze-dataflow',
      expect.objectContaining({ keywords: expect.any(Array) }),
      expect.anything())
    expect(wrapper.vm.riskFindings.length).toBe(1)
    expect(wrapper.text()).toContain('idor')
    expect(wrapper.text()).toContain('替换 order_id 观察')
  })

  it('无请求数据时拒绝提交分析', async () => {
    const wrapper = mount(DataflowPanel, {
      props: { vulnId: null },
      global: { plugins: [ElementPlus] },
    })
    await flushPromises()
    wrapper.vm.requestsText = 'not-json'
    await wrapper.vm.handleExtractKeywords()
    expect(request.post).not.toHaveBeenCalled()
  })
})
