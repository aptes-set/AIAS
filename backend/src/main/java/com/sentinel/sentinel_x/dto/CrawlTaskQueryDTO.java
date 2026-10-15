package com.sentinel.sentinel_x.dto;

import lombok.Data;

@Data
public class CrawlTaskQueryDTO {
    private Integer pageNum = 1;
    private Integer pageSize = 10;
    private String status;
    private String keyword;
}
