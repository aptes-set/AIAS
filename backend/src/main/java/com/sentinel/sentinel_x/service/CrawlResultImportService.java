package com.sentinel.sentinel_x.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.entity.ScanTask;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.sql.Timestamp;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.Iterator;
import java.util.List;

@Slf4j
@Service
@RequiredArgsConstructor
public class CrawlResultImportService {

    private final JdbcTemplate jdbcTemplate;
    private final ObjectMapper objectMapper;

    @Transactional(rollbackFor = Exception.class)
    public Long importFromCrawlResult(ScanTask scanTask, String resultJson) {
        if (resultJson == null || resultJson.isBlank()) {
            log.warn("爬虫结果为空，跳过入库: scanTaskId={}", scanTask.getId());
            return null;
        }
        JsonNode root;
        try {
            root = objectMapper.readTree(resultJson);
        } catch (Exception e) {
            log.error("爬虫结果 JSON 解析失败: scanTaskId={}", scanTask.getId(), e);
            return null;
        }
        Long crawlTaskId = insertCrawlTask(scanTask, root);
        if (crawlTaskId == null) return null;
        int pageCount = insertPages(crawlTaskId, root.path("pages"));
        int findingCount = insertFindings(crawlTaskId, root.path("findings"));
        log.info("爬虫入库完成: crawlTaskId={}, pages={}, findings={}",
                crawlTaskId, pageCount, findingCount);
        return crawlTaskId;
    }

    private Long insertCrawlTask(ScanTask scanTask, JsonNode root) {
        try {
            String seedUrl = root.path("seed_url").asText("");
            String targetDomain = root.path("target_domain").asText(null);
            int crawledUrls = root.path("crawled_urls").asInt(0);
            double elapsed = root.path("elapsed_seconds").asDouble(0);
            JsonNode summary = root.path("findings_summary");
            String taskName = "爬虫-" + (targetDomain != null ? targetDomain : scanTask.getTarget())
                    + "-" + System.currentTimeMillis();
            jdbcTemplate.update(
                "INSERT INTO crawl_task (scan_task_id, task_name, seed_url, target_domain, " +
                "max_depth, max_urls, status, crawled_urls, api_count, js_count, sensitive_count, " +
                "elapsed_seconds, user_id, create_time, finish_time) " +
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                scanTask.getId(), taskName, seedUrl, targetDomain,
                3, 500, "FINISHED", crawledUrls,
                summary.path("API").asInt(0),
                summary.path("JS").asInt(0),
                summary.path("SENSITIVE").asInt(0),
                elapsed, scanTask.getUserId(),
                Timestamp.valueOf(LocalDateTime.now()),
                Timestamp.valueOf(LocalDateTime.now()));
            return jdbcTemplate.queryForObject("SELECT LAST_INSERT_ID()", Long.class);
        } catch (Exception e) {
            log.error("写 crawl_task 失败: scanTaskId={}", scanTask.getId(), e);
            return null;
        }
    }

    private int insertPages(Long crawlTaskId, JsonNode pages) {
        if (!pages.isArray()) return 0;
        List<Object[]> batch = new ArrayList<>();
        Iterator<JsonNode> it = pages.iterator();
        while (it.hasNext()) {
            JsonNode p = it.next();
            batch.add(new Object[]{
                crawlTaskId, truncate(p.path("url").asText(""), 2048),
                p.path("depth").asInt(0), p.path("status").asInt(0),
                truncate(p.path("content_type").asText(null), 128),
                p.path("content_length").asInt(0),
                truncate(p.path("title").asText(null), 500),
                p.path("elapsed").asDouble(0),
                Timestamp.valueOf(LocalDateTime.now())
            });
        }
        if (batch.isEmpty()) return 0;
        jdbcTemplate.batchUpdate(
            "INSERT INTO crawl_page (crawl_task_id, url, depth, status, content_type, " +
            "content_length, title, elapsed, create_time) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            batch);
        return batch.size();
    }

    private int insertFindings(Long crawlTaskId, JsonNode findings) {
        if (!findings.isArray()) return 0;
        List<Object[]> batch = new ArrayList<>();
        Iterator<JsonNode> it = findings.iterator();
        while (it.hasNext()) {
            JsonNode f = it.next();
            batch.add(new Object[]{
                crawlTaskId, truncate(f.path("type").asText(""), 20),
                truncate(f.path("value").asText(""), 2048),
                truncate(f.path("source").asText(null), 2048),
                f.path("risk").asText("INFO"),
                f.has("extra") ? f.get("extra").toString() : null,
                Timestamp.valueOf(LocalDateTime.now())
            });
        }
        if (batch.isEmpty()) return 0;
        jdbcTemplate.batchUpdate(
            "INSERT INTO crawl_finding (crawl_task_id, finding_type, value, source_url, " +
            "risk_level, extra, create_time) VALUES (?, ?, ?, ?, ?, ?, ?)",
            batch);
        return batch.size();
    }

    private String truncate(String s, int max) {
        if (s == null) return null;
        return s.length() <= max ? s : s.substring(0, max);
    }
}
