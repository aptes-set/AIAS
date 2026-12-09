package com.sentinel.sentinel_x.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;
import lombok.Data;

import java.util.Map;

@Data
public class TaskCreateRequest {
    @NotBlank(message = "target 必填")
    @Size(max = 2048, message = "target 过长")
    private String target;

    private String mode = "auto";

    @Size(max = 2000, message = "hint 过长")
    private String hint = "";

    private Map<String, Object> scope;

    /**
     * 可选：把任务挂到某个交战下（多租户隔离的锚点）。
     *
     * <p>给了就必须是该用户自己的交战且未关闭，否则 400/403；
     * 不给则保持 NULL（= 公共任务，只能读 public 知识）。</p>
     */
    private Long engagementId;

    private Boolean readOnly = false;

    /**
     * P1-11：授权凭证（合同编号 / 委托书存档路径 / 客户联系人）。
     *
     * <p>口径统一为 ADR-004 的“记录并提示、不拦截”：填了就随 scope 落库并在任务详情返回，
     * 没填只打 WARN，不阻断任务创建——拦截属于 Engagement/审批阶段（P7/P11）的事。</p>
     */
    @Size(max = 255, message = "authorizationRef 过长")
    private String authorizationRef;
}
