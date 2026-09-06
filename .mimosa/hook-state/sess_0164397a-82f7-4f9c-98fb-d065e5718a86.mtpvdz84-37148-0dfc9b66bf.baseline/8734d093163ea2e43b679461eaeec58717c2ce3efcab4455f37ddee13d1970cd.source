package com.sentinel.sentinel_x.dto;

import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotEmpty;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import lombok.Data;

import java.util.List;

/**
 * 人工研判记录请求（模块二）。枚举类字段（vulnType/conclusion）在 Controller
 * 层做业务枚举校验，此处做格式与非空校验。
 */
@Data
public class ExpertAnalysisRequest {

    /** 漏洞类型：与 AI 中台 convert-expert-signal 枚举对齐 */
    private static final String VULN_TYPE_PATTERN =
            "idor|privilege_escalation|unauthorized_access|logic_bypass|injection|info_disclosure|"
                    + "insecure_crypto|insecure_config|data_exposure|dos|other";

    @NotBlank(message = "漏洞类型不能为空")
    @Pattern(regexp = VULN_TYPE_PATTERN, message = "漏洞类型不在允许枚举内")
    private String vulnType;

    /** 关联漏洞 ID（可选，传入时校验漏洞归属） */
    private Long vulnId;

    /** 脱敏后的目标路径（提交前由后端二次脱敏） */
    @Size(max = 500, message = "目标路径过长")
    private String targetUrl;

    @NotEmpty(message = "攻击链路不能为空")
    @Valid
    private List<AttackChainStep> attackChain;

    @Valid
    private List<KeyParam> keyParams;

    @Valid
    private List<KeyEvidence> keyEvidence;

    @NotBlank(message = "结论不能为空")
    @Pattern(regexp = "confirmed|suspected|false_positive", message = "结论必须为 confirmed/suspected/false_positive")
    private String conclusion;

    @Size(max = 2000, message = "补充说明过长")
    private String expertNotes;

    /** 引用的 AI 判定结论（如 AI_FUSION 的 risk_level：high/medium/low/info/none），
     *  后端据此与人工 conclusion 比对生成 aiDiff 差异标记 */
    @Size(max = 100, message = "AI 结论标注过长")
    private String aiConclusion;

    /** 引用的 AI 自动分析结果快照（JSON 文本，后端截断存储） */
    private String aiReference;

    /** 攻击链步骤 */
    @Data
    public static class AttackChainStep {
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

    /** 关键证据 */
    @Data
    public static class KeyEvidence {
        @NotBlank(message = "证据类型不能为空")
        @Size(max = 50, message = "证据类型过长")
        private String type;
        @Size(max = 1000, message = "证据描述过长")
        private String description;
    }
}
