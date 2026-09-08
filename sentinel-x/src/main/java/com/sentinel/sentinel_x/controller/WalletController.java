package com.sentinel.sentinel_x.controller;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.entity.PaymentOrder;
import com.sentinel.sentinel_x.entity.UserWallet;
import com.sentinel.sentinel_x.entity.WalletTransaction;
import com.sentinel.sentinel_x.service.PaymentService;
import com.sentinel.sentinel_x.service.UserAccountService;
import com.sentinel.sentinel_x.service.WalletService;
import jakarta.validation.Valid;
import jakarta.validation.constraints.DecimalMax;
import jakarta.validation.constraints.DecimalMin;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import lombok.Data;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.validation.annotation.Validated;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.math.BigDecimal;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * 钱包与充值（AI 商业化）：余额 / 流水 / 充值下单 / 模拟支付。
 * 全部接口仅登录用户可访问（/api/wallet/** 未在 SecurityConfig 放行）。
 */
@RestController
@RequestMapping("/api/wallet")
@Validated
public class WalletController {

    private final WalletService walletService;
    private final PaymentService paymentService;
    private final UserAccountService userAccountService;

    public WalletController(WalletService walletService,
                            PaymentService paymentService,
                            UserAccountService userAccountService) {
        this.walletService = walletService;
        this.paymentService = paymentService;
        this.userAccountService = userAccountService;
    }

    /** 余额 + 充值汇率（前端用户中心/模型选择页展示） */
    @GetMapping("/balance")
    public Result<Map<String, Object>> balance() {
        UserWallet wallet = walletService.getOrCreateWallet(currentUserId());
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("balance", wallet.getBalance());
        data.put("totalCharged", wallet.getTotalCharged());
        data.put("totalConsumed", wallet.getTotalConsumed());
        data.put("creditsPerYuan", paymentService.creditsPerYuan());
        return Result.success(data);
    }

    /** 充值下单：返回订单信息（真实渠道接入前不含 payUrl，仅平台侧订单） */
    @PostMapping("/recharge")
    public Result<Map<String, Object>> recharge(@Valid @RequestBody RechargeRequest request) {
        PaymentOrder order = paymentService.createOrder(
                currentUserId(), request.getChannel(), request.getAmount());
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("outTradeNo", order.getOutTradeNo());
        data.put("channel", order.getChannel());
        data.put("amount", order.getAmount());
        data.put("credits", order.getCredits());
        data.put("status", order.getStatus());
        return Result.success(data);
    }

    /** 开发/演示模拟支付（生产环境 ai.payment.mock-enabled=false 后不可用） */
    @PostMapping("/mock-pay")
    public Result<Map<String, Object>> mockPay(@Valid @RequestBody MockPayRequest request) {
        PaymentOrder order = paymentService.mockPay(currentUserId(), request.getOutTradeNo());
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("outTradeNo", order.getOutTradeNo());
        data.put("status", order.getStatus());
        data.put("credits", order.getCredits());
        return Result.success(data);
    }

    /** 消费/充值流水（时间倒序分页） */
    @GetMapping("/transactions")
    public Result<IPage<WalletTransaction>> transactions(@RequestParam(defaultValue = "1") long page,
                                                         @RequestParam(defaultValue = "20") long size) {
        return Result.success(walletService.pageTransactions(currentUserId(), page, size));
    }

    /** 与 AiProxyController 同口径：用户名 → 用户 ID */
    private Long currentUserId() {
        Authentication authentication = SecurityContextHolder.getContext().getAuthentication();
        return userAccountService.getUserIdByUsername(authentication.getName());
    }

    @Data
    public static class RechargeRequest {
        @NotBlank
        private String channel;
        @NotNull
        @DecimalMin(value = "1", message = "最低充值 1 元")
        @DecimalMax(value = "50000", message = "单笔充值上限 50000 元")
        private BigDecimal amount;
    }

    @Data
    public static class MockPayRequest {
        @NotBlank
        private String outTradeNo;
    }
}
