package com.sentinel.sentinel_x.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;
import lombok.Data;

import java.time.LocalDateTime;
import java.util.List;
import java.util.Map;

/**
 * 交战创建/更新入参（P1）。
 *
 * <p>只做"结构化兜底"，不要求用户填一堆字段：name 必填，其余可空；
 * 真正的自然语言理解在 ai-platform 的 intent 层完成，这里只接结果。</p>
 */
@Data
public class EngagementDTO {

    /** 更新时必填 */
    private Long id;

    @NotBlank(message = "交战名称不能为空")
    @Size(max = 128, message = "交战名称过长")
    private String name;

    @Size(max = 128, message = "授权编号过长")
    private String authorizationRef;

    /** 交战规则：{read_only, no_bruteforce, no_dos, rate_limit_rps, allowed_hours, data_handling} */
    private Map<String, Object> roe;

    /** 范围：[{type, value, in_scope}] */
    private List<Map<String, Object>> targets;

    /** 排除项：[{type, value, reason}] */
    private List<Map<String, Object>> exclusions;

    private LocalDateTime windowStart;
    private LocalDateTime windowEnd;

    /** standard | deep | aggressive | custom */
    private String riskProfile;

    /** {evidence_days, credential_days} */
    private Map<String, Object> dataPolicy;

    /** draft | active | paused | closed；不传默认 draft */
    private String status;
}
