package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.math.BigDecimal;
import java.time.LocalDateTime;

/**
 * 用户积分钱包（商业化）：一人一账本，余额变动必须与 wallet_transaction
 * 流水成对出现（可审计）。
 */
@Data
@TableName("user_wallet")
public class UserWallet {

    @TableId(type = IdType.AUTO)
    private Long id;
    private Long userId;
    /** 积分余额 */
    private BigDecimal balance;
    /** 累计充值/赠送 */
    private BigDecimal totalCharged;
    /** 累计消费 */
    private BigDecimal totalConsumed;
    private LocalDateTime updateTime;
    private LocalDateTime createTime;
}
