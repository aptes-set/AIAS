package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableField;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import com.baomidou.mybatisplus.extension.handlers.JacksonTypeHandler;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 攻击经验（CP-3.7 可执行知识库）
 * 对应表 attack_experience：按 pattern_id + 目标指纹沉淀"哪些 payload 有效/无效"。
 */
@Data
@TableName(value = "attack_experience", autoResultMap = true)
public class AttackExperience {

    @TableId(type = IdType.AUTO)
    private Long id;

    private String targetHash;
    private String techFingerprint;
    private String attackPatternId;

    @TableField(typeHandler = JacksonTypeHandler.class)
    private Object techStackSnapshot;

    @TableField(typeHandler = JacksonTypeHandler.class)
    private Object attemptPlan;

    /** success | failed | partial（DB CHECK: ck_exp_result） */
    private String result;

    @TableField(typeHandler = JacksonTypeHandler.class)
    private Object effectivePayloads;

    private String failureReason;
    private Integer elapsedMs;
    private Integer tokenSpent;
    private LocalDateTime createTime;
}
