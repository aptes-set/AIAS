package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

@Data
@TableName("task_evidence")
public class TaskEvidenceRecord {
    @TableId(type = IdType.INPUT)
    private String id;
    private String taskId;
    private String evidenceType;
    private String source;
    private String summary;
    private String payload;
    private String agentId;
    private String toolCallId;
    private String contentSha256;
    private LocalDateTime createdAt;
}
