package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * 知识贡献案例（模块五）：用户提交的有用/成功案例，提交时强制脱敏，
 * 管理员审核通过后异步上传 AI 中台 /api/v1/ingest-contribution 入库 Qdrant。
 */
@Data
@TableName("knowledge_contribution")
public class KnowledgeContribution {

    /** 状态：待审核 */
    public static final String STATUS_PENDING = "pending";
    /** 状态：已通过（已同步知识库） */
    public static final String STATUS_APPROVED = "approved";
    /** 状态：已拒绝 */
    public static final String STATUS_REJECTED = "rejected";

    @TableId(type = IdType.AUTO)
    private Long id;
    /** 归属用户 */
    private Long userId;
    private String vulnType;
    /** 目标系统类型（如 电商系统） */
    private String targetType;
    /** 攻击链路（JSON，已脱敏） */
    private String attackChain;
    /** 关键参数（JSON，已脱敏） */
    private String keyParams;
    /** 成功证据（已脱敏） */
    private String successEvidence;
    /** AI 分析结论摘要 */
    private String aiAnalysisResult;
    /** 专家是否确认：1 是 / 0 否 */
    private Integer expertConfirmation;
    /** 审核状态：pending/approved/rejected */
    private String status;
    /** 自动质量评分 [0,1]，供审核队列排序/筛选 */
    private Double qualityScore;
    /** 拒绝原因 */
    private String rejectReason;
    /** 是否已入库知识库（AI 中台确认）：1 是 / 0 否 */
    private Integer qdrantIngested;
    /** AI 中台入库回执（chunk 数/集合名） */
    private String ingestResult;
    private LocalDateTime createTime;
    private LocalDateTime updateTime;
}
