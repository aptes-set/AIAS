package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

@Data
@TableName("task_finding")
public class TaskFindingRecord {
    @TableId(type = IdType.INPUT)
    private String id;
    private String taskId;
    private String hypothesisId;
    private String title;
    private String severity;
    private String status;
    private String evidenceIds;
    /** P5-05：confirmed finding 必须挂在 verified=1 的 task_poc 上。 */
    private String pocId;
    /** 验证级别投影：independent_verified / critic_only / candidate。 */
    private String verificationLevel;
    private String verificationVerdict;
    private String verificationEvidenceRef;
    private LocalDateTime createdAt;
}
