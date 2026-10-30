package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.dto.ScanTaskCreateDTO;
import com.sentinel.sentinel_x.entity.ScanTask;
import com.sentinel.sentinel_x.mapper.ScanTaskMapper;
import com.sentinel.sentinel_x.utils.OutboundGuard;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URI;
import java.net.URL;
import java.time.Duration;
import java.util.HashMap;
import java.util.Map;

/**
 * 同步爬虫服务（Agent 用）。
 *
 * Agent 需要"阻塞等爬虫结果"，现有爬虫是异步 MQ 任务。
 * 本服务：创建 scan_task → 轮询 status → 返回 result_json。
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class CrawlerSyncService {

    private static final long POLL_INTERVAL_MS = 500;
    private static final long MAX_WAIT_MS = 15_000;  // 15 秒（原 90s 会长期占用请求线程）超时
    private static final int MAX_JS_BYTES = 500 * 1024;  // fetch-js 单文件上限 500KB

    private final ScanTaskService scanTaskService;
    private final ScanTaskMapper scanTaskMapper;
    private final ObjectMapper objectMapper;

    /** 仅在内网靶场显式开启；默认拒绝私网/回环，元数据地址永远拒绝。 */
    @Value("${crawler.allow-internal:false}")
    private boolean allowInternal;

    /**
     * 同步爬虫：创建任务 → 轮询结果 → 返回 JSON。
     *
     * @return 爬虫结果 Map（含 urls/js_files/forms/api_routes/sensitive_paths/...）
     */
    public Map<String, Object> crawlSync(String url, Integer maxDepth, Integer maxUrls, Long userId) {
        if (url == null || url.isBlank()) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "URL 不能为空");
        }
        // 构造爬虫任务
        ScanTaskCreateDTO dto = new ScanTaskCreateDTO();
        dto.setTaskName("agent-crawl-" + System.currentTimeMillis());
        dto.setTarget(url);
        dto.setScanType("web_crawler");
        Map<String, Object> options = new HashMap<>();
        options.put("max_depth", maxDepth != null ? maxDepth : 3);
        options.put("max_urls", maxUrls != null ? maxUrls : 200);
        options.put("allow_internal", true);   // Agent 内网靶场需要
        options.put("respect_robots", true);
        dto.setOptions(options);
        dto.setAutoReport(false);

        Long taskId = scanTaskService.createTask(dto, userId);
        log.info("Agent 触发同步爬虫: taskId={}, url={}", taskId, url);

        // 轮询
        long start = System.currentTimeMillis();
        ScanTask task = null;
        while (System.currentTimeMillis() - start < MAX_WAIT_MS) {
            task = scanTaskMapper.selectById(taskId);
            if (task == null) {
                throw new BusinessException(ErrorCode.SYSTEM_ERROR, "爬虫任务消失");
            }
            String status = task.getStatus();
            if ("FINISHED".equals(status)) break;
            if ("FAILED".equals(status) || "STOPPED".equals(status)) {
                throw new BusinessException(ErrorCode.SYSTEM_ERROR,
                        "爬虫失败: " + (task.getErrorMsg() == null ? status : task.getErrorMsg()));
            }
            try {
                Thread.sleep(POLL_INTERVAL_MS);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                throw new BusinessException(ErrorCode.SYSTEM_ERROR, "爬虫被中断");
            }
        }

        if (task == null || !"FINISHED".equals(task.getStatus())) {
            throw new BusinessException(ErrorCode.SYSTEM_ERROR,
                    "爬虫超时（>" + (MAX_WAIT_MS / 1000) + "秒），请稍后重试");
        }

        String resultJson = task.getResultJson();
        if (resultJson == null || resultJson.isBlank()) {
            throw new BusinessException(ErrorCode.SYSTEM_ERROR, "爬虫返回空结果");
        }

        try {
            JsonNode root = objectMapper.readTree(resultJson);
            @SuppressWarnings("unchecked")
            Map<String, Object> result = objectMapper.convertValue(root, Map.class);
            result.put("_taskId", taskId);
            log.info("同步爬虫完成: taskId={}, 耗时={}ms", taskId, System.currentTimeMillis() - start);
            return result;
        } catch (Exception e) {
            throw new BusinessException(ErrorCode.SYSTEM_ERROR, "爬虫结果解析失败: " + e.getMessage());
        }
    }

    /**
     * 下载 JS 文件内容（限 500KB）。
     * 用 JDK 11+ 的 HttpClient，零依赖。
     */
    public Map<String, Object> fetchJsContent(String url) {
        if (url == null || url.isBlank()) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "URL 不能为空");
        }
        OutboundGuard.check(url, allowInternal);
        // 简单 SSRF 防护：拒绝内网 IP 和 localhost（大内网靶场场景由 allow-internal 在上层处理）
        try {
            URI uri = URI.create(url);
            String host = uri.getHost();
            if (host == null) {
                // Java URI 对含下划线的主机名（如 heuristic_benz）会返回 null host，
                // 从 authority 里手动剥离 host（去掉端口）
                String authority = uri.getAuthority();
                if (authority != null) {
                    // 去掉 userinfo（如果有）
                    int at = authority.indexOf('@');
                    if (at >= 0) authority = authority.substring(at + 1);
                    // 去掉端口
                    int colon = authority.indexOf(':');
                    host = colon > 0 ? authority.substring(0, colon) : authority;
                }
            }
            if (host == null || host.isBlank()) {
                throw new BusinessException(ErrorCode.PARAM_ERROR, "无效 URL");
            }
            // 只允许 http/https
            if (!"http".equalsIgnoreCase(uri.getScheme()) && !"https".equalsIgnoreCase(uri.getScheme())) {
                throw new BusinessException(ErrorCode.PARAM_ERROR, "仅支持 http/https");
            }
        } catch (BusinessException e) {
            throw e;
        } catch (Exception e) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "URL 解析失败");
        }

        try {
            // 用 HttpURLConnection（而非 java.net.http.HttpClient）：
            // HttpClient 内部严格校验 host（RFC 2396），下划线主机名（如 heuristic_benz）会被拒，
            // 抛 IllegalArgumentException: unsupported URI。HttpURLConnection 对 host 宽松。
            URL u = new URL(url);
            HttpURLConnection conn = (HttpURLConnection) u.openConnection();
            conn.setRequestMethod("GET");
            conn.setConnectTimeout(10_000);
            conn.setReadTimeout(30_000);
            // 不自动跟随重定向：每一跳都必须重新过 OutboundGuard，避免 302→内网/元数据
            conn.setInstanceFollowRedirects(false);
            conn.setRequestProperty("User-Agent", "SentinelX-Agent/1.0");
            conn.connect();

            int status = conn.getResponseCode();
            if (status >= 300 && status < 400) {
                conn.disconnect();
                throw new BusinessException(ErrorCode.SYSTEM_ERROR,
                        "JS 下载遇到重定向（已禁用自动跟随，防止 SSRF）: HTTP " + status);
            }
            if (status < 200 || status >= 400) {
                conn.disconnect();
                throw new BusinessException(ErrorCode.SYSTEM_ERROR, "JS 下载失败: HTTP " + status);
            }

            // 读取 body（限 MAX_JS_BYTES，超长截断）
            byte[] body;
            boolean truncated = false;
            try (InputStream in = conn.getInputStream();
                 ByteArrayOutputStream out = new ByteArrayOutputStream()) {
                byte[] buf = new byte[8192];
                int n;
                int total = 0;
                while ((n = in.read(buf)) != -1) {
                    if (total + n > MAX_JS_BYTES) {
                        out.write(buf, 0, MAX_JS_BYTES - total);
                        truncated = true;
                        break;
                    }
                    out.write(buf, 0, n);
                    total += n;
                }
                body = out.toByteArray();
            } finally {
                conn.disconnect();
            }

            String content = new String(body, java.nio.charset.StandardCharsets.UTF_8);
            Map<String, Object> result = new HashMap<>();
            result.put("url", url);
            result.put("content", content);
            result.put("size", body.length);
            result.put("truncated", truncated);
            log.info("下载 JS: url={}, size={}B, truncated={}", url, body.length, truncated);
            return result;
        } catch (BusinessException e) {
            throw e;
        } catch (Exception e) {
            log.warn("JS 下载失败: url={}, err={}", url, e.getMessage(), e);
            throw new BusinessException(ErrorCode.SYSTEM_ERROR, "JS 下载失败: " + e.getMessage());
        }
    }
}
