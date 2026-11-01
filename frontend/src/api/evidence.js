// 证据查询 API（JWT 认证，走 /api/evidence）
const BASE = '/api/evidence'

function authHeader() {
  const token = sessionStorage.getItem('access_token')
  return token ? { Authorization: `Bearer ${token}` } : {}
}

export async function listHttpExchange({ taskId, sessionId, label, page = 1, size = 20 } = {}) {
  const p = new URLSearchParams()
  if (taskId != null) p.set('taskId', taskId)
  if (sessionId) p.set('sessionId', sessionId)
  if (label) p.set('label', label)
  p.set('page', page)
  p.set('size', size)
  const resp = await fetch(`${BASE}/http-exchange?${p.toString()}`, { headers: authHeader() })
  const data = await resp.json()
  if (data.code !== 200) throw new Error(data.message || 'request failed')
  return data.data
}

export async function getHttpExchange(id) {
  const resp = await fetch(`${BASE}/http-exchange/${id}`, { headers: authHeader() })
  const data = await resp.json()
  if (data.code !== 200) throw new Error(data.message || 'request failed')
  return data.data
}
