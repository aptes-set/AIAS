package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.math.BigDecimal;
import java.time.LocalDateTime;

/**
 * 钱包交易流水（商业化）：充值 / 消费 / 退款 / 赠送，amount 带正负号，
 * balance_after 记录变动后余额，保证任意时点余额可审计。
 */
@Data
@TableName("wallet_transaction")
public class WalletTransaction {

    public static final String TYPE_RECHARGE = "recharge";
    public static final String TYPE_CONSUME = "consume";
    public static final String TYPE_REFUND = "refund";
    public static final String TYPE_GRANT = "grant";

    @TableId(type = IdType.AUTO)
    private Long id;
    private Long userId;
    private String type;
    /** 变动积分（正负号表示方向） */
    private BigDecimal amount;
    /** 变动后余额 */
    private BigDecimal balanceAfter;
    /** 关联对象类型: order / ai_call / system */
    private String refType;
    /** 关联单号 / 流水 ID */
    private String refId;
    private String remark;
    private LocalDateTime createTime;
}
