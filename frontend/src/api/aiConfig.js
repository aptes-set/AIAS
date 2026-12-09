import request from '@/utils/request'

const BASE = '/user/ai-config'

/** BYOK provider 下拉。value 与后端 providers 目录一致。 */
export const AI_PROVIDERS = [
  { value: 'deepseek', label: 'DeepSeek' },
  { value: 'openai', label: 'OpenAI' },
  { value: 'qwen', label: '通义千问' },
  { value: 'claude', label: 'Claude' },
  { value: 'local', label: '本地 / 自建' }
]

export function providerLabel(value) {
  const hit = AI_PROVIDERS.find((item) => item.value === value)
  return hit ? hit.label : value || '—'
}

/** gateway 默认地址提示，仅用于占位符，不写入任何配置。 */
export const PROVIDER_HINTS = {
  deepseek: { baseUrl: 'https://api.deepseek.com', model: 'deepseek-chat' },
  openai: { baseUrl: 'https://api.openai.com/v1', model: 'gpt-4o-mini' },
  qwen: { baseUrl: 'https://dashscope.aliyuncs.com/compatible-mode/v1', model: 'qwen-plus' },
  claude: { baseUrl: 'https://api.anthropic.com', model: 'claude-sonnet-4' },
  local: { baseUrl: 'http://127.0.0.1:11434/v1', model: 'qwen2.5:7b' }
}

/**
 * 当前用户的 AI 配置列表。
 * 契约：List<{ id, provider, baseUrl, model, enabled, isDefault }>
 * 后端永不下发 apiKey / apiKeyEnc，前端只能展示掩码态。
 */
export function listAiConfigs(config = {}) {
  return request.get(BASE, config)
}

/**
 * 保存（新增或按 provider 覆盖）。
 * 契约入参：{ provider, apiKey?, baseUrl, model, enabled, isDefault }
 * 更新时 apiKey 传空表示不修改。
 */
export function saveAiConfig(payload) {
  return request.post(BASE, payload)
}

/** 设为当前用户默认 provider：PUT /api/user/ai-config/{id}/default。 */
export function setDefaultAiConfig(id) {
  return request.put(`${BASE}/${id}/default`)
}

export function deleteAiConfig(id) {
  return request.delete(`${BASE}/${id}`)
}

/**
 * 模型目录（登录即可访问）。用作「测试连通」的轻量探针：
 * 能拿到目录说明鉴权链路与 AI 网关可用，真正的 provider 校验仍由后端完成。
 */
export function listAiModels(config = {}) {
  return request.get('/ai/models', config)
}
