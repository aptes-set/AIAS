package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.time.LocalDateTime;

@Data
@TableName("crawl_finding")
public class CrawlFinding {
    @TableId(type = IdType.AUTO)
    private Long id;
    private Long crawlTaskId;
    private String findingType;
    private String value;
    private String sourceUrl;
    private String riskLevel;
    private String extra;
    private LocalDateTime createTime;
}
