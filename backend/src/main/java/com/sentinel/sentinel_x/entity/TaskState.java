package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;

import java.time.LocalDateTime;

/**
 * 任务状态投影（V39 {@code task_state}）。语义对齐 sqlite 侧
 * {@code app/db/schema_b1.sql}：一行 = 一个任务此刻的 state + 乐观锁 version。
 *
 * <p>{@code version} 从 0 起，每次成功迁移 +1；谁手里是旧版本，谁的 CAS 就该失败。
 * {@code state} 取值域 = {@code common/TaskStatus} 的 code()：
 * WAITING / RUNNING / FINISHED / FAILED / STOPPED。</p>
 */
@TableName("task_state")
public class TaskState {

    @TableId(value = "task_id", type = IdType.INPUT)
    private String taskId;

    private String state;

    private Long version;

    private LocalDateTime updatedAt;

    public String getTaskId() { return taskId; }
    public void setTaskId(String taskId) { this.taskId = taskId; }

    public String getState() { return state; }
    public void setState(String state) { this.state = state; }

    public Long getVersion() { return version; }
    public void setVersion(Long version) { this.version = version; }

    public LocalDateTime getUpdatedAt() { return updatedAt; }
    public void setUpdatedAt(LocalDateTime updatedAt) { this.updatedAt = updatedAt; }
}
