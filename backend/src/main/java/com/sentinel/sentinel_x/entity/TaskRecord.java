package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * AIAS 8.0 task row. UUID is the only task id exposed to clients.
 */
@Data
@TableName("task")
public class TaskRecord {
    @TableId(type = IdType.INPUT)
    private String id;
    private Long userId;
    private String targetUrl;
    private String mode;
    private String state;
    private Integer stopRequested;
    private String finalizeReason;
    private LocalDateTime createdAt;
    private LocalDateTime updatedAt;
    private LocalDateTime startedAt;
    private LocalDateTime finishedAt;
    private Integer version;
}
