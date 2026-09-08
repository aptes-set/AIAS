package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.math.BigDecimal;
import java.time.LocalDateTime;

/**
 * AI Token 用量流水（商业化）：每次 AI 调用一条，按真实计量 token 数
 * 与模型单价计算积分消耗；duration_ms 用于性能监控。
 */
@Data
@TableName("token_usage")
public class TokenUsage {

    @TableId(type = IdType.AUTO)
    private Long id;
    private Long userId;
    private String provider;
    private String model;
    /** AI 接口路径，如 /api/v1/chat */
    private String endpoint;
    private Integer inputTokens;
    private Integer outputTokens;
    /** 本次消耗积分（计费字段，向后兼容保留） */
    private BigDecimal cost;
    /** 本次实际扣减积分 */
    private BigDecimal credits;
    /** AI 调用耗时（毫秒） */
    private Integer durationMs;
    private LocalDateTime createTime;
}
