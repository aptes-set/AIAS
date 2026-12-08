import { describe, expect, it } from 'vitest'
import { toTreeGraph } from '@/utils/taskTree'

describe('taskTree', () => {
  it('maps persisted hypotheses and parent edges', () => {
    const graph = toTreeGraph({
      hypotheses: [
        { id: 'root', claim: 'root', status: 'open', confidence: 0.5 },
        { id: 'child', parent_id: 'root', claim: 'child', status: 'verifying', confidence: 0.7 }
      ]
    })
    expect(graph.nodes).toHaveLength(2)
    expect(graph.nodes[1].status).toBe('running')
    expect(graph.nodes[1].depth).toBe(1)
    expect(graph.edges).toEqual([{ from: 'root', to: 'child' }])
  })

  it('returns a stable empty graph', () => {
    expect(toTreeGraph({})).toEqual({ nodes: [], edges: [], source: 'persisted' })
  })
})
