package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

/**
 * P4.5：任务级运行时状态（预算计数 + 上下文投影）。
 *
 * <p>替代 worker 里的进程内计数器：步数/秒数/token 落库，重启后可续跑；
 * context 存压缩后的投影摘要，提示词由它重建。</p>
 */
@Data
@TableName("task_context")
public class TaskContextRecord {

    @TableId(type = IdType.INPUT)
    private String taskId;

    /** JSON：投影摘要（target/tree/mechanisms/open_experiments/notes） */
    private String context;

    private Integer steps;

    private Integer secondsSpent;

    private Long tokensSpent;

    private LocalDateTime updatedAt;
}
