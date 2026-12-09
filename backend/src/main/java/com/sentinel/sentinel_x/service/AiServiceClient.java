package com.sentinel.sentinel_x.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.entity.UserAiConfig;
import com.sentinel.sentinel_x.tenant.TenantContext;
import com.sentinel.sentinel_x.tenant.TenantContextHolder;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.web.client.HttpClientErrorException;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;

import java.util.Map;

/**
 * AI 中台（FastAPI）客户端：封装后端 → AI 服务的 HTTP 转发。
 *
 * - 超时控制：连接/读取超时独立配置（见 application.yml ai.service.*）；
 * - 失败统一转换为 BusinessException，不向外泄露 AI 服务内部细节；
 * - BYOK：调用方可传 UserAiConfig（含解密后的明文 key），通过 X-User-* 请求头
 *   转发给 AI 中台；未传时回落到 AI 中台的全局环境变量。
 */
@Component
public class AiServiceClient {

    private static final Logger log = LoggerFactory.getLogger(AiServiceClient.class);

    private final RestClient restClient;
    private final ObjectMapper objectMapper;
    private final String internalToken;

    public AiServiceClient(
            @Value("${ai.service.url}") String baseUrl,
            @Value("${ai.service.connect-timeout-ms:3000}") int connectTimeoutMs,
            @Value("${ai.service.read-timeout-ms:60000}") int readTimeoutMs,
            @Value("${INTERNAL_API_TOKEN:}") String internalToken,
            ObjectMapper objectMapper) {
        SimpleClientHttpRequestFactory factory = new SimpleClientHttpRequestFactory();
        factory.setConnectTimeout(connectTimeoutMs);
        factory.setReadTimeout(readTimeoutMs);
        this.restClient = RestClient.builder()
                .baseUrl(baseUrl)
                .requestFactory(factory)
                .build();
        this.objectMapper = objectMapper;
        this.internalToken = internalToken == null ? "" : internalToken;
        log.info("AI 服务客户端就绪：url={}, connectTimeout={}ms, readTimeout={}ms",
                baseUrl, connectTimeoutMs, readTimeoutMs);
    }

    /** 无用户配置版本（用于系统内部调用，走 AI 中台全局 env 的 Key） */
    public JsonNode postForJson(String path, Map<String, Object> body) {
        return postForJson(path, body, null);
    }

    /** 读取型内部接口（如能力清单），同样带内网 token。 */
    public JsonNode getForJson(String path) {
        try {
            var spec = restClient.get().uri(path);
            if (!internalToken.isBlank()) {
                spec = spec.header("X-Internal-Token", internalToken);
            }
            spec = withTenant(spec);
            String raw = spec.retrieve().body(String.class);
            JsonNode node = objectMapper.readTree(raw == null ? "" : raw);
            if (node == null) {
                throw new BusinessException(ErrorCode.SYSTEM_ERROR, "AI 服务返回格式异常");
            }
            return node;
        } catch (RestClientException e) {
            log.warn("AI 服务读取失败：path={}, err={}", path, e.getMessage());
            throw new BusinessException(ErrorCode.SYSTEM_ERROR, "AI 服务暂不可用，请稍后重试");
        } catch (BusinessException e) {
            throw e;
        } catch (Exception e) {
            log.warn("AI 服务响应解析失败：path={}, err={}", path, e.getMessage());
            throw new BusinessException(ErrorCode.SYSTEM_ERROR, "AI 服务返回格式异常");
        }
    }

    /**
     * P14：把当前租户身份写进请求头。
     *
     * <p>来源是 {@link TenantContextHolder}（由知道 taskId 的入口设置），
     * 没设置就不带——AI 侧据此 fail-closed，绝不替调用方猜成 public。</p>
     */
    private RestClient.RequestHeadersSpec<?> withTenant(RestClient.RequestHeadersSpec<?> spec) {
        TenantContext tenant = TenantContextHolder.get();
        if (tenant == null) {
            return spec;
        }
        return spec.header("X-Tenant", tenant.tenant())
                .header("X-Roles", tenant.rolesHeader());
    }

