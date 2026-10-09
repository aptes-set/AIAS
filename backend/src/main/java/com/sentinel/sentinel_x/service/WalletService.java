package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.sentinel.sentinel_x.entity.TokenUsage;
import com.sentinel.sentinel_x.entity.UserWallet;
import com.sentinel.sentinel_x.entity.WalletTransaction;

import java.math.BigDecimal;

/**
 * 用户积分钱包服务（AI 商业化核心）。
 *
 * 计费策略：
 * - AI 调用前：requirePositiveBalance（余额 &gt; 0 即可发起，实际消耗事后按真实 token 计量）；
 * - AI 调用后：consume 按模型单价扣减，余额不足时差额扣减至 0（钱包永不为负）；
 * - 所有余额变动都与 wallet_transaction 流水成对写入，保证可审计。
 */
public interface WalletService {

    /** 查询（懒创建）当前用户钱包；首次创建时赠送体验积分（ai.billing.welcome-credits） */
    UserWallet getOrCreateWallet(Long userId);

    /** AI 调用前余额校验：余额必须大于 0，否则抛 WALLET_INSUFFICIENT */
    void requirePositiveBalance(Long userId);

    /**
     * AI 调用后按真实用量扣费并记录 token_usage + 消费流水。
     *
     * @return 本次实际扣减的积分（差额扣减时可能小于理论费用）
     */
    BigDecimal consume(TokenUsage usage);

    /** 入账（充值/退款/赠送）：原子加余额并写流水 */
    void credit(Long userId, BigDecimal amount, String type, String refType, String refId, String remark);

    /** 分页查询用户钱包流水（时间倒序） */
    IPage<WalletTransaction> pageTransactions(Long userId, long page, long size);
}
