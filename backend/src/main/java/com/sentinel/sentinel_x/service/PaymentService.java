package com.sentinel.sentinel_x.service;

import com.sentinel.sentinel_x.entity.PaymentOrder;

import java.math.BigDecimal;

/**
 * 充值订单服务（商业化）。
 *
 * 渠道接入状态（代码层已就绪，等商户资质/备案审核通过后由运维配置真实参数）：
 * - 微信支付 / 支付宝：createOrder 生成平台订单并返回 payUrl=null；
 *   真实"下单→唤起支付"由渠道 SDK 实现时填充（见 impl 中 CHANNEL_NOT_READY 标注）；
 * - 回调：/api/payment/callback/{channel} 已就绪，HMAC-SHA256 验签，
 *   密钥经 ai.payment.callback-key（环境变量）注入，未配置时拒绝所有回调；
 * - 模拟支付：ai.payment.mock-enabled=true 时可用（开发/演示联调）。
 */
public interface PaymentService {

    /** 充值积分兑换汇率（积分/元） */
    BigDecimal creditsPerYuan();

    /** 创建充值订单（channel: wechat/alipay；真实支付链接由渠道接入后返回） */
    PaymentOrder createOrder(Long userId, String channel, BigDecimal amount);

    /**
     * 处理渠道回调：验签 → 幂等落账（created → paid → 钱包入账）。
     *
     * @param channel   wechat/alipay
     * @param payload   渠道通知原文（JSON）
     * @param signature 渠道签名（Header 原样传入）
     * @return 处理结果说明（供渠道 ack）
     */
    String handleCallback(String channel, String payload, String signature);

    /** 开发/演示模拟支付：仅 ai.payment.mock-enabled=true 时可用 */
    PaymentOrder mockPay(Long userId, String outTradeNo);

    /** 查询当前用户订单列表（时间倒序，上限 50 条） */
    java.util.List<PaymentOrder> listMyOrders(Long userId);
}
