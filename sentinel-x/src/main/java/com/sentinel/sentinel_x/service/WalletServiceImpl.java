package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.entity.TokenUsage;
import com.sentinel.sentinel_x.entity.UserWallet;
import com.sentinel.sentinel_x.entity.WalletTransaction;
import com.sentinel.sentinel_x.mapper.UserWalletMapper;
import com.sentinel.sentinel_x.mapper.WalletTransactionMapper;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.math.BigDecimal;
import java.math.RoundingMode;

/**
 * 钱包服务实现：余额变更一律走 UserWalletMapper 的原子 SQL（防并发竞态），
 * 流水与余额同事务写入；钱包行懒创建（唯一键兜底并发首建）。
 */
@Slf4j
@Service
public class WalletServiceImpl implements WalletService {

    private final UserWalletMapper walletMapper;
    private final WalletTransactionMapper transactionMapper;
    private final BigDecimal welcomeCredits;

    public WalletServiceImpl(UserWalletMapper walletMapper,
                             WalletTransactionMapper transactionMapper,
                             @Value("${ai.billing.welcome-credits:100}") BigDecimal welcomeCredits) {
        this.walletMapper = walletMapper;
        this.transactionMapper = transactionMapper;
        this.welcomeCredits = welcomeCredits;
    }

    @Override
    public UserWallet getOrCreateWallet(Long userId) {
        UserWallet wallet = walletMapper.selectOne(
                new LambdaQueryWrapper<UserWallet>().eq(UserWallet::getUserId, userId));
        if (wallet != null) {
            return wallet;
        }
        UserWallet created = new UserWallet();
        created.setUserId(userId);
        created.setBalance(BigDecimal.ZERO);
        created.setTotalCharged(BigDecimal.ZERO);
        created.setTotalConsumed(BigDecimal.ZERO);
        try {
            walletMapper.insert(created);
        } catch (DuplicateKeyException e) {
            // 并发首建：唯一键 uk_user_wallet_user 兜底，读回已存在的钱包
            return walletMapper.selectOne(
                    new LambdaQueryWrapper<UserWallet>().eq(UserWallet::getUserId, userId));
        }
        if (welcomeCredits.compareTo(BigDecimal.ZERO) > 0) {
            credit(userId, welcomeCredits, WalletTransaction.TYPE_GRANT,
                    "system", String.valueOf(created.getId()), "新用户体验积分");
        }
        return walletMapper.selectOne(
                new LambdaQueryWrapper<UserWallet>().eq(UserWallet::getUserId, userId));
    }

    @Override
    public void requirePositiveBalance(Long userId) {
        UserWallet wallet = getOrCreateWallet(userId);
        if (wallet.getBalance() == null || wallet.getBalance().compareTo(BigDecimal.ZERO) <= 0) {
            throw new BusinessException(ErrorCode.WALLET_INSUFFICIENT, "积分余额不足，请先充值");
        }
    }

    @Override
    @Transactional(rollbackFor = Exception.class)
    public BigDecimal consume(TokenUsage usage) {
        Long userId = usage.getUserId();
        BigDecimal balanceBefore = getOrCreateWallet(userId).getBalance();

        BigDecimal theoretical = usage.getCredits() == null
                ? BigDecimal.ZERO.setScale(4, RoundingMode.HALF_UP)
                : usage.getCredits().setScale(4, RoundingMode.HALF_UP);
        BigDecimal actual;
        if (theoretical.compareTo(BigDecimal.ZERO) <= 0) {
            // 零价模型（如本地模型）：无扣减，仅记录用量
            actual = BigDecimal.ZERO.setScale(4, RoundingMode.HALF_UP);
        } else if (walletMapper.deductIfSufficient(userId, theoretical) > 0) {
            actual = theoretical;
        } else {
            // 余额不足以全额扣减：差额扣减至 0（钱包永不为负），实扣 = 扣减前余额
            walletMapper.deductToFloor(userId, theoretical);
            actual = balanceBefore.max(BigDecimal.ZERO);
            log.warn("钱包余额不足已差额扣减：userId={}, 应扣={}, 实扣={}", userId, theoretical, actual);
        }
        BigDecimal balanceAfter = balanceBefore.subtract(actual);

        usage.setCredits(actual);
        usage.setCost(actual);

        WalletTransaction txn = new WalletTransaction();
        txn.setUserId(userId);
        txn.setType(WalletTransaction.TYPE_CONSUME);
        txn.setAmount(actual.negate());
        txn.setBalanceAfter(balanceAfter);
        txn.setRefType("ai_call");
        txn.setRefId(usage.getModel());
        txn.setRemark(String.format("%s (%d in + %d out tokens, %dms)",
                usage.getEndpoint(),
                usage.getInputTokens() == null ? 0 : usage.getInputTokens(),
                usage.getOutputTokens() == null ? 0 : usage.getOutputTokens(),
                usage.getDurationMs() == null ? 0 : usage.getDurationMs()));
        transactionMapper.insert(txn);
        return actual;
    }

    @Override
    @Transactional(rollbackFor = Exception.class)
    public void credit(Long userId, BigDecimal amount, String type,
                       String refType, String refId, String remark) {
        if (amount == null || amount.compareTo(BigDecimal.ZERO) <= 0) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "入账金额必须大于 0");
        }
        getOrCreateWallet(userId);
        int rows = walletMapper.credit(userId, amount);
        if (rows == 0) {
            throw new BusinessException(ErrorCode.SYSTEM_ERROR, "钱包入账失败，请稍后重试");
        }
        UserWallet after = walletMapper.selectOne(
                new LambdaQueryWrapper<UserWallet>().eq(UserWallet::getUserId, userId));
        WalletTransaction txn = new WalletTransaction();
        txn.setUserId(userId);
        txn.setType(type);
        txn.setAmount(amount);
        txn.setBalanceAfter(after.getBalance());
        txn.setRefType(refType);
        txn.setRefId(refId);
        txn.setRemark(remark == null ? "" : remark);
        transactionMapper.insert(txn);
    }

    @Override
    public IPage<WalletTransaction> pageTransactions(Long userId, long page, long size) {
        return transactionMapper.selectPage(new Page<>(page, Math.min(size, 100)),
                new LambdaQueryWrapper<WalletTransaction>()
                        .eq(WalletTransaction::getUserId, userId)
                        .orderByDesc(WalletTransaction::getCreateTime));
    }
}
