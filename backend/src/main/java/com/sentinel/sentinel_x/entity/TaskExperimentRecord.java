package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * P5：一次实验记录（方法 + 请求/响应 + 结论），挂在 claim 上。
 */
@Data
@TableName("task_experiment")
public class TaskExperimentRecord {
    @TableId(type = IdType.INPUT)
    private String id;
    private String taskId;
    private String claimId;
    private String method;
    private String request;
    private String response;
    /** confirmed | refuted | inconclusive | error */
    private String outcome;
    private String summary;
    private String evidenceIds;
    private LocalDateTime createdAt;
}
