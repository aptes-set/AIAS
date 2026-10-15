/**
 * 用户 AI 配置（BYOK）：用户自备 API Key。
 * 后端：/api/user/ai-config（UserAiConfigController）。
 */
import request from '@/utils/request'

export function listUserAiConfigs() {
  return request.get('/user/ai-config')
}

export function saveUserAiConfig(data) {
  return request.post('/user/ai-config', data)
}

export function deleteUserAiConfig(id) {
  return request.delete(`/user/ai-config/${id}`)
}

export function setDefaultUserAiConfig(id) {
  return request.put(`/user/ai-config/${id}/default`)
}
