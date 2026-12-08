package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * P5：可验证断言（claim）。同一个 task 内 claim_key 唯一，
 * 因此写入按 (task_id, claim_key) 幂等 upsert。
 */
@Data
@TableName("task_claim")
public class TaskClaimRecord {
    @TableId(type = IdType.INPUT)
    private String id;
    private String taskId;
    private String claimKey;
    private String statement;
    /** open | supported | refuted | unknown */
    private String status;
    private String hypothesisId;
    private LocalDateTime createdAt;
    private LocalDateTime updatedAt;
}
