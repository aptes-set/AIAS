package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.math.BigDecimal;
import java.time.LocalDateTime;

/**
 * 充值订单（商业化）：微信/支付宝商户参数就绪前的代码层准备——
 * 订单生命周期 created → paid/failed/refunded/closed；支付完成由回调
 * （或开发环境模拟支付）驱动，禁止在业务代码中直接改状态。
 */
@Data
@TableName("orders")
public class PaymentOrder {

    public static final String STATUS_CREATED = "created";
    public static final String STATUS_PAID = "paid";
    public static final String STATUS_FAILED = "failed";
    public static final String STATUS_REFUNDED = "refunded";
    public static final String STATUS_CLOSED = "closed";

    public static final String CHANNEL_WECHAT = "wechat";
    public static final String CHANNEL_ALIPAY = "alipay";
    public static final String CHANNEL_MOCK = "mock";

    @TableId(type = IdType.AUTO)
    private Long id;
    /** 商户订单号（平台生成，全局唯一） */
    private String outTradeNo;
    private Long userId;
    private String channel;
    /** 充值金额（元） */
    private BigDecimal amount;
    /** 到账积分（amount × 汇率） */
    private BigDecimal credits;
    private String status;
    /** 支付完成时间（回调写入） */
    private LocalDateTime paymentTime;
    /** 渠道流水号（回调写入） */
    private String channelTradeNo;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
}
