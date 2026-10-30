// Finding API（JWT 鉴权，走 /api/finding）
import request from '@/utils/request'

const BASE = '/finding'

export function listFindings(taskId, params = {}) {
  return request.get(`${BASE}/${taskId}`, { params })
}

export function pageFindings(taskId, params = {}) {
  return request.get(`${BASE}/${taskId}/page`, { params })
}

export function getFinding(taskId, id) {
  return request.get(`${BASE}/${taskId}/${id}`)
}

export function transitionFinding(taskId, id, toStatus) {
  return request.post(`${BASE}/${taskId}/${id}/transition`, { toStatus })
}