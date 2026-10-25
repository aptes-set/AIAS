package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableField;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import com.baomidou.mybatisplus.extension.handlers.JacksonTypeHandler;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 目标画像（6.0 阶段 0 · 0.1）
 * 对应表 target_profile：每个任务一份画像，8 个 json 列存结构化结果
 */
@Data
@TableName(value = "target_profile", autoResultMap = true)
public class TargetProfile {

    @TableId(type = IdType.AUTO)
    private Long id;

    private Long taskId;
    private Long userId;
    private String targetUrl;
    private String targetHash;

    @TableField(typeHandler = JacksonTypeHandler.class)
    private Object techStack;

    @TableField(typeHandler = JacksonTypeHandler.class)
    private Object versions;

    @TableField(typeHandler = JacksonTypeHandler.class)
    private Object endpoints;

    @TableField(typeHandler = JacksonTypeHandler.class)
    private Object authFlow;

    @TableField(typeHandler = JacksonTypeHandler.class)
    private Object businessFlows;

    @TableField(typeHandler = JacksonTypeHandler.class)
    private Object wafFingerprint;

    @TableField(typeHandler = JacksonTypeHandler.class)
    private Object middleware;

    @TableField(typeHandler = JacksonTypeHandler.class)
    private Object dataFlow;

    @TableField(typeHandler = JacksonTypeHandler.class)
    private Object findingsSummary;

    private Integer reconRounds;
    private Integer version;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
}