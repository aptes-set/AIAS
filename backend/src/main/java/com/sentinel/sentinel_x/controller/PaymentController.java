package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.service.PaymentService;
import lombok.extern.slf4j.Slf4j;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/**
 * 支付回调（AI 商业化）：
 * - /api/payment/callback/{channel} 在 SecurityConfig 中放行（渠道服务器无登录态）；
 * - 验签使用 ai.payment.callback-key（HMAC-SHA256），未配置密钥时拒绝全部回调；
 * - 微信/支付宝商户审核通过后，若渠道要求专属验签/应答格式，仅需替换本控制器
 *   的应答组装（落账逻辑统一在 PaymentService.handleCallback，已幂等）。
 */
@Slf4j
@RestController
@RequestMapping("/api/payment")
public class PaymentController {

    private final PaymentService paymentService;

    public PaymentController(PaymentService paymentService) {
        this.paymentService = paymentService;
    }

    @PostMapping("/callback/{channel}")
    public Map<String, String> callback(@PathVariable String channel,
                                        @RequestBody String rawBody,
                                        @RequestHeader(value = "X-Signature", required = false) String signature) {
        String result = paymentService.handleCallback(channel, rawBody, signature);
        // 渠道约定应答：成功处理返回 success，渠道停止重试
        return Map.of("result", result);
    }
}
