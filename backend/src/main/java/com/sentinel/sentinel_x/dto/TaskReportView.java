package com.sentinel.sentinel_x.dto;

import lombok.Data;

import java.time.LocalDateTime;
import java.util.Map;

@Data
public class TaskReportView {
    private String reportId;
    private String taskId;
    private String kind;
    private String content;
    private String markdown;
    private Map<String, Object> fiveLens;
    private LocalDateTime createdAt;
}
