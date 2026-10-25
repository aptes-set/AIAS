package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableField;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import com.baomidou.mybatisplus.extension.handlers.JacksonTypeHandler;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 攻击状态节点（6.0 阶段 0 · 0.2）
 * 对应表 attack_state：Fact-Intent DAG 的持久化节点
 * node_type=fact 时 fact_type 必填（CHECK ck_state_fact）
 */
@Data
@TableName(value = "attack_state", autoResultMap = true)
public class AttackState {

    @TableId(type = IdType.AUTO)
    private Long id;

    private Long taskId;
    private String nodeType;
    private String nodeId;

    @TableField(typeHandler = JacksonTypeHandler.class)
    private Object parentIds;

    private String content;
    private String factType;
    private String source;
    private String attackPatternId;

    @TableField(typeHandler = JacksonTypeHandler.class)
    private Object verificationPlan;

    private String status;
    private Integer attempts;
    private Integer maxAttempts;
    private Double confidence;

    @TableField(typeHandler = JacksonTypeHandler.class)
    private Object evidenceIds;

    @TableField(typeHandler = JacksonTypeHandler.class)
    private Object findingIds;

    private Integer tokenSpent;
    private Integer elapsedMs;
    private Integer version;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
}