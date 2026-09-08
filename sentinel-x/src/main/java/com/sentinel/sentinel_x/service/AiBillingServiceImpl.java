package com.sentinel.sentinel_x.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.entity.TokenUsage;
import lombok.extern.slf4j.Slf4j;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.stereotype.Service;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * AI 计费实现：
 * - token 计量优先取 AI 响应中的 usage（prompt_tokens / completion_tokens，
 *   OpenAI 兼容口径）；缺失时按响应字符长度 /4 估算（仅计费兜底，不作为监控口径）；
 * - 费用 = (输入 + 输出) / 1000 × 模型单价，四舍五入到 4 位小数；
 * - 未知/漏配模型按 AiModelService 兜底单价计费，防止漏计费。
 */
@Slf4j
@Service
public class AiBillingServiceImpl implements AiBillingService {

    private final WalletService walletService;
    private final AiModelService aiModelService;
    private final UserAccountService userAccountService;

    public AiBillingServiceImpl(WalletService walletService,
                                AiModelService aiModelService,
                                UserAccountService userAccountService) {
        this.walletService = walletService;
        this.aiModelService = aiModelService;
        this.userAccountService = userAccountService;
    }

    @Override
    public Long preCheck() {
        Long userId = currentUserIdOrNull();
        if (userId != null) {
            walletService.requirePositiveBalance(userId);
        }
        return userId;
    }

    /** 请求线程内解析当前登录用户；匿名/系统上下文返回 null（不计费） */
    private Long currentUserIdOrNull() {
        Authentication auth = SecurityContextHolder.getContext().getAuthentication();
        if (auth == null || !auth.isAuthenticated() || auth.getName() == null) {
            return null;
        }
        try {
            return userAccountService.getUserIdByUsername(auth.getName());
        } catch (Exception e) {
            log.warn("计费上下文解析用户失败：{}", auth.getName());
            return null;
        }
    }

    @Override
    public Map<String, Object> recordUsage(Long userId, String endpoint, long durationMs,
                                           JsonNode aiResponse) {
        if (userId == null || aiResponse == null || !aiResponse.isObject()) {
            return null;
        }
        try {
            String model = textOr(aiResponse.get("model"), "unknown");
            String provider = textOr(aiResponse.get("provider"), "");
            JsonNode usageNode = aiResponse.get("usage");
            int inputTokens;
            int outputTokens;
            if (usageNode != null && usageNode.isObject()) {
                inputTokens = intOr(usageNode.get("prompt_tokens"), usageNode.get("input_tokens"));
                outputTokens = intOr(usageNode.get("completion_tokens"), usageNode.get("output_tokens"));
            } else {
                // 兜底估算：响应文本长度 / 4（仅计费兜底口径）
                int chars = aiResponse.toString().length();
                inputTokens = 0;
                outputTokens = Math.max(1, chars / 4);
            }

            BigDecimal price = aiModelService.resolvePrice(model);
            BigDecimal credits = BigDecimal.valueOf(inputTokens + outputTokens)
                    .divide(BigDecimal.valueOf(1000), 6, RoundingMode.HALF_UP)
                    .multiply(price)
                    .setScale(4, RoundingMode.HALF_UP);

            TokenUsage usage = new TokenUsage();
            usage.setUserId(userId);
            usage.setProvider(provider);
            usage.setModel(model);
            usage.setEndpoint(endpoint == null ? "" : endpoint);
            usage.setInputTokens(inputTokens);
            usage.setOutputTokens(outputTokens);
            usage.setDurationMs((int) Math.min(durationMs, Integer.MAX_VALUE));
            usage.setCredits(credits);
            walletService.consume(usage);

            Map<String, Object> summary = new LinkedHashMap<>();
            summary.put("provider", usage.getProvider());
            summary.put("model", usage.getModel());
            summary.put("inputTokens", usage.getInputTokens());
            summary.put("outputTokens", usage.getOutputTokens());
            summary.put("creditsCharged", usage.getCredits());
            summary.put("balance", walletService.getOrCreateWallet(userId).getBalance());
            return summary;
        } catch (BusinessException e) {
            throw e;
        } catch (Exception e) {
            // 计费失败不阻断 AI 结果返回：记录告警，人工对账（余额可能漏扣）
            log.error("AI 计费记录失败：userId={}, endpoint={}", userId, endpoint, e);
            return null;
        }
    }

    private String textOr(JsonNode node, String fallback) {
        return node != null && !node.isNull() && !node.asText().isBlank() ? node.asText() : fallback;
    }

    private int intOr(JsonNode primary, JsonNode secondary) {
        if (primary != null && primary.isNumber()) {
            return primary.asInt();
        }
        if (secondary != null && secondary.isNumber()) {
            return secondary.asInt();
        }
        return 0;
    }
}
