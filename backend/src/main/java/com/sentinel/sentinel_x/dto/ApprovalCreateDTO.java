package com.sentinel.sentinel_x.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import lombok.Data;

import java.util.Map;

/**
 * 创建审批请求（通常由 ai-platform 通过内部接口提交）。
 */
@Data
public class ApprovalCreateDTO {

    @NotNull(message = "taskId 不能为空")
    private Long taskId;

    private Long userId;

    private String phase;
    private String stepId;

    @NotBlank(message = "action 不能为空")
    private String action;

    /** low | medium | high | critical；不传默认 high */
    private String riskLevel;

    /** 计划快照 + 待执行参数（调用方负责脱敏） */
    private Map<String, Object> payload;

    /** 有效期（秒）；不传默认 30 分钟；<=0 表示不过期 */
    private Long expiresInSeconds;
}
