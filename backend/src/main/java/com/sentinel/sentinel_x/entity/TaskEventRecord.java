package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

@Data
@TableName("task_event")
public class TaskEventRecord {
    @TableId(type = IdType.AUTO)
    private Long id;
    private String taskId;
    private Long seq;
    private String type;
    private String payload;
    private LocalDateTime createdAt;
}
