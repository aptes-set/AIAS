package com.sentinel.sentinel_x.task;

import com.sentinel.sentinel_x.service.HttpExchangeArchiveService;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.util.Map;

/**
 * 6.0 0.13：证据归档定时任务（每天 03:00）。
 * 把 create_time 超 retention-days 且仍有 body 的 http_exchange：
 *   - body 打包 zlib 写 http_exchange_archive
 *   - 主表 body 置 NULL
 */
@Component
@RequiredArgsConstructor
@Slf4j
public class HttpExchangeArchiveTask {

    @Value("${archive.retention-days:30}")
    private int retentionDays;

    private final HttpExchangeArchiveService archiveService;

    @Scheduled(cron = "0 0 3 * * ?")
    public void run() {
        try {
            Map<String, Object> r = archiveService.archiveOlderThan(retentionDays);
            int archived = ((Number) r.get("archived")).intValue();
            if (archived > 0) {
                log.info("Archive: scanned={} archived={} errors={} threshold={}",
                        r.get("scanned"), archived, r.get("errors"), r.get("threshold"));
            }
        } catch (Exception e) {
            log.error("Archive task 失败", e);
        }
    }
}