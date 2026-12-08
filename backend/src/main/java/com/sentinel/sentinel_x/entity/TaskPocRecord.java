package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * P5：可复现 PoC。verified=1 才允许把 finding 置为 confirmed（P5-05 硬门禁）。
 */
@Data
@TableName("task_poc")
public class TaskPocRecord {
    @TableId(type = IdType.INPUT)
    private String id;
    private String taskId;
    private String findingId;
    private String name;
    /** 原始请求（HTTP 报文 / curl 命令），replay 与报告正文都用它。 */
    private String requestRaw;
    private String responseRaw;
    private String reproduceSteps;
    private String expectedResult;
    private String evidenceIds;
    /** low | medium | high */
    private String confidence;
    /** 0/1：只有 1 才算“已复现”，才能支撑 confirmed finding。 */
    private Integer verified;
    private LocalDateTime createdAt;
}
