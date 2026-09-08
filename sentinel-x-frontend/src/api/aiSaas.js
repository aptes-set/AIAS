/**
 * AI 商业化（SaaS）API：模型目录 / 钱包余额 / 充值 / 流水。
 * 后端：/api/ai/models（AiModelController）、/api/wallet/**（WalletController）。
 */
import request from '@/utils/request'

/** 可选 AI 模型列表（含单价） + 当前余额 */
export function fetchAiModels() {
    return request.get('/ai/models')
}

/** 钱包余额 + 充值汇率 */
export function fetchWalletBalance() {
    return request.get('/wallet/balance')
}

/** 钱包流水（充值/消费/退款/赠送，时间倒序） */
export function fetchWalletTransactions(page = 1, size = 20) {
    return request.get('/wallet/transactions', { params: { page, size } })
}

/** 充值下单（channel: wechat/alipay；商户接入前返回平台侧订单） */
export function createRechargeOrder(channel, amount) {
    return request.post('/wallet/recharge', { channel, amount })
}

/** 开发/演示模拟支付（生产环境后端开关关闭后不可用） */
export function mockPay(outTradeNo) {
    return request.post('/wallet/mock-pay', { outTradeNo })
}

/**
 * 预计积分消耗（模型单价 × 经验系数）：仅用于下单前展示估算值，
 * 实际扣减以后端真实 token 计量为准（响应 billing.creditsCharged）。
 */
export function estimateCredits(pricePer1k, estimatedTokens = 2000) {
    const price = Number(pricePer1k || 0)
    return Math.max(0, Math.round(price * (estimatedTokens / 1000) * 100) / 100)
}
