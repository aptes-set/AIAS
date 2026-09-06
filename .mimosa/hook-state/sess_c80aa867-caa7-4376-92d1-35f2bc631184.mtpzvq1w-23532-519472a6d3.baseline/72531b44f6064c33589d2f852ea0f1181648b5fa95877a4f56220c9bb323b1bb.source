package com.sentinel.sentinel_x.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;

public class VulnerabilityDTO {
    private Long id;

    @NotBlank(message = "漏洞名称不能为空")
    private String vulnName;

    @NotBlank(message = "漏洞等级不能为空")
    private String level;

    @NotBlank(message = "漏洞状态不能为空")
    private String status;

    private Long assetId;

    private String description;
    private String evidence;
    private String fixSuggestion;

    // getter/setter
    public Long getId() { return id; }
    public void setId(Long id) { this.id = id; }

    public String getVulnName() { return vulnName; }
    public void setVulnName(String vulnName) { this.vulnName = vulnName; }

    public String getLevel() { return level; }
    public void setLevel(String level) { this.level = level; }

    public String getStatus() { return status; }
    public void setStatus(String status) { this.status = status; }

    public Long getAssetId() { return assetId; }
    public void setAssetId(Long assetId) { this.assetId = assetId; }

    public String getDescription() { return description; }
    public void setDescription(String description) { this.description = description; }

    public String getEvidence() { return evidence; }
    public void setEvidence(String evidence) { this.evidence = evidence; }

    public String getFixSuggestion() { return fixSuggestion; }
    public void setFixSuggestion(String fixSuggestion) { this.fixSuggestion = fixSuggestion; }
}