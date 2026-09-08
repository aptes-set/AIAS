package com.sentinel.sentinel_x.service;

import com.fasterxml.jackson.databind.JsonNode;

import java.util.Map;

/**
 * AI 计费门面：AiServiceClient 在每次 AI 调用前后回调本服务，
 * 完成「余额预检 → 真实 token 计量 → 按模型单价扣费 → 用量落库」。
 */
public interface AiBillingService {

    /**
     * AI 调用前校验：当前用户钱包余额必须大于 0（匿名/系统上下文跳过计费）。
     * 返回当前用户 ID；无法解析用户时返回 null（不计费）。
     */
    Long preCheck();

    /**
     * AI 调用后计量计费。
     *
     * @param userId     用户 ID（null 跳过）
     * @param endpoint   AI 接口路径
     * @param durationMs 调用耗时
     * @param aiResponse AI 服务响应（从中提取 model 与 usage；缺失时按响应长度估算 token）
     * @return 计费摘要 {provider, model, input_tokens, output_tokens, credits, balance}（未计费返回 null）
     */
    Map<String, Object> recordUsage(Long userId, String endpoint, long durationMs, JsonNode aiResponse);
}
