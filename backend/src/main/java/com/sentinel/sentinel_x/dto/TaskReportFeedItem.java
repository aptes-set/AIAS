package com.sentinel.sentinel_x.dto;

import lombok.Data;

import java.time.LocalDateTime;

/**
 * B1：AI 任务报告列表项（{@code GET /api/v1/task-reports}）。
 *
 * <p>只暴露列表需要的摘要字段，**不含** markdown 正文（正文走
 * {@code GET /api/v1/task-reports/{reportId}/content}），避免列表接口被大字段拖慢。</p>
 */
@Data
public class TaskReportFeedItem {
    private String reportId;
    private String taskId;
    /** 报告类型：final / incomplete / manual …（task_report.kind） */
    private String kind;
    private LocalDateTime createdAt;
    /** 生成报告时的判定原因：stop / budget_exhausted / ready_to_report / manual … */
    private String finalReason;
    /** 任务目标 URL（task.target_url），便于前端不用再查一次任务 */
    private String targetUrl;
    /** 展示用标题，由服务端拼（不落库） */
    private String title;
}
