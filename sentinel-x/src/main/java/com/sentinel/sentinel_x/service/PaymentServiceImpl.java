package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.core.conditions.update.LambdaUpdateWrapper;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.entity.PaymentOrder;
import com.sentinel.sentinel_x.entity.WalletTransaction;
import com.sentinel.sentinel_x.mapper.PaymentOrderMapper;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import java.math.BigDecimal;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.LocalDateTime;
import java.util.List;
import java.util.Set;
import java.util.concurrent.ThreadLocalRandom;

/**
 * 充值订单实现：订单状态机 created → paid 由唯一入口 markPaidAndCredit
 * 驱动（条件更新保证幂等，重复回调不会重复入账）。
 *
 * 真实渠道（微信/支付宝）接入点：本类仅完成「订单 + 回调验签 + 落账」的
 * 平台侧通用逻辑；渠道 SDK 的下单/证书/验签细节在商户审核通过后于
 * handleCallback 的验签环节替换（统一入口已预留 signature 参数）。
 */
@Slf4j
@Service
public class PaymentServiceImpl implements PaymentService {

    private static final Set<String> REAL_CHANNELS = Set.of(
            PaymentOrder.CHANNEL_WECHAT, PaymentOrder.CHANNEL_ALIPAY);

    private final PaymentOrderMapper orderMapper;
    private final WalletService walletService;
    private final ObjectMapper objectMapper;
    private final BigDecimal creditsPerYuan;
    private final boolean mockEnabled;
    private final String callbackKey;

    public PaymentServiceImpl(PaymentOrderMapper orderMapper,
                              WalletService walletService,
                              ObjectMapper objectMapper,
                              @Value("${ai.payment.credits-per-yuan:10}") BigDecimal creditsPerYuan,
                              @Value("${ai.payment.mock-enabled:true}") boolean mockEnabled,
                              @Value("${ai.payment.callback-key:}") String callbackKey) {
        this.orderMapper = orderMapper;
        this.walletService = walletService;
        this.objectMapper = objectMapper;
        this.creditsPerYuan = creditsPerYuan;
        this.mockEnabled = mockEnabled;
        this.callbackKey = callbackKey;
    }

    @Override
    public BigDecimal creditsPerYuan() {
        return creditsPerYuan;
    }

