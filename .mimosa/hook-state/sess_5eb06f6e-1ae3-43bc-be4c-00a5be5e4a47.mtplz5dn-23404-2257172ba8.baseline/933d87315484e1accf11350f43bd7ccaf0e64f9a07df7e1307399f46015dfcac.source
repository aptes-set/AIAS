package com.sentinel.sentinel_x.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;

import java.util.Map;

/**
 * AI 中台（FastAPI）客户端：封装后端 → AI 服务的 HTTP 转发。
 *
 * - 超时控制：连接/读取超时独立配置（见 application.yml ai.service.*），
 *   避免 AI 服务响应慢拖垮后端工作线程（模块七）；
 * - 失败统一转换为 BusinessException，由全局异常处理器返回友好错误，
 *   不向外泄露 AI 服务内部细节。
 */
@Component
public class AiServiceClient {

    private static final Logger log = LoggerFactory.getLogger(AiServiceClient.class);

    private final RestClient restClient;
    private final ObjectMapper objectMapper;

    public AiServiceClient(
            @Value("${ai.service.url}") String baseUrl,
            @Value("${ai.service.connect-timeout-ms:3000}") int connectTimeoutMs,
            @Value("${ai.service.read-timeout-ms:60000}") int readTimeoutMs,
            ObjectMapper objectMapper) {
        SimpleClientHttpRequestFactory factory = new SimpleClientHttpRequestFactory();
        factory.setConnectTimeout(connectTimeoutMs);
        factory.setReadTimeout(readTimeoutMs);
        this.restClient = RestClient.builder()
                .baseUrl(baseUrl)
                .requestFactory(factory)
                .build();
        this.objectMapper = objectMapper;
        log.info("AI 服务客户端就绪：url={}, connectTimeout={}ms, readTimeout={}ms", baseUrl, connectTimeoutMs, readTimeoutMs);
    }

    /**
     * 通用 POST 转发：返回 AI 服务 JSON 响应（非本系统 Result 包装）。
     *
     * @param path AI 服务路径，如 /api/v1/analyze-js
     * @param body 转发载荷
     */
    public JsonNode postForJson(String path, Map<String, Object> body) {
        try {
            String raw = restClient.post()
                    .uri(path)
                    .header("Content-Type", "application/json")
                    .body(body)
                    .retrieve()
                    .body(String.class);
            JsonNode node = objectMapper.readTree(raw == null ? "" : raw);
            if (node == null || !node.isObject()) {
                throw new BusinessException(ErrorCode.SYSTEM_ERROR, "AI 服务返回格式异常");
            }
            return node;
        } catch (RestClientException e) {
            // 连接失败/超时/4xx/5xx 统一降级为业务异常，避免堆栈外泄
            log.warn("AI 服务调用失败：path={}, err={}", path, e.getMessage());
            throw new BusinessException(ErrorCode.SYSTEM_ERROR, "AI 服务暂不可用，请稍后重试或联系管理员");
        } catch (BusinessException e) {
            throw e;
        } catch (Exception e) {
            log.warn("AI 服务响应解析失败：path={}, err={}", path, e.getMessage());
            throw new BusinessException(ErrorCode.SYSTEM_ERROR, "AI 服务返回格式异常");
        }
    }
}
