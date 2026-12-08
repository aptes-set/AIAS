package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

@Data
@TableName("task_tree")
public class TaskTreeRecord {
    @TableId(value = "task_id", type = IdType.INPUT)
    private String taskId;
    private String tree;
    private Integer version;
    private LocalDateTime updatedAt;
}
