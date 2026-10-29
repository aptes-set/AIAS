// 会话管理 API（JWT 认证，走 /api/ai-session）
const BASE = '/api/ai-session'

function authHeader() {
  const token = sessionStorage.getItem('access_token')
  return token ? { Authorization: `Bearer ${token}` } : {}
}

async function request(method, path, body) {
  const resp = await fetch(`${BASE}${path}`, {
    method,
    headers: { 'Content-Type': 'application/json', ...authHeader() },
    body: body ? JSON.stringify(body) : undefined,
  })
  const data = await resp.json()
  if (data.code !== 200) throw new Error(data.message || 'request failed')
  return data.data
}

export function listSessions() {
  return request('GET', '')
}

export function createSession(payload) {
  return request('POST', '', payload)
}

export function updateSession(sessionId, payload) {
  return request('PUT', `/${encodeURIComponent(sessionId)}`, payload)
}

export function deleteSession(sessionId) {
  return request('DELETE', `/${encodeURIComponent(sessionId)}`)
}

export function verifySession(sessionId) {
  return request('POST', `/${encodeURIComponent(sessionId)}/verify`)
}
