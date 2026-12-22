import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import TaskGraphPanel from '@/components/TaskGraphPanel.vue'

const ASSET_TARGET = 'https://target.test/api/orders/42'

const GRAPH = {
  nodes: [
    {
      id: 'n-main',
      key: 'agent:main',
      type: 'agent',
      label: '主执行单元 · supervisor',
      status: 'running',
      data: { agent_id: 'main', name: '主执行单元', role: 'supervisor' }
    },
    {
      id: 'n-intent',
      key: 'intent:sub1',
      type: 'intent',
      label: '检查订单接口越权',
      status: 'running',
      data: { agent_id: 'sub1', name: '子执行单元 A', role: 'worker', brief: '检查订单接口越权' }
    },
    {
      id: 'n-sub',
      key: 'agent:sub1',
      type: 'agent',
      label: '子执行单元 A · worker',
      status: 'done',
      data: {
        agent_id: 'sub1',
        name: '子执行单元 A',
        role: 'worker',
        parent_agent_id: 'main',
        result: { summary: '发现订单越权读取' }
      }
    },
    {
      id: 'n-asset',
      key: `asset:${ASSET_TARGET}`,
      type: 'asset',
      label: ASSET_TARGET,
      status: 'observed',
      data: { target: ASSET_TARGET, last_tool: 'http_request' }
    },
    {
      id: 'n-ev-ok',
      key: 'evidence:EV-42',
      type: 'evidence',
      label: 'http_request · 订单 42 返回 200',
      status: 'ok',
      data: {
        evidence_id: 'EV-42',
        tool: 'http_request',
        agent_id: 'sub1',
        target: ASSET_TARGET,
        ok: true
      }
    },
    {
      id: 'n-ev-err',
      key: 'evidence:EV-43',
      type: 'evidence',
      label: 'http_request 失败 · connect timeout',
      status: 'error',
      data: {
        evidence_id: 'EV-43',
        tool: 'http_request',
        agent_id: 'sub1',
        target: 'https://target.test/api/admin',
        ok: false,
        error: 'connect timeout'
      }
    },
    {
      id: 'n-hyp',
      key: 'hypothesis:H1',
      type: 'hypothesis',
      label: '普通用户可越权读取订单',
      status: 'open',
      data: {
        id: 'H1',
        claim: '普通用户可越权读取订单',
        dimension: 'authz',
        confidence: null,
        evidence_ids: ['EV-42']
      }
    },
    {
      id: 'n-finding',
      key: 'finding:F1',
      type: 'finding',
      label: '越权读取订单',
      status: 'confirmed',
      data: {
        id: 'F1',
        title: '越权读取订单',
        severity: 'high',
        verification_level: 'ai_confirmed',
        evidence_ids: ['EV-42']
      }
    }
  ],
  edges: [
    { id: 'e1', source: 'agent:main', target: 'intent:sub1', relation: 'spawned' },
    { id: 'e2', source: 'intent:sub1', target: 'agent:sub1', relation: 'assigned_to' },
    { id: 'e3', source: 'agent:sub1', target: 'evidence:EV-42', relation: 'produced' },
    { id: 'e4', source: `asset:${ASSET_TARGET}`, target: 'evidence:EV-42', relation: 'observed_by' }
  ]
}

function mountPanel(graph = GRAPH) {
  return mount(TaskGraphPanel, { props: { graph } })
}

function cardByLabel(wrapper, label) {
  return wrapper
    .findAll('[data-test="graph-node-card"]')
    .find((card) => card.find('[data-test="graph-node-label"]').text() === label)
}

