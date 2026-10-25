package com.sentinel.sentinel_x.dto;

import lombok.Data;

/**
 * 节点 CAS 更新入参（6.0 阶段 0 · 0.2）
 * expectedVersion 必填，版本不一致抛 409
 */
@Data
public class AttackStatePatchDTO {
    private Integer expectedVersion;   // 必填
    private String status;
    private String content;
    private String factType;
    private Object verificationPlan;
    private Double confidence;
    private Object evidenceIds;
    private Object findingIds;
    private Integer tokenSpent;
    private Integer elapsedMs;
    private Integer attempts;          // 允许手动调整
}