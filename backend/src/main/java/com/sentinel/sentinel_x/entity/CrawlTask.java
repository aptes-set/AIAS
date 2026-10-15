package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.math.BigDecimal;
import java.time.LocalDateTime;

@Data
@TableName("crawl_task")
public class CrawlTask {
    @TableId(type = IdType.AUTO)
    private Long id;
    private Long scanTaskId;
    private String taskName;
    private String seedUrl;
    private String targetDomain;
    private Integer maxDepth;
    private Integer maxUrls;
    private String status;
    private Integer crawledUrls;
    private Integer apiCount;
    private Integer jsCount;
    private Integer sensitiveCount;
    private BigDecimal elapsedSeconds;
    private Long userId;
    private LocalDateTime createTime;
    private LocalDateTime finishTime;
}
