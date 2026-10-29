// CP-9 · 9.2 分支图组件测试：节点/边渲染、状态样式、节点详情展开
import { describe, it, expect } from 'vitest'
import { mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'
import BranchDag from '@/components/BranchDag.vue'

const graph = {
  source: 'persisted',
  stats: { total: 2, confirmed: 1, needs_human: 1, max_depth: 1 },
  branch_stats: { total: 2, success: 1, fail: 0, uncertain: 1 },
  nodes: [
    {
      nodeId: 'n1',
      nodeType: 'fact',
      status: 'confirmed',
      depth: 0,
      contentPreview: 'recon 完成',
      parentIds: [],
      branches: [],
      branchSummary: { total: 0, success: 0, fail: 0, uncertain: 0 },
    },
    {
      nodeId: 'n2',
      nodeType: 'intent',
      status: 'needs_human',
      depth: 1,
      contentPreview: 'IDOR 越权验证',
      parentIds: ['n1'],
      confidence: 0.9,
      findingIds: [],
      branches: [
        {
          branch_id: 'br-1',
          branch_type: 'authz',
          local_verdict: 'uncertain',
          hypothesis: '攻击者可读取他人订单',
          confidence: 0.5,
          evidence_ref: 'ex-1',
          notes: '缺少归属标记',
        },
      ],
      branchSummary: { total: 1, success: 0, fail: 0, uncertain: 1 },
    },
  ],
  edges: [{ from: 'n1', to: 'n2' }],
  attack_chain: {
    summary: 'initial-access(sqli) → execution(file_upload)',
    confidence: 0.8,
    steps: [{ step: 1, vuln_type: 'sqli' }, { step: 2, vuln_type: 'file_upload' }],
  },
}

function mountDag(props = { graph }) {
  return mount(BranchDag, {
    props,
    global: { plugins: [ElementPlus] },
  })
}

describe('BranchDag', () => {
  it('renders empty state when no nodes', () => {
    const w = mountDag({ graph: { nodes: [], edges: [] } })
    expect(w.text()).toContain('暂无 DAG')
  })

  it('renders nodes, edges and stats', () => {
    const w = mountDag()
    expect(w.findAll('g.node')).toHaveLength(2)
    expect(w.findAll('path.edge')).toHaveLength(1)
    expect(w.text()).toContain('节点 2')
    expect(w.text()).toContain('分支 2')
    expect(w.text()).toContain('待人工')
  })

  it('shows branch detail after clicking a node', async () => {
    const w = mountDag()
    await w.findAll('g.node')[1].trigger('click')
    expect(w.text()).toContain('攻击者可读取他人订单')
    expect(w.text()).toContain('ex-1')
    expect(w.text()).toContain('缺少归属标记')
  })

  it('toggles detail off on second click', async () => {
    const w = mountDag()
    const node = w.findAll('g.node')[1]
    await node.trigger('click')
    expect(w.text()).toContain('攻击者可读取他人订单')
    await node.trigger('click')
    expect(w.text()).not.toContain('攻击者可读取他人订单')
  })

  it('renders attack chain summary when present', () => {
    const w = mountDag()
    expect(w.text()).toContain('攻击链')
    expect(w.text()).toContain('initial-access(sqli)')
    expect(w.text()).toContain('置信度 80%')
  })

  it('renders unavailable source label', () => {
    const w = mountDag({ graph: { source: 'unavailable', nodes: [], edges: [] } })
    expect(w.text()).toContain('暂无 DAG')
  })
})
