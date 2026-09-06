package com.sentinel.sentinel_x.dto;

import jakarta.validation.constraints.NotNull;

/**
 * AI 深度分析请求：前端仅提交漏洞与证据 ID，
 * 代码片段由后端从 JS_ANALYSIS 证据中读取并校验归属后转发给 AI 服务，
 * 防止伪造 vulnId/evidenceId 越权分析他人数据。
 */
public class AiAnalyzeJsRequest {

    @NotNull(message = "漏洞 ID 不能为空")
    private Long vulnId;

    @NotNull(message = "证据 ID 不能为空")
    private Long evidenceId;

    public Long getVulnId() {
        return vulnId;
    }

    public void setVulnId(Long vulnId) {
        this.vulnId = vulnId;
    }

    public Long getEvidenceId() {
        return evidenceId;
    }

    public void setEvidenceId(Long evidenceId) {
        this.evidenceId = evidenceId;
    }
}
