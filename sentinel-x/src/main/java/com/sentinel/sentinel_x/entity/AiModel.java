package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.math.BigDecimal;
import java.time.LocalDateTime;

/**
 * AI 模型目录（商业化）：provider + model 唯一，price 为计费单价
 * （积分 / 千 token，输入+输出合计），status=enabled 对前端可选。
 */
@Data
@TableName("ai_models")
public class AiModel {

    public static final String STATUS_ENABLED = "enabled";
    public static final String STATUS_DISABLED = "disabled";

    @TableId(type = IdType.AUTO)
    private Long id;
    /** 提供方: openai/deepseek/qwen/claude/local */
    private String provider;
    /** 模型标识，如 deepseek-chat */
    private String model;
    /** 前端展示名 */
    private String displayName;
    /** 单价：积分/千 token（输入+输出合计） */
    private BigDecimal price;
    private String status;
    /** 能力说明（供前端展示） */
    private String description;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
}
