package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * AI 模型目录：provider + model 唯一，status=enabled 对前端可选。
 * 积分/价格体系已移除（BYOK 模式下用户自行承担费用）。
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
    private String status;
    /** 能力说明（供前端展示） */
    private String description;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
}
