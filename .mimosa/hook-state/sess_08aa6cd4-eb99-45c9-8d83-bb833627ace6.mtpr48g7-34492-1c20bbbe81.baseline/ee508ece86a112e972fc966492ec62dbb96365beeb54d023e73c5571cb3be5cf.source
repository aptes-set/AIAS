package com.sentinel.sentinel_x.dto;

import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotEmpty;
import jakarta.validation.constraints.Size;
import lombok.Data;

import java.util.List;

/**
 * 知识贡献案例请求（模块五）。提交时后端强制执行本地脱敏（Anonymizer），
 * 客户端无需（也无法绕过）脱敏步骤；结构化字段由 Controller 统一序列化为 JSON 存储。
 */
@Data
public class KnowledgeContributionRequest {

    @NotBlank(message = "漏洞类型不能为空")
    @Size(max = 100, message = "漏洞类型过长")
    private String vulnType;

    @Size(max = 100, message = "目标系统类型过长")
    private String targetType;

    @NotEmpty(message = "攻击链路不能为空")
    @Valid
    private List<AttackStep> attackChain;

    @Valid
    private List<KeyParam> keyParams;

    @Size(max = 4000, message = "成功证据过长")
    private String successEvidence;

    @Size(max = 4000, message = "AI 分析结论过长")
    private String aiAnalysisResult;

    private Boolean expertConfirmation;

    @Size(max = 2000, message = "专家备注过长")
    private String expertNotes;

    /** 攻击链步骤（与人工研判记录结构对齐） */
    @Data
    public static class AttackStep {
        private Integer step;
        @NotBlank(message = "攻击链步骤动作不能为空")
        @Size(max = 500, message = "攻击链步骤动作过长")
        private String action;
        @Size(max = 500, message = "攻击链步骤结果过长")
        private String result;
    }

    /** 关键参数标注 */
    @Data
    public static class KeyParam {
        @NotBlank(message = "参数名不能为空")
        @Size(max = 100, message = "参数名过长")
        private String name;
        @Size(max = 50, message = "参数类型过长")
        private String type;
        @Size(max = 50, message = "风险标注过长")
        private String risk;
    }
}
