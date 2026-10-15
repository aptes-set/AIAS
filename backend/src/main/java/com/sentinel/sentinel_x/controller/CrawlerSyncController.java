package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.service.CrawlerSyncService;
import com.sentinel.sentinel_x.service.UserAccountService;
import lombok.Data;
import lombok.RequiredArgsConstructor;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.bind.annotation.*;

import java.util.Map;

/**
 * Agent 专用同步爬虫接口（不暴露给前端普通用户）。
 * 权限：所有登录用户可用（BYOK 用户自己的 key，无平台费用）。
 */
@RestController
@RequestMapping("/api/crawler")
@RequiredArgsConstructor
public class CrawlerSyncController {

    private final CrawlerSyncService crawlerSyncService;
    private final UserAccountService userAccountService;

    /** 同步爬虫：阻塞直到完成或超时 */
    @PostMapping("/sync-crawl")
    public Result<Map<String, Object>> syncCrawl(@RequestBody SyncCrawlRequest req) {
        return Result.success(crawlerSyncService.crawlSync(
                req.getUrl(), req.getMaxDepth(), req.getMaxUrls(), uid()));
    }

    /** 下载 JS 内容（Agent 用） */
    @GetMapping("/fetch-js")
    public Result<Map<String, Object>> fetchJs(@RequestParam String url) {
        return Result.success(crawlerSyncService.fetchJsContent(url));
    }

    private Long uid() {
        String username = SecurityContextHolder.getContext().getAuthentication().getName();
        return userAccountService.getUserIdByUsername(username);
    }

    @Data
    public static class SyncCrawlRequest {
        private String url;
        private Integer maxDepth;
        private Integer maxUrls;
    }
}
