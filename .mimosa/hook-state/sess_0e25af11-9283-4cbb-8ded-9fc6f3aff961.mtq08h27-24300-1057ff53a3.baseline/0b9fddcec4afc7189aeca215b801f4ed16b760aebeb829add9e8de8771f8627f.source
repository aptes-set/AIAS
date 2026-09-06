package com.sentinel.sentinel_x.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;

/**
 * AI 检测规则生成请求（/api/ai/generate-rule，模块九）。
 */
public class AiGenerateRuleRequest {

    @NotBlank(message = "漏洞描述不能为空")
    @Size(max = 2000, message = "漏洞描述不能超过 2000 字符")
    private String vulnDescription;

    @Size(max = 64, message = "目标类型不能超过 64 字符")
    private String targetType;

    public String getVulnDescription() {
        return vulnDescription;
    }

    public void setVulnDescription(String vulnDescription) {
        this.vulnDescription = vulnDescription;
    }

    public String getTargetType() {
        return targetType;
    }

    public void setTargetType(String targetType) {
        this.targetType = targetType;
    }
}
