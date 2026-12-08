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
    private LocalDateTime createdAt;
}
