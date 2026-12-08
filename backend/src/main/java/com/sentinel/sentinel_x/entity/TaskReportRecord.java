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
}
