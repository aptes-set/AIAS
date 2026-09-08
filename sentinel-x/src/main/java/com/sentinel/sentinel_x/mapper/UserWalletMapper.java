package com.sentinel.sentinel_x.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.sentinel.sentinel_x.entity.UserWallet;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Param;
import org.apache.ibatis.annotations.Update;

import java.math.BigDecimal;

/** 用户钱包 Mapper（MyBatis-Plus + 原子余额变更 SQL，防并发扣减竞态） */
@Mapper
public interface UserWalletMapper extends BaseMapper<UserWallet> {

    /**
     * 原子扣减：仅当余额足以全额扣减时成功（返回受影响行数）。
     * 消费计费使用；扣减失败由服务层决定回退策略（差额扣减/业务异常）。
     */
    @Update("UPDATE user_wallet SET balance = balance - #{cost}, "
            + "total_consumed = total_consumed + #{cost} "
            + "WHERE user_id = #{userId} AND balance >= #{cost}")
    int deductIfSufficient(@Param("userId") Long userId, @Param("cost") BigDecimal cost);

    /**
     * 差额扣减：扣至余额下限 0 为止（余额不足以全额扣减时的兜底，
     * 保证钱包永不为负；实际扣减额由服务层读回并记流水）。
     * 注意 MySQL SET 从左到右求值：必须先累计 total_consumed（读旧 balance）再更新 balance。
     */
    @Update("UPDATE user_wallet "
            + "SET total_consumed = total_consumed + (balance - GREATEST(balance - #{cost}, 0)), "
            + "balance = GREATEST(balance - #{cost}, 0) "
            + "WHERE user_id = #{userId} AND balance > 0")
    int deductToFloor(@Param("userId") Long userId, @Param("cost") BigDecimal cost);

    /**
     * 原子入账（充值/退款/赠送）：同时累计 total_charged。
     * 钱包不存在时返回 0 行，由服务层懒创建后再重试。
     */
    @Update("UPDATE user_wallet SET balance = balance + #{amount}, "
            + "total_charged = total_charged + #{amount} "
            + "WHERE user_id = #{userId}")
    int credit(@Param("userId") Long userId, @Param("amount") BigDecimal amount);
}
