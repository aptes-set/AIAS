package com.sentinel.sentinel_x.dto;

import lombok.Data;

import java.time.LocalDateTime;
import java.util.Map;

@Data
public class TaskView {
    private String taskId;
    private String target;
    private String mode;
    private String state;
    private Boolean stopRequested;
    private String finalizeReason;
    private LocalDateTime createdAt;
    private LocalDateTime updatedAt;
    private LocalDateTime heartbeatAt;
    private String workerId;
    private LocalDateTime startedAt;
    private LocalDateTime finishedAt;
    private Integer version;
    /** 任务所属交战；null = 无交战的公共任务（租户 public）。 */
    private Long engagementId;
    private Map<String, Object> scope;
    /** P1-11：来自 scope.authorization_ref；没填就是 null（只提示不拦截）。 */
    private String authorizationRef;
    /** 创建任务时填写的任务意图/提示（落库在 scope.user_intent，供 AI worker 读取）。 */
    private String userIntent;
    private Integer treeVersion;
    private String reportId;
    private String reportKind;
    private Long findingCount;
}