    @Override
    public PaymentOrder createOrder(Long userId, String channel, BigDecimal amount) {
        if (channel == null || !(REAL_CHANNELS.contains(channel)
                || (PaymentOrder.CHANNEL_MOCK.equals(channel) && mockEnabled))) {
            throw new BusinessException(ErrorCode.PAYMENT_ERROR, "暂不支持的支付渠道: " + channel);
        }
        if (amount == null || amount.compareTo(BigDecimal.ZERO) <= 0
                || amount.compareTo(new BigDecimal("50000")) > 0) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "充值金额不合法");
        }
        PaymentOrder order = new PaymentOrder();
        order.setOutTradeNo(newTradeNo());
        order.setUserId(userId);
        order.setChannel(channel);
        order.setAmount(amount);
        order.setCredits(amount.multiply(creditsPerYuan));
        order.setStatus(PaymentOrder.STATUS_CREATED);
        orderMapper.insert(order);
        log.info("充值订单已创建：user={}, order={}, channel={}, amount={}元 → {}积分",
                userId, order.getOutTradeNo(), channel, amount, order.getCredits());
        if (REAL_CHANNELS.contains(channel)) {
            // CHANNEL_NOT_READY：微信/支付宝商户审核通过后，此处接入渠道统一下单 API，
            // 将返回的 prepay/qr_code 填入订单并透出 payUrl；当前仅生成平台侧订单。
            log.info("渠道 {} 商户参数未配置，订单 {} 仅落库（等待接入渠道下单）", channel, order.getOutTradeNo());
        }
        return order;
    }

    @Override
    public String handleCallback(String channel, String payload, String signature) {
        if (!REAL_CHANNELS.contains(channel)) {
            throw new BusinessException(ErrorCode.PAYMENT_ERROR, "未知支付渠道: " + channel);
        }
        if (callbackKey == null || callbackKey.isBlank()) {
            // 未配置密钥 = 未接入真实渠道：拒绝一切回调，防止伪造
            log.warn("收到 {} 回调但支付渠道未配置，已拒绝", channel);
            throw new BusinessException(ErrorCode.PAYMENT_ERROR, "支付渠道未配置");
        }
        if (!verifySignature(payload, signature)) {
            log.warn("支付回调验签失败：channel={}", channel);
            throw new BusinessException(ErrorCode.PAYMENT_ERROR, "回调验签失败");
        }
        try {
            JsonNode body = objectMapper.readTree(payload == null ? "" : payload);
            String outTradeNo = body.path("out_trade_no").asText("");
            String channelTradeNo = body.path("channel_trade_no").asText("");
            boolean paid = "success".equalsIgnoreCase(body.path("trade_status").asText(""));
            if (!paid) {
                markFailed(outTradeNo);
                return "ignored";
            }
            markPaidAndCredit(outTradeNo, channelTradeNo);
            return "success";
        } catch (BusinessException e) {
            throw e;
        } catch (Exception e) {
            log.error("支付回调处理异常：channel={}", channel, e);
            throw new BusinessException(ErrorCode.PAYMENT_ERROR, "回调处理失败");
        }
    }

    @Override
    @Transactional(rollbackFor = Exception.class)
    public PaymentOrder mockPay(Long userId, String outTradeNo) {
        if (!mockEnabled) {
            throw new BusinessException(ErrorCode.PAYMENT_ERROR, "模拟支付未开启");
        }
        PaymentOrder order = orderMapper.selectOne(new LambdaQueryWrapper<PaymentOrder>()
                .eq(PaymentOrder::getOutTradeNo, outTradeNo));
        if (order == null || !order.getUserId().equals(userId)) {
            throw new BusinessException(ErrorCode.ORDER_ERROR, "订单不存在");
        }
        if (!PaymentOrder.STATUS_CREATED.equals(order.getStatus())) {
            throw new BusinessException(ErrorCode.ORDER_ERROR, "订单状态不允许支付");
        }
        markPaidAndCredit(outTradeNo, "MOCK-" + System.currentTimeMillis());
        return orderMapper.selectOne(new LambdaQueryWrapper<PaymentOrder>()
                .eq(PaymentOrder::getOutTradeNo, outTradeNo));
    }

    @Override
    public List<PaymentOrder> listMyOrders(Long userId) {
        return orderMapper.selectList(new LambdaQueryWrapper<PaymentOrder>()
                .eq(PaymentOrder::getUserId, userId)
                .orderByDesc(PaymentOrder::getCreateTime)
                .last("LIMIT 50"));
    }

    /** 幂等落账：仅 created → paid 单向流转，重复回调零副作用 */
    private void markPaidAndCredit(String outTradeNo, String channelTradeNo) {
        PaymentOrder order = orderMapper.selectOne(new LambdaQueryWrapper<PaymentOrder>()
                .eq(PaymentOrder::getOutTradeNo, outTradeNo));
        if (order == null) {
            throw new BusinessException(ErrorCode.ORDER_ERROR, "订单不存在: " + outTradeNo);
        }
        int updated = orderMapper.update(null, new LambdaUpdateWrapper<PaymentOrder>()
                .eq(PaymentOrder::getOutTradeNo, outTradeNo)
                .eq(PaymentOrder::getStatus, PaymentOrder.STATUS_CREATED)
                .set(PaymentOrder::getStatus, PaymentOrder.STATUS_PAID)
                .set(PaymentOrder::getPaymentTime, LocalDateTime.now())
                .set(PaymentOrder::getChannelTradeNo, channelTradeNo));
        if (updated == 0) {
            log.info("订单 {} 已非 created 状态，重复通知忽略（幂等）", outTradeNo);
            return;
        }
        walletService.credit(order.getUserId(), order.getCredits(),
                WalletTransaction.TYPE_RECHARGE, "order", outTradeNo,
                "充值 " + order.getAmount() + " 元（" + order.getChannel() + "）");
        log.info("订单 {} 支付完成：user={} 到账 {} 积分", outTradeNo, order.getUserId(), order.getCredits());
    }

    private void markFailed(String outTradeNo) {
        orderMapper.update(null, new LambdaUpdateWrapper<PaymentOrder>()
                .eq(PaymentOrder::getOutTradeNo, outTradeNo)
                .eq(PaymentOrder::getStatus, PaymentOrder.STATUS_CREATED)
                .set(PaymentOrder::getStatus, PaymentOrder.STATUS_FAILED));
    }

    /** HMAC-SHA256 验签：signature = hex(hmac_sha256(callbackKey, payload 原文)) */
    private boolean verifySignature(String payload, String signature) {
        if (payload == null || signature == null || signature.isBlank()) {
            return false;
        }
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(callbackKey.getBytes(StandardCharsets.UTF_8), "HmacSHA256"));
            byte[] expected = mac.doFinal(payload.getBytes(StandardCharsets.UTF_8));
            byte[] provided = hexToBytes(signature.trim());
            return MessageDigest.isEqual(expected, provided);
        } catch (Exception e) {
            log.warn("回调验签计算异常: {}", e.getMessage());
            return false;
        }
    }

    private byte[] hexToBytes(String hex) {
        int len = hex.length();
        byte[] out = new byte[len / 2];
        for (int i = 0; i < out.length; i++) {
            out[i] = (byte) Integer.parseInt(hex.substring(i * 2, i * 2 + 2), 16);
        }
        return out;
    }

    /** 商户订单号：SN + 时间戳 + 4 位随机，全局唯一由唯一键兜底 */
    private String newTradeNo() {
        return "SN" + System.currentTimeMillis()
                + String.format("%04d", ThreadLocalRandom.current().nextInt(10000));
    }
}
