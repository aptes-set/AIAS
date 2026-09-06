package com.sentinel.sentinel_x.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;

/**
 * 规则模板保存请求（/api/ai/rule-templates，模块九预留接口）。
 */
public class AiRuleTemplateRequest {

    @NotBlank(message = "规则名称不能为空")
    @Size(max = 128, message = "规则名称不能超过 128 字符")
    private String ruleName;

    @NotBlank(message = "规则类型不能为空")
    @Pattern(regexp = "regex|ast|semantic", message = "规则类型必须为 regex/ast/semantic")
    private String ruleType;

    @NotBlank(message = "规则内容不能为空")
    @Size(max = 8000, message = "规则内容不能超过 8000 字符")
    private String ruleContent;

    @Size(max = 2000, message = "规则说明不能超过 2000 字符")
    private String explanation;

    @Size(max = 64, message = "目标类型不能超过 64 字符")
    private String targetType;

    public String getRuleName() {
        return ruleName;
    }

    public void setRuleName(String ruleName) {
        this.ruleName = ruleName;
    }

    public String getRuleType() {
        return ruleType;
    }

    public void setRuleType(String ruleType) {
        this.ruleType = ruleType;
    }

    public String getRuleContent() {
        return ruleContent;
    }

    public void setRuleContent(String ruleContent) {
        this.ruleContent = ruleContent;
    }

    public String getExplanation() {
        return explanation;
    }

    public void setExplanation(String explanation) {
        this.explanation = explanation;
    }

    public String getTargetType() {
        return targetType;
    }

    public void setTargetType(String targetType) {
        this.targetType = targetType;
    }
}
