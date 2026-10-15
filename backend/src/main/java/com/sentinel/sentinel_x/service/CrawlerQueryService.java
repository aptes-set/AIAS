package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.sentinel.sentinel_x.dto.CrawlTaskQueryDTO;
import com.sentinel.sentinel_x.entity.CrawlFinding;
import com.sentinel.sentinel_x.entity.CrawlPage;
import com.sentinel.sentinel_x.entity.CrawlTask;

import java.util.List;

public interface CrawlerQueryService {
    IPage<CrawlTask> pageTasks(CrawlTaskQueryDTO dto, Long userId);
    CrawlTask getTask(Long id, Long userId);
    List<CrawlFinding> listFindings(Long taskId, String type, Long userId);
    List<CrawlPage> listPages(Long taskId, Long userId);
    void deleteTask(Long id, Long userId);
}
