package com.sentinel.sentinel_x.dto;

import lombok.Data;

import java.time.LocalDateTime;
import java.util.List;
import java.util.Map;

@Data
public class TaskReportView {
    private String reportId;
    private String taskId;
    private String kind;
    private String content;
    private String markdown;
    private Map<String, Object> fiveLens;
    /** P5：九段结构（[{no,title,chars,present}]）。 */
    private List<Map<String, Object>> sections;
    /** P5：报告版本（首次 100，每次重写 +1）。 */
    private Integer reportVersion;
    /** P5：判定原因（stop / budget_exhausted / ready_to_report / manual...）。 */
    private String finalReason;
    private LocalDateTime createdAt;
    private LocalDateTime updatedAt;
}
