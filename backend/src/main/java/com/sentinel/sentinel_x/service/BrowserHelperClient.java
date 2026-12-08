package com.sentinel.sentinel_x.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * Calls the Windows-host Playwright helper. The helper owns the real browser
 * window; AIAS never stores credentials from this path.
 *
 * 契约（与 host helper 定稿一致）：三个接口都必须带 task_id；
 * helper 侧会拒绝缺 task_id 的请求（400），并在跨任务使用时返回 403。
 */
@Component
public class BrowserHelperClient {

    private final RestClient client;
    private final ObjectMapper objectMapper;

    public BrowserHelperClient(@Value("${browser.helper.url:http://host.docker.internal:18800}") String baseUrl,
                               ObjectMapper objectMapper) {
        this.client = RestClient.builder().baseUrl(baseUrl).build();
        this.objectMapper = objectMapper;
    }

    /** 打开浏览器会话；task_id 由 helper 用于绑定会话归属。 */
    public JsonNode open(String url, String taskId) {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("url", url == null ? "about:blank" : url);
        body.put("task_id", taskId);
        return call("/open", body);
    }

    /** 查询会话状态；跨任务复用 session_id 时 helper 返回 403。 */
    public JsonNode status(String sessionId, String taskId) {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("session_id", sessionId);
        body.put("task_id", taskId);
        return call("/status", body);
    }

    /** 关闭会话；同样带 task_id 做归属校验。 */
    public JsonNode close(String sessionId, String taskId) {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("session_id", sessionId);
        body.put("task_id", taskId);
        return call("/close", body);
    }

    private JsonNode call(String path, Map<String, Object> body) {
        try {
            String raw = client.post().uri(path).body(body).retrieve().body(String.class);
            return objectMapper.readTree(raw == null ? "{}" : raw);
        } catch (Exception e) {
            throw new BusinessException(ErrorCode.SYSTEM_ERROR,
                    "浏览器 helper 未启动或不可达: " + e.getMessage());
        }
    }
}
