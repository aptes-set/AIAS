package com.sentinel.sentinel_x.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;
import lombok.Data;

/**
 * 审批决定入参。
 *
 * <p>拒绝必须写原因（审计要求）；批准可不写。</p>
 */
@Data
public class ApprovalDecisionDTO {

    /** approve | reject */
    @NotBlank(message = "decision 不能为空")
    private String decision;

    @Size(max = 512, message = "原因过长")
    private String reason;
}