describe('TaskGraphPanel 任务黑板图', () => {
  it('counts nodes by type and totals for nodes and edges', () => {
    const wrapper = mountPanel()

    expect(wrapper.find('[data-test="graph-panel"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="graph-total"]').text()).toContain('节点 8')
    expect(wrapper.find('[data-test="graph-total"]').text()).toContain('关系边 4')

    const countOf = (type) => wrapper.find(`[data-test="graph-type-count"][data-type="${type}"]`)
    const expected = [
      ['agent', '执行单元', '2'],
      ['intent', '意图', '1'],
      ['asset', '资产', '1'],
      ['hypothesis', '假设', '1'],
      ['evidence', '证据', '2'],
      ['finding', '发现', '1']
    ]
    for (const [type, label, count] of expected) {
      expect(countOf(type).exists()).toBe(true)
      expect(countOf(type).text()).toContain(label)
      expect(countOf(type).find('b').text()).toBe(count)
    }
  })

  it('shows the real status of agents and intents, with only running rows marked as current', () => {
    const wrapper = mountPanel()

    const rows = wrapper.findAll('[data-test="graph-status-row"]')
    expect(rows).toHaveLength(3)

    const rowByLabel = (label) => rows.find((row) => row.text().includes(label))
    const mainRow = rowByLabel('主执行单元 · supervisor')
    expect(mainRow.attributes('data-type')).toBe('agent')
    expect(mainRow.attributes('data-status')).toBe('running')
    expect(mainRow.text()).toContain('运行中')
    expect(mainRow.find('[data-test="graph-status-current"]').exists()).toBe(true)

    const intentRow = rowByLabel('检查订单接口越权')
    expect(intentRow.attributes('data-type')).toBe('intent')
    expect(intentRow.attributes('data-status')).toBe('running')
    expect(intentRow.text()).toContain('运行中')
    expect(intentRow.text()).toContain('执行单元：子执行单元 A')
    expect(intentRow.text()).toContain('角色：worker')
    expect(intentRow.find('[data-test="graph-status-current"]').exists()).toBe(true)

    const subRow = rowByLabel('子执行单元 A · worker')
    expect(subRow.attributes('data-type')).toBe('agent')
    expect(subRow.attributes('data-status')).toBe('done')
    expect(subRow.text()).toContain('已完成')
    expect(subRow.text()).not.toContain('运行中')
    expect(subRow.find('[data-test="graph-status-current"]').exists()).toBe(false)

    expect(wrapper.findAll('[data-test="graph-status-current"]')).toHaveLength(2)
  })

  it('lists asset nodes with their observed status and last tool', () => {
    const wrapper = mountPanel()

    const assets = wrapper.findAll('[data-test="graph-asset-row"]')
    expect(assets).toHaveLength(1)
    expect(assets[0].attributes('data-status')).toBe('observed')
    expect(assets[0].text()).toContain(ASSET_TARGET)
    expect(assets[0].text()).toContain('已观测')
    expect(assets[0].text()).toContain('最近工具：http_request')
  })

  it('groups node cards by type and renders label, status and key data', () => {
    const wrapper = mountPanel()

    const groups = wrapper.findAll('[data-test="graph-node-group"]')
    expect(groups.map((group) => group.attributes('data-type'))).toEqual([
      'agent',
      'intent',
      'asset',
      'hypothesis',
      'evidence',
      'finding'
    ])
    expect(groups[0].findAll('[data-test="graph-node-card"]')).toHaveLength(2)
    expect(groups[4].findAll('[data-test="graph-node-card"]')).toHaveLength(2)
    expect(wrapper.findAll('[data-test="graph-node-card"]')).toHaveLength(8)

    const mainCard = cardByLabel(wrapper, '主执行单元 · supervisor')
    expect(mainCard.attributes('data-type')).toBe('agent')
    expect(mainCard.attributes('data-status')).toBe('running')
    expect(mainCard.find('[data-test="graph-node-type"]').text()).toBe('执行单元')
    expect(mainCard.find('[data-test="graph-node-status"]').text()).toBe('运行中')
    expect(mainCard.text()).toContain('执行单元 ID')
    expect(mainCard.text()).toContain('main')
    expect(mainCard.text()).toContain('角色')
    expect(mainCard.text()).toContain('supervisor')

    const subCard = cardByLabel(wrapper, '子执行单元 A · worker')
    expect(subCard.attributes('data-status')).toBe('done')
    expect(subCard.find('[data-test="graph-node-status"]').text()).toBe('已完成')
    expect(subCard.text()).toContain('父执行单元')
    expect(subCard.text()).toContain('结果摘要')
    expect(subCard.text()).toContain('发现订单越权读取')

    const intentCard = cardByLabel(wrapper, '检查订单接口越权')
    expect(intentCard.attributes('data-type')).toBe('intent')
    expect(intentCard.find('[data-test="graph-node-status"]').text()).toBe('运行中')
    expect(intentCard.text()).toContain('任务说明')
    expect(intentCard.text()).toContain('子执行单元 A')
    expect(intentCard.text()).toContain('worker')

    const assetCard = cardByLabel(wrapper, ASSET_TARGET)
    expect(assetCard.attributes('data-type')).toBe('asset')
    expect(assetCard.find('[data-test="graph-node-status"]').text()).toBe('已观测')
    expect(assetCard.text()).toContain('最近工具')
    expect(assetCard.text()).toContain('http_request')

    const okEvidenceCard = cardByLabel(wrapper, 'http_request · 订单 42 返回 200')
    expect(okEvidenceCard.attributes('data-type')).toBe('evidence')
    expect(okEvidenceCard.find('[data-test="graph-node-status"]').text()).toBe('成功')
    expect(okEvidenceCard.text()).toContain('证据 ID')
    expect(okEvidenceCard.text()).toContain('EV-42')
    expect(okEvidenceCard.text()).toContain('执行单元')
    expect(okEvidenceCard.text()).toContain('sub1')
    expect(okEvidenceCard.text()).toContain('工具结果')
    expect(okEvidenceCard.text()).toContain('成功')

    const failedEvidenceCard = cardByLabel(wrapper, 'http_request 失败 · connect timeout')
    expect(failedEvidenceCard.attributes('data-status')).toBe('error')
    expect(failedEvidenceCard.find('[data-test="graph-node-status"]').text()).toBe('失败')
    expect(failedEvidenceCard.text()).toContain('工具结果')
    expect(failedEvidenceCard.text()).toContain('失败')
    expect(failedEvidenceCard.text()).toContain('错误')
    expect(failedEvidenceCard.text()).toContain('connect timeout')

    const hypothesisCard = cardByLabel(wrapper, '普通用户可越权读取订单')
    expect(hypothesisCard.attributes('data-type')).toBe('hypothesis')
    expect(hypothesisCard.find('[data-test="graph-node-status"]').text()).toBe('待验证')
    expect(hypothesisCard.text()).toContain('维度')
    expect(hypothesisCard.text()).toContain('authz')
    expect(hypothesisCard.text()).toContain('EV-42')
    // confidence 为 null 时不编造置信度。
    expect(hypothesisCard.text()).not.toContain('置信度')

    const findingCard = cardByLabel(wrapper, '越权读取订单')
    expect(findingCard.attributes('data-type')).toBe('finding')
    expect(findingCard.find('[data-test="graph-node-status"]').text()).toBe('已确认')
    expect(findingCard.text()).toContain('严重级别')
    expect(findingCard.text()).toContain('high')
    expect(findingCard.text()).toContain('验证级别')
    expect(findingCard.text()).toContain('ai_confirmed')
    expect(findingCard.text()).toContain('EV-42')
  })

  it('renders readable edges as source relation target using node labels', () => {
    const wrapper = mountPanel()

    const edges = wrapper.findAll('[data-test="graph-edge"]')
    expect(edges).toHaveLength(4)
    const edgeOf = (relation) => edges.find((edge) => edge.attributes('data-relation') === relation)

    const spawned = edgeOf('spawned')
    expect(spawned.attributes('data-unresolved')).toBe('false')
    expect(spawned.text()).toContain('主执行单元 · supervisor')
    expect(spawned.text()).toContain('派生')
    expect(spawned.text()).toContain('spawned')
    expect(spawned.text()).toContain('检查订单接口越权')
    expect(spawned.text()).not.toContain('agent:main')
    expect(spawned.text().indexOf('主执行单元 · supervisor')).toBeLessThan(spawned.text().indexOf('派生'))
    expect(spawned.text().indexOf('派生')).toBeLessThan(spawned.text().indexOf('检查订单接口越权'))

    const assigned = edgeOf('assigned_to')
    expect(assigned.text()).toContain('检查订单接口越权')
    expect(assigned.text()).toContain('指派给')
    expect(assigned.text()).toContain('assigned_to')
    expect(assigned.text()).toContain('子执行单元 A · worker')
    expect(assigned.text()).not.toContain('agent:sub1')

    const produced = edgeOf('produced')
    expect(produced.text()).toContain('子执行单元 A · worker')
    expect(produced.text()).toContain('产出')
    expect(produced.text()).toContain('produced')
    expect(produced.text()).toContain('http_request · 订单 42 返回 200')
    expect(produced.text()).not.toContain('evidence:EV-42')

    const observed = edgeOf('observed_by')
    expect(observed.text()).toContain(ASSET_TARGET)
    expect(observed.text()).toContain('被观测')
    expect(observed.text()).toContain('observed_by')
    expect(observed.text()).toContain('http_request · 订单 42 返回 200')
    expect(observed.text()).not.toContain('asset:')
  })

  it('shows the empty hint when the graph has no nodes or edges', () => {
    const wrapper = mountPanel({ nodes: [], edges: [] })

    expect(wrapper.find('[data-test="graph-empty"]').text()).toBe('暂无任务黑板节点')
    expect(wrapper.find('[data-test="graph-type-count"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="graph-status-row"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="graph-asset-row"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="graph-node-card"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="graph-edge"]').exists()).toBe(false)
  })

  it('shows the empty hint when the graph prop is missing', () => {
    const wrapper = mount(TaskGraphPanel)

    expect(wrapper.find('[data-test="graph-empty"]').text()).toBe('暂无任务黑板节点')
    expect(wrapper.find('[data-test="graph-edge"]').exists()).toBe(false)
  })

  it('keeps unknown or missing statuses verbatim instead of inventing a state', () => {
    const wrapper = mountPanel({
      nodes: [
        {
          id: 'x1',
          key: 'agent:x1',
          type: 'agent',
          label: '异常执行单元',
          status: 'mystery_state',
          data: { agent_id: 'x1', role: 'worker' }
        },
        {
          id: 'x2',
          key: 'evidence:x2',
          type: 'evidence',
          label: '状态缺失证据',
          status: null,
          data: JSON.stringify({ evidence_id: 'x2', tool: 'http_request', ok: null })
        }
      ],
      edges: []
    })

    const unknownCard = cardByLabel(wrapper, '异常执行单元')
    expect(unknownCard.attributes('data-status')).toBe('mystery_state')
    expect(unknownCard.find('[data-test="graph-node-status"]').text()).toBe('mystery_state')
    expect(unknownCard.text()).not.toContain('运行中')
    expect(unknownCard.text()).not.toContain('已完成')

    const missingCard = cardByLabel(wrapper, '状态缺失证据')
    expect(missingCard.attributes('data-status')).toBe('')
    expect(missingCard.find('[data-test="graph-node-status"]').text()).toBe('状态未记录')
    expect(missingCard.text()).not.toContain('成功')
    expect(missingCard.text()).not.toContain('失败')
    // data 以 JSON 字符串返回时仍能读出关键字段；ok 为 null 时不显示工具结果。
    expect(missingCard.text()).toContain('http_request')
    expect(missingCard.text()).toContain('证据 ID')
    expect(missingCard.text()).not.toContain('工具结果')

    const statusRow = wrapper.find('[data-test="graph-status-row"]')
    expect(statusRow.attributes('data-status')).toBe('mystery_state')
    expect(statusRow.text()).toContain('mystery_state')
    expect(statusRow.classes()).not.toContain('is-active')
    expect(wrapper.find('[data-test="graph-status-current"]').exists()).toBe(false)
  })

  it('keeps edges whose endpoints are absent from the node list', () => {
    const wrapper = mountPanel({
      nodes: [],
      edges: [{ id: 'e-ghost', source: 'agent:ghost', target: 'evidence:EV-404', relation: 'produced' }]
    })

    expect(wrapper.find('[data-test="graph-empty"]').exists()).toBe(false)
    const edge = wrapper.find('[data-test="graph-edge"]')
    expect(edge.exists()).toBe(true)
    expect(edge.attributes('data-relation')).toBe('produced')
    expect(edge.attributes('data-unresolved')).toBe('true')
    expect(edge.text()).toContain('agent:ghost')
    expect(edge.text()).toContain('未登记节点')
    expect(edge.text()).toContain('产出')
    expect(edge.text()).toContain('evidence:EV-404')
    expect(wrapper.find('[data-test="graph-status-empty"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="graph-assets-empty"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="graph-nodes-empty"]').exists()).toBe(true)
    expect(wrapper.findAll('[data-test="graph-node-card"]')).toHaveLength(0)
  })
})
