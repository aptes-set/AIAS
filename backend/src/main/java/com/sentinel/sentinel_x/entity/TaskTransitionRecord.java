package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

@Data
@TableName("task_transition")
public class TaskTransitionRecord {
    @TableId(type = IdType.AUTO)
    private Long id;
    private String taskId;
    private String fromState;
    private String toState;
    private String actor;
    private String reason;
    private String metadata;
    private LocalDateTime createdAt;
}