    /** 同 {@link #withTenant(RestClient.RequestHeadersSpec)}，但保留「还能带 body」的静态类型。 */
    private RestClient.RequestBodySpec withTenant(RestClient.RequestBodySpec spec) {
        TenantContext tenant = TenantContextHolder.get();
        if (tenant == null) {
            return spec;
        }
        return spec.header("X-Tenant", tenant.tenant())
                .header("X-Roles", tenant.rolesHeader());
    }

    /**
     * BYOK 主入口：带用户 AI 配置。
     * 注意：userCfg.getApiKeyEnc() 此处约定为「已解密的明文 key」，
     * 由 UserAiConfigService.getActiveForCall() 负责解密。
     */
    public JsonNode postForJson(String path, Map<String, Object> body, UserAiConfig userCfg) {
        long start = System.currentTimeMillis();
        JsonNode node = doPostForJson(path, body, userCfg);
        log.debug("AI 调用完成：path={}, 耗时={}ms, provider={}",
                path, System.currentTimeMillis() - start,
                userCfg != null ? userCfg.getProvider() : "(全局)");
        return node;
    }

    private JsonNode doPostForJson(String path, Map<String, Object> body, UserAiConfig userCfg) {
        try {
            var spec = restClient.post()
                    .uri(path)
                    .header("Content-Type", "application/json");
            if (!internalToken.isBlank()) {
                spec = spec.header("X-Internal-Token", internalToken);
            }
            if (userCfg != null) {
                spec = spec.header("X-User-Provider", safe(userCfg.getProvider()))
                           .header("X-User-Api-Key", safe(userCfg.getApiKeyEnc()))
                           .header("X-User-Model", safe(userCfg.getModel()));
                if (userCfg.getBaseUrl() != null && !userCfg.getBaseUrl().isBlank()) {
                    spec = spec.header("X-User-Base-Url", userCfg.getBaseUrl());
                }
            }
            spec = withTenant(spec);
            String raw = spec.body(body).retrieve().body(String.class);
            JsonNode node = objectMapper.readTree(raw == null ? "" : raw);
            if (node == null || !node.isObject()) {
                throw new BusinessException(ErrorCode.SYSTEM_ERROR, "AI 服务返回格式异常");
            }
            return node;
        } catch (HttpClientErrorException e) {
            // 4xx 是业务语义（会话不属于当前任务 / 冷却中 / 步骤不存在），不能统一报“服务不可用”。
            String detail = aiErrorMessage(e);
            log.warn("AI 服务拒绝调用：path={}, status={}, detail={}", path, e.getStatusCode(), detail);
            throw new BusinessException(mapClientError(e), detail);
        } catch (RestClientException e) {
            log.warn("AI 服务调用失败：path={}, err={}", path, e.getMessage());
            throw new BusinessException(ErrorCode.SYSTEM_ERROR, "AI 服务暂不可用，请稍后重试或联系管理员");
        } catch (BusinessException e) {
            throw e;
        } catch (Exception e) {
            log.warn("AI 服务响应解析失败：path={}, err={}", path, e.getMessage());
            throw new BusinessException(ErrorCode.SYSTEM_ERROR, "AI 服务返回格式异常");
        }
    }

    /** 提取 FastAPI 的 {"detail": "..."} 错误文案，去掉内部堆栈。 */
    private String aiErrorMessage(HttpClientErrorException e) {
        try {
            JsonNode body = objectMapper.readTree(e.getResponseBodyAsString());
            String detail = body == null ? null : body.path("detail").asText(null);
            if (detail != null && !detail.isBlank()) {
                return detail.length() > 200 ? detail.substring(0, 200) + "…" : detail;
            }
        } catch (Exception ignored) {
            // 保留下面的兜底文案
        }
        return "AI 服务拒绝了本次请求（HTTP " + e.getStatusCode().value() + "）";
    }

    private Integer mapClientError(HttpClientErrorException e) {
        int status = e.getStatusCode().value();
        return switch (status) {
            case 403 -> ErrorCode.NO_PERMISSION;
            case 404, 410, 400, 422, 429 -> ErrorCode.PARAM_ERROR;
            default -> ErrorCode.SYSTEM_ERROR;
        };
    }

    private String safe(String v) { return v == null ? "" : v; }
}
