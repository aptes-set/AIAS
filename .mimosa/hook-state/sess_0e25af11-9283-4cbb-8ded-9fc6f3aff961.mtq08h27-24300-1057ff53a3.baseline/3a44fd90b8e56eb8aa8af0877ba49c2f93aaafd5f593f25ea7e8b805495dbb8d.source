package com.sentinel.sentinel_x.dto;

import jakarta.validation.constraints.Size;

/**
 * AI 密码学审计请求（/api/ai/analyze-crypto）。
 *
 * 两种用法：
 * 1. 传 vulnId + evidenceId：后端加载 JS_ANALYSIS 证据（校验漏洞归属）后转发（推荐）；
 * 2. 直接传 code_snippet：对任意登录用户提供的片段做审计（不落库）。
 */
public class AiAnalyzeCryptoRequest {

    private Long vulnId;

    private Long evidenceId;

    @Size(max = 20000, message = "代码片段不能超过 20000 字符")
    private String codeSnippet;

    @Size(max = 512, message = "文件路径不能超过 512 字符")
    private String filePath;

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

    public String getCodeSnippet() {
        return codeSnippet;
    }

    public void setCodeSnippet(String codeSnippet) {
        this.codeSnippet = codeSnippet;
    }

    public String getFilePath() {
        return filePath;
    }

    public void setFilePath(String filePath) {
        this.filePath = filePath;
    }
}
