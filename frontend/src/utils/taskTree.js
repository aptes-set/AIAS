function nullableNumber(value) {
  if (value === null || value === undefined || value === '') return null
  const number = Number(value)
  return Number.isFinite(number) ? number : null
}

export function toTreeGraph(tree) {
  const hypotheses = Array.isArray(tree?.hypotheses) ? tree.hypotheses : []
  if (!hypotheses.length) return { nodes: [], edges: [], source: 'persisted' }
  const depthOf = (node, seen = new Set()) => {
    if (!node.parent_id || seen.has(node.id)) return 0
    seen.add(node.id)
    const parent = hypotheses.find((item) => item.id === node.parent_id)
    return parent ? 1 + depthOf(parent, seen) : 0
  }
  const nodes = hypotheses.map((item, index) => ({
    nodeId: item.id || `h-${index}`,
    nodeType: item.dimension || 'hypothesis',
    label: item.claim || item.id,
    claim: item.claim || '',
    confidence: nullableNumber(item.confidence),
    evidenceCount: Array.isArray(item.evidence_ids)
      ? item.evidence_ids.length
      : (nullableNumber(item.evidenceCount ?? item.evidence_count)),
    contentPreview: item.claim || '',
    depth: depthOf(item),
    status: {
      open: 'pending',
      verifying: 'running',
      verified: 'confirmed',
      rejected: 'dead',
      dead: 'dead'
    }[item.status] || item.status || 'pending'
  }))
  const edges = hypotheses
    .filter((item) => item.parent_id && nodes.some((n) => n.nodeId === item.parent_id))
    .map((item, index) => ({
      from: item.parent_id,
      to: item.id || `h-${index}`
    }))
  return { nodes, edges, source: 'persisted' }
}
