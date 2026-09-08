package com.sentinel.sentinel_x.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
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
 *   不向外泄露 AI 服务内部细节；
 * - 商业化计费：每次调用前置余额校验、事后按真实 token 计量扣费
 *   （AiBillingService；匿名/系统上下文自动跳过计费）。
 */
@Component
public class AiServiceClient {

    private static final Logger log = LoggerFactory.getLogger(AiServiceClient.class);

    private final RestClient restClient;
    private final ObjectMapper objectMapper;
    private final AiBillingService aiBillingService;

    public AiServiceClient(
            @Value("${ai.service.url}") String baseUrl,
            @Value("${ai.service.connect-timeout-ms:3000}") int connectTimeoutMs,
            @Value("${ai.service.read-timeout-ms:60000}") int readTimeoutMs,
            ObjectMapper objectMapper,
            AiBillingService aiBillingService) {
        SimpleClientHttpRequestFactory factory = new SimpleClientHttpRequestFactory();
        factory.setConnectTimeout(connectTimeoutMs);
        factory.setReadTimeout(readTimeoutMs);
        this.restClient = RestClient.builder()
                .baseUrl(baseUrl)
                .requestFactory(factory)
                .build();
        this.objectMapper = objectMapper;
        this.aiBillingService = aiBillingService;
        log.info("AI 服务客户端就绪：url={}, connectTimeout={}ms, readTimeout={}ms", baseUrl, connectTimeoutMs, readTimeoutMs);
    }

    /**
     * 通用 POST 转发（含计费）：调用前校验调用者钱包余额，调用后按真实
     * token 用量扣费并把计费摘要附加到响应的 billing 字段。
     *
     * @param path AI 服务路径，如 /api/v1/analyze-js
     * @param body 转发载荷
     */
    public JsonNode postForJson(String path, Map<String, Object> body) {
        Long userId = aiBillingService.preCheck();
        long start = System.currentTimeMillis();
        JsonNode node = doPostForJson(path, body);
        long durationMs = System.currentTimeMillis() - start;
        try {
            Map<String, Object> billing = aiBillingService.recordUsage(userId, path, durationMs, node);
            if (billing != null && node instanceof ObjectNode objectNode) {
                objectNode.set("billing", objectMapper.valueToTree(billing));
            }
        } catch (Exception e) {
            // 计费环节异常不影响 AI 结果返回（AiBillingService 内部已兜底记录）
            log.warn("计费摘要附加失败：path={}", path);
        }
        return node;
    }

    private JsonNode doPostForJson(String path, Map<String, Object> body) {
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
