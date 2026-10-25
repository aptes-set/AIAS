package com.sentinel.sentinel_x.dto;

import lombok.Data;

/**
 * 节点创建入参（6.0 阶段 0 · 0.2）
 * taskId + nodeId 幂等：同 task 同 node 已存在则返回已有
 */
@Data
public class AttackStateUpsertDTO {
    private String nodeType;         // fact | intent
    private String nodeId;
    private Object parentIds;
    private String content;
    private String factType;         // node_type=fact 时必填
    private String source;
    private String attackPatternId;
    private Object verificationPlan;
    private Integer maxAttempts;
}