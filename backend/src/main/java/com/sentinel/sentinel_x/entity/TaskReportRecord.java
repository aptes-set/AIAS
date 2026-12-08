package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

@Data
@TableName("task_report")
public class TaskReportRecord {
    @TableId(type = IdType.INPUT)
    private String id;
    private String taskId;
    private String kind;
    private String content;
    private LocalDateTime createdAt;
    /** P5：五透镜 JSON（attack_surface/dataflow/code_audit/business/evidence_chain）。 */
    private String fiveLens;
    /** P5：九段结构化视图 JSON（[{no,title,chars}]）。 */
    private String sections;
    /** P5：报告版本，首次生成 100，每次 regenerate / AI finalize 内容变化 +1。 */
    private Integer reportVersion;
    /** P5：生成报告时的判定原因（stop/timeout/ready_to_report/manual...）。 */
    private String finalReason;
    private LocalDateTime updatedAt;
}
