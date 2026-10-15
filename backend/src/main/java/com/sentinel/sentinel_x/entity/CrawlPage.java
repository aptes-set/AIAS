package com.sentinel.sentinel_x.entity;

import com.baomidou.mybatisplus.annotation.IdType;
import com.baomidou.mybatisplus.annotation.TableId;
import com.baomidou.mybatisplus.annotation.TableName;
import lombok.Data;

import java.math.BigDecimal;
import java.time.LocalDateTime;

@Data
@TableName("crawl_page")
public class CrawlPage {
    @TableId(type = IdType.AUTO)
    private Long id;
    private Long crawlTaskId;
    private String url;
    private Integer depth;
    private Integer status;
    private String contentType;
    private Integer contentLength;
    private String title;
    private BigDecimal elapsed;
    private LocalDateTime createTime;
}
