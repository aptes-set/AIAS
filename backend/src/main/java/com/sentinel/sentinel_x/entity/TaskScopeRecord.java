package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

@Data
@TableName("task_scope")
public class TaskScopeRecord {
    @TableId(value = "task_id", type = IdType.INPUT)
    private String taskId;
    private String scope;
    private Integer readOnly;
    private LocalDateTime createdAt;
}
