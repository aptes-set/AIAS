import request from '@/utils/request'

export const researchApi = {
  capabilities: () => request.get('/research/capabilities'),
  surface: (body) => request.post('/research/surface', body),
  taint: (body) => request.post('/research/taint', body),
  patchDiff: (body) => request.post('/research/patch-diff', body),
  plan: (body) => request.post('/research/plan', body),
  campaign: (body) => request.post('/research/campaign', body, { timeout: 180000 }),
  chain: (body) => request.post('/research/chain', body),
  intent: (body) => request.post('/research/intent/analyze', body)
}

export function unwrap(res) {
  const payload = res?.data ?? res
  if (payload && typeof payload === 'object' && 'code' in payload && payload.code !== 200) {
    throw new Error(payload.message || `请求失败（${payload.code}）`)
  }
  return payload?.data ?? payload
}
