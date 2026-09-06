package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * AI 规则模板（模块九持久化）：保存 AI 生成/人工录入的检测规则草案，
 * status=enabled 时对扫描引擎可见（引擎同步通道预留，见 service 层说明）。
 */
@Data
@TableName("ai_rule_template")
public class AiRuleTemplate {

    /** 状态：草稿 */
    public static final String STATUS_DRAFT = "draft";
    /** 状态：已启用（引擎可见） */
    public static final String STATUS_ENABLED = "enabled";
    /** 状态：停用 */
    public static final String STATUS_DISABLED = "disabled";

    @TableId(type = IdType.AUTO)
    private Long id;
    private String ruleName;
    private String ruleType;
    private String ruleContent;
    private String explanation;
    private String targetType;
    /** 来源：ai=AI 生成，manual=人工录入 */
    private String source;
    private String status;
    private LocalDateTime syncTime;
    private Long createdBy;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
}
