package com.sentinel.sentinel_x.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;

import java.util.List;

/**
 * 扫描任务 AI 归纳请求（/api/ai/summarize-scan，模块十）。
 *
 * 漏洞列表来源二选一：
 * 1. 前端显式传入 vulnerabilities（用户自备数据）；
 * 2. 留空时后端从 ScanTask.resultJson 中按结构化字段自动提取（推荐）。
 * scanTaskId 用于归属校验（任务必须属于当前用户）与结果缓存。
 */
public class AiSummarizeScanRequest {

    @NotNull(message = "扫描任务 ID 不能为空")
    private Long scanTaskId;

    @Size(max = 500, message = "漏洞条目不能超过 500 条")
    private List<ScanVulnItem> vulnerabilities;

    public static class ScanVulnItem {
        @NotBlank(message = "漏洞名称不能为空")
        @Size(max = 256)
        private String vulnName;

        @Size(max = 16)
        private String level;

        @Size(max = 2000)
        private String description;

        public String getVulnName() {
            return vulnName;
        }

        public void setVulnName(String vulnName) {
            this.vulnName = vulnName;
        }

        public String getLevel() {
            return level;
        }

        public void setLevel(String level) {
            this.level = level;
        }

        public String getDescription() {
            return description;
        }

        public void setDescription(String description) {
            this.description = description;
        }
    }

    public Long getScanTaskId() {
        return scanTaskId;
    }

    public void setScanTaskId(Long scanTaskId) {
        this.scanTaskId = scanTaskId;
    }

    public List<ScanVulnItem> getVulnerabilities() {
        return vulnerabilities;
    }

    public void setVulnerabilities(List<ScanVulnItem> vulnerabilities) {
        this.vulnerabilities = vulnerabilities;
    }
}
