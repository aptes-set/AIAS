import { mount, flushPromises } from '@vue/test-utils'
import { nextTick } from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ElementPlus from 'element-plus'
import DecisionBoard from '@/components/DecisionBoard.vue'

const { evidenceMock } = vi.hoisted(() => ({ evidenceMock: vi.fn() }))

vi.mock('@/api/tasks', () => ({
  getTaskEvidenceItem: (...args) => evidenceMock(...args)
}))

const tree = {
  target: {
    url: 'https://example.test',
    tech_stack: ['nginx'],
    actors: ['anonymous'],
    trust_boundaries: ['external:example.test'],
    attack_surface: ['/login']
  },
  hypotheses: [
    { id: 'h1', claim: '验证登录边界', dimension: 'auth', status: 'open', confidence: 0.8, impact: 0.9, cost: 0.2, evidence_ids: [] }
  ],
  attempts: [
    { id: 'a1', tool: 'http_request', status: 'success', args_hash: 'args', result_hash: 'result' }
  ]
}

const chain = {
  candidate: [
    { id: 'c1', dimension: 'auth', claim: '候选注入点', status: 'open', confidence: 0.4, evidence_ids: ['EV-1'] }
  ],
  verifying: [
    { id: 'v0', dimension: 'web', claim: '正在验证目录穿越', status: 'verifying', confidence: 0.55, evidence_ids: [] }
  ],
  confirmed: [
    { id: 'v1', dimension: 'authz', claim: '确认越权', status: 'verified', confidence: 0.92, evidence_ids: ['EV-2'] }
  ],
  dead: [
    { id: 'd1', dimension: 'web', claim: '已排除路径', status: 'dead', confidence: 0.1, evidence_ids: [] }
  ],
  edges: [
    { from: 'c1', to: 'v1', type: 'exploit', status: 'confirmed', evidence_ids: ['EV-2'] }
  ]
}

function mountBoard(props = {}) {
  return mount(DecisionBoard, { props, global: { plugins: [ElementPlus] }, attachTo: document.body })
}

beforeEach(() => {
  evidenceMock.mockReset()
  document.body.innerHTML = ''
})

describe('DecisionBoard', () => {
  it('renders target model, frontier and attempts', () => {
    const wrapper = mountBoard({ tree })
    expect(wrapper.text()).toContain('nginx')
    expect(wrapper.text()).toContain('验证登录边界')
    expect(wrapper.text()).toContain('http_request')
    expect(wrapper.findAll('.board-node--candidate')).toHaveLength(1)
  })

  it('emits the selected hypothesis', async () => {
    const wrapper = mountBoard({ tree })
    await wrapper.find('.board-node--candidate').trigger('click')
    expect(wrapper.emitted('select')?.[0]?.[0].id).toBe('h1')
  })

  it('renders candidate / verifying / confirmed columns with node facts', () => {
    const wrapper = mountBoard({ tree, chain, taskId: 't1' })

    expect(wrapper.findAll('[data-test^="column-"]')).toHaveLength(3)
    expect(wrapper.find('[data-test="column-candidate"]').text()).toContain('候选注入点')
    expect(wrapper.find('[data-test="column-candidate"]').text()).toContain('auth')
    expect(wrapper.find('[data-test="column-candidate"]').text()).toContain('1 条证据')
    expect(wrapper.find('[data-test="column-verifying"]').text()).toContain('正在验证目录穿越')
    expect(wrapper.find('[data-test="column-confirmed"]').text()).toContain('确认越权')
    expect(wrapper.find('[data-test="column-confirmed"]').text()).toContain('92%')
  })

  it('only takes confirmed nodes from the chain confirmed list', () => {
    const verifiedTree = {
      hypotheses: [
        { id: 'x1', claim: '树里 verified 但链没确认', dimension: 'auth', status: 'verified', confidence: 0.9, evidence_ids: [] }
      ]
    }
    const wrapper = mountBoard({ tree: verifiedTree, chain: { candidate: [], confirmed: [], dead: [], edges: [] } })
    expect(wrapper.find('[data-test="column-confirmed"]').text()).not.toContain('树里 verified 但链没确认')
  })

  it('opens the evidence drawer with evidence detail and edge summary', async () => {
    evidenceMock.mockResolvedValue({
      code: 200,
      data: {
        id: 'EV-2',
        type: 'http_request',
        source: '/api/admin/users',
        summary: '未授权读取用户列表',
        payload: { status: 200, request: 'GET /api/admin/users' }
      }
    })
    const wrapper = mountBoard({ tree, chain, taskId: 't1' })

    await wrapper.find('[data-test="column-confirmed"] [data-test="board-node"]').trigger('click')
    await flushPromises()

    expect(wrapper.emitted('select')).toBeTruthy()
    const drawer = wrapper.find('[data-test="evidence-drawer"]')
    expect(drawer.exists()).toBe(true)
    expect(drawer.text()).toContain('确认越权')
    expect(drawer.text()).toContain('已确认')
    expect(evidenceMock).toHaveBeenCalledWith('t1', 'EV-2')
    expect(drawer.text()).toContain('http_request')
    expect(drawer.text()).toContain('/api/admin/users')
    expect(drawer.text()).toContain('未授权读取用户列表')
    expect(drawer.text()).toContain('GET /api/admin/users')

    const edgeSummary = drawer.find('[data-test="edge-summary"]')
    expect(edgeSummary.exists()).toBe(true)
    expect(edgeSummary.text()).toContain('exploit')
    expect(edgeSummary.text()).toContain('confirmed')
    expect(edgeSummary.text()).toContain('1 证据')
    expect(edgeSummary.text()).toContain('候选注入点')
  })

  it('keeps dead hypotheses collapsed until expanded', async () => {
    const wrapper = mountBoard({ tree, chain, taskId: 't1' })

    expect(wrapper.text()).not.toContain('已排除路径')
    expect(wrapper.find('[data-test="dead-toggle"]').text()).toContain('1')

    await wrapper.find('[data-test="dead-toggle"]').trigger('click')
    await nextTick()

    expect(wrapper.find('[data-test="dead-body"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('已排除路径')
  })

  it('shows — instead of 0% or fabricated evidence counts when fields are missing', () => {
    const wrapper = mountBoard({
      tree: {
        hypotheses: [
          { id: 'no-score', claim: '缺置信度的假设', status: 'open' }
        ]
      }
    })
    const text = wrapper.find('[data-test="column-candidate"]').text()
    expect(text).toContain('缺置信度的假设')
    expect(text).toContain('— 条证据')
    expect(text).toContain('置信度 —')
    expect(text).not.toContain('0%')
    wrapper.unmount()
  })
})
