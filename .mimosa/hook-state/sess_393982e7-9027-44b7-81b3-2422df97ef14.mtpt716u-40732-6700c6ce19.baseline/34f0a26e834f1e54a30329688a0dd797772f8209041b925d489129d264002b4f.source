package com.sentinel.sentinel_x.dto;

import jakarta.validation.constraints.Size;

/**
 * AI 漏洞解读请求（/api/ai/analyze-vuln）。
 *
 * 两种用法：
 * 1. 传 vulnId：后端加载漏洞名称/描述（并校验归属）后转发，推荐前端使用；
 * 2. 不传 vulnId：直接使用 vulnName/description/assetContext（需通过参数校验）。
 */
public class AiAnalyzeVulnRequest {

    private Long vulnId;

    @Size(max = 256, message = "漏洞名称不能超过 256 字符")
    private String vulnName;

    @Size(max = 4000, message = "漏洞描述不能超过 4000 字符")
    private String description;

    @Size(max = 2000, message = "资产上下文不能超过 2000 字符")
    private String assetContext;

    /** 漏洞类型（如 SQL注入/XSS/IDOR）；vulnId 模式下可留空由描述推断 */
    @Size(max = 64, message = "漏洞类型不能超过 64 字符")
    private String vulnType;

    /** 证据摘要；vulnId 模式下留空时后端自动取漏洞 evidence 字段截断填充 */
    @Size(max = 4000, message = "证据摘要不能超过 4000 字符")
    private String evidenceSummary;

    public String getVulnType() {
        return vulnType;
    }

    public void setVulnType(String vulnType) {
        this.vulnType = vulnType;
    }

    public String getEvidenceSummary() {
        return evidenceSummary;
    }

    public void setEvidenceSummary(String evidenceSummary) {
        this.evidenceSummary = evidenceSummary;
    }

    public Long getVulnId() {
        return vulnId;
    }

    public void setVulnId(Long vulnId) {
        this.vulnId = vulnId;
    }

    public String getVulnName() {
        return vulnName;
    }

    public void setVulnName(String vulnName) {
        this.vulnName = vulnName;
    }

    public String getDescription() {
        return description;
    }

    public void setDescription(String description) {
        this.description = description;
    }

    public String getAssetContext() {
        return assetContext;
    }

    public void setAssetContext(String assetContext) {
        this.assetContext = assetContext;
    }
}
