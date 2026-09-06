package com.sentinel.sentinel_x.service;

import com.fasterxml.jackson.databind.ObjectMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.data.redis.core.RedisTemplate;
import org.springframework.stereotype.Component;

import java.time.Duration;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * 负载感知双向闭环调度组件：
 * 1. 下发前等待引擎空闲槽位（Python 心跳实时回传 CPU/内存/活跃任务数）；
 * 2. 将推荐下发速率写入 Redis 控制键，Python 引擎侧读取后动态调节自身并发消费能力，
 *    形成 "引擎负载上报 -> Java 调节下发速率 -> 引擎接收限速指令" 的双向闭环。
 */
@Component
@RequiredArgsConstructor
@Slf4j
public class LoadAwareDispatcher {

    private final EngineStatusService engineStatusService;
    private final RedisTemplate<String, String> redisTemplate;
    private final ObjectMapper objectMapper;

    /** 引擎侧限速控制键（Python 引擎轮询读取） */
    public static final String ENGINE_CONTROL_KEY = "engine:control";

    /** 等待空闲槽位的最长时间，超时后放行（避免引擎心跳抖动导致任务永久阻塞） */
    private static final long MAX_WAIT_MILLIS = 30_000;
    private static final long POLL_INTERVAL_MILLIS = 1_000;

    /**
     * 下发任务前调用：阻塞等待直到有引擎空闲槽位（或超过 MAX_WAIT 放行）。
     * 返回 true 表示按正常负载放行，false 表示超时强制放行。
     */
    public boolean awaitDispatchSlot() {
        long deadline = System.currentTimeMillis() + MAX_WAIT_MILLIS;
        while (System.currentTimeMillis() < deadline) {
            int slots = engineStatusService.getAvailableSlots();
            if (slots > 0) {
                return true;
            }
            // 无引擎在线或全部满载：等待下一个心跳周期后再判断
            try {
                Thread.sleep(POLL_INTERVAL_MILLIS);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                return true;
            }
        }
        log.warn("等待引擎空闲槽位超时({}ms)，强制放行任务下发", MAX_WAIT_MILLIS);
        return false;
    }

    /**
     * 将当前推荐下发速率/并发上限写入 Redis 控制键，供引擎消费端调节。
     * 每次 sendTask 前调用，写失败不影响任务下发。
     */
    public void publishEngineControl() {
        try {
            Map<String, Object> control = new LinkedHashMap<>();
            control.put("dispatchRate", engineStatusService.getRecommendedDispatchRate());
            control.put("availableSlots", engineStatusService.getAvailableSlots());
            control.put("updatedAt", System.currentTimeMillis() / 1000);
            redisTemplate.opsForValue().set(ENGINE_CONTROL_KEY,
                    objectMapper.writeValueAsString(control), Duration.ofSeconds(60));
        } catch (Exception e) {
            log.warn("写入引擎控制指令失败: {}", e.getMessage());
        }
    }
}
