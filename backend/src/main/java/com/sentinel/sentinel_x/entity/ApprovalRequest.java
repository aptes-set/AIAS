package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableField;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import com.baomidou.mybatisplus.extension.handlers.JacksonTypeHandler;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 高风险动作审批（ADR-004 内核的 approval 策略落地）。
 *
 * <p>语义：{@code status=pending} 时对应的原语/工具**不得执行**；
 * 批准后由调用方把 action 放入内核的 {@code ctx.approved}；
 * 超过 {@code expiresAt} 一律按 expired 处理（视为拒绝）。</p>
 *
 * <p>对应 {@code migration/V9} 的 approval_request 表。</p>
 */
@Data
@TableName(value = "approval_request", autoResultMap = true)
public class ApprovalRequest {

    @TableId(type = IdType.AUTO)
    private Long id;

    private Long taskId;
    private Long userId;

    /** 所属阶段名（计划里的 phase） */
    private String phase;

    /** 计划步骤 id */
    private String stepId;

    /** 原语/工具 id，如 execute_code、cmd.exec */
    private String action;

    /** low | medium | high | critical（DB CHECK: ck_appr_risk） */
    private String riskLevel;

    /** 计划快照 + 待执行参数（已脱敏，禁止含明文凭据） */
    @TableField(typeHandler = JacksonTypeHandler.class)
    private Object payload;

    /** pending | approved | rejected | expired（DB CHECK: ck_appr_status） */
    private String status;

    /** once（只批这次，执行后消费）| task（本任务同类都批） */
    private String scope;

    /** once 审批被消费的时间；task 审批永远为空 */
    private LocalDateTime consumedAt;

    private Long decidedBy;
    private LocalDateTime decidedAt;

    private String reason;

    /** 到点自动按 expired 处理 */
    private LocalDateTime expiresAt;

    private LocalDateTime createTime;
}
