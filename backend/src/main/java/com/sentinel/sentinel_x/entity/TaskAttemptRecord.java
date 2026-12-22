package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

@Data
@TableName("task_attempt")
public class TaskAttemptRecord {
    @TableId(type = IdType.INPUT)
    private String id;
    private String taskId;
    private String hypothesisId;
    private String tool;
    private String fingerprint;
    private String status;
    private String argsHash;
    private String resultHash;
    private String duplicateOf;
    private String agentId;
    private String target;
    private String errorText;
    private String evidenceIds;
    private LocalDateTime createdAt;
}
