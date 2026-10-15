/**
 * AI 模型目录 API（BYOK 模式，不再涉及积分/钱包）。
 * 后端：/api/ai/models（AiModelController）。
 */
import request from '@/utils/request'

/** 可选 AI 模型列表 */
export function fetchAiModels() {
  return request.get('/ai/models')
}
