package com.sentinel.sentinel_x.dto;

import jakarta.validation.constraints.NotBlank;

public class ScanReportDTO {
    private Long id;

    @NotBlank(message = "报告名称不能为空")
    private String reportName;

    private Long taskId;

    private String reportContent;

    public Long getId() { return id; }
    public void setId(Long id) { this.id = id; }

    public String getReportName() { return reportName; }
    public void setReportName(String reportName) { this.reportName = reportName; }

    public Long getTaskId() { return taskId; }
    public void setTaskId(Long taskId) { this.taskId = taskId; }

    public String getReportContent() { return reportContent; }
    public void setReportContent(String reportContent) { this.reportContent = reportContent; }
}