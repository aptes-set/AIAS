import request from '@/utils/request'

const BASE = '/v1/auth'

export function listAuthAdapters() {
  return request.get(`${BASE}/adapters`)
}

export function createAuthChallenge(adapterId) {
  return request.post(`${BASE}/challenge`, { adapter_id: adapterId })
}

export function sendAuthCode(adapterId, values) {
  return request.post(`${BASE}/send-code`, { adapter_id: adapterId, values })
}

export function submitAuth(adapterId, values) {
  return request.post(`${BASE}/submit`, { adapter_id: adapterId, values })
}
