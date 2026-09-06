package com.sentinel.sentinel_x.service;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.data.redis.core.Cursor;
import org.springframework.data.redis.core.RedisTemplate;
import org.springframework.data.redis.core.ScanOptions;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Set;

@Service
public class EngineStatusService {

    private final RedisTemplate<String, String> redisTemplate;
    private final ObjectMapper objectMapper;
    private static final String ENGINE_KEY_PREFIX = "engine:status:";
    /** 心跳超过该秒数未更新则视为离线 */
    private static final long FRESH_WINDOW_SECONDS = 30;

    public EngineStatusService(RedisTemplate<String, String> redisTemplate, ObjectMapper objectMapper) {
        this.redisTemplate = redisTemplate;
        this.objectMapper = objectMapper;
    }

    /**
     * 使用 SCAN 匹配引擎心跳键，替代 keys()（键量大时 keys() 会阻塞 Redis）
     */
    private Set<String> scanEngineKeys() {
        return redisTemplate.execute((org.springframework.data.redis.core.RedisCallback<Set<String>>) connection -> {
            java.util.Set<String> keys = new java.util.HashSet<>();
            try (Cursor<byte[]> cursor = connection.keyCommands().scan(
                    ScanOptions.scanOptions().match(ENGINE_KEY_PREFIX + "*").count(200).build())) {
                while (cursor.hasNext()) {
                    keys.add(new String(cursor.next()));
                }
            } catch (Exception ignored) {
            }
            return keys;
        });
    }

    public boolean isEngineOnline() {
        return !getFreshEngines().isEmpty();
    }

    /**
     * 获取所有在线引擎的负载信息（不校验新鲜度，供兼容旧逻辑使用）
     */
    public List<Map<String, Object>> getOnlineEngines() {
        Set<String> keys = scanEngineKeys();
        List<Map<String, Object>> engines = new ArrayList<>();
        if (keys != null) {
            for (String key : keys) {
                String json = redisTemplate.opsForValue().get(key);
                if (json != null) {
                    try {
                        Map<String, Object> data = objectMapper.readValue(json, Map.class);
                        engines.add(data);
                    } catch (Exception ignored) {
                    }
                }
            }
        }
        return engines;
    }

    /**
     * 获取心跳新鲜（30 秒内更新过）的引擎列表
     */
    public List<Map<String, Object>> getFreshEngines() {
        long now = System.currentTimeMillis() / 1000;
        List<Map<String, Object>> fresh = new ArrayList<>();
        for (Map<String, Object> engine : getOnlineEngines()) {
            Object tsObj = engine.get("timestamp");
            long ts = tsObj != null ? ((Number) tsObj).longValue() : 0;
            if (now - ts <= FRESH_WINDOW_SECONDS) {
                fresh.add(engine);
            }
        }
        return fresh;
    }

    /**
     * 判断是否有引擎空闲可用
     */
    public boolean hasAvailableEngine() {
        List<Map<String, Object>> engines = getFreshEngines();
        if (engines.isEmpty()) return false;
        for (Map<String, Object> engine : engines) {
            double cpu = ((Number) engine.getOrDefault("cpuPercent", 100)).doubleValue();
            double mem = ((Number) engine.getOrDefault("memoryPercent", 100)).doubleValue();
            int active = ((Number) engine.getOrDefault("activeTasks", 999)).intValue();
            int maxWorkers = ((Number) engine.getOrDefault("maxWorkers", 5)).intValue();
            // 调整阈值：CPU<90%、内存<98%、活跃任务数 <= 最大任务数
            if (cpu < 90 && mem < 98 && active <= maxWorkers) {
                return true;
            }
        }
        return false;
    }

    /**
     * 计算当前全部在线引擎的剩余可下发任务槽数（负载感知调度使用）：
     * 对每台新鲜引擎取 maxWorkers - activeTasks 之和，CPU 过高（>=95%）的引擎不计入。
     */
    public int getAvailableSlots() {
        int slots = 0;
        for (Map<String, Object> engine : getFreshEngines()) {
            double cpu = ((Number) engine.getOrDefault("cpuPercent", 100)).doubleValue();
            int active = ((Number) engine.getOrDefault("activeTasks", 0)).intValue();
            int maxWorkers = ((Number) engine.getOrDefault("maxWorkers", 0)).intValue();
            if (cpu >= 95) {
                continue;
            }
            slots += Math.max(0, maxWorkers - active);
        }
        return slots;
    }

    /**
     * 计算建议的下发速率（条/秒）：总容量越大、负载越低，速率越高；
     * 无可用引擎时返回 0（暂停下发）。
     */
    public double getRecommendedDispatchRate() {
        List<Map<String, Object>> engines = getFreshEngines();
        if (engines.isEmpty()) {
            return 0;
        }
        int totalCapacity = engines.stream()
                .mapToInt(e -> ((Number) e.getOrDefault("maxWorkers", 0)).intValue())
                .sum();
        int totalActive = engines.stream()
                .mapToInt(e -> ((Number) e.getOrDefault("activeTasks", 0)).intValue())
                .sum();
        double avgCpu = engines.stream()
                .mapToDouble(e -> ((Number) e.getOrDefault("cpuPercent", 0)).doubleValue())
                .average().orElse(0);
        // 基准速率 2 条/秒，按空闲比例与 CPU 负载动态缩放，限定在 [0.2, 10]
        double idleRatio = totalCapacity > 0
                ? Math.max(0, (double) (totalCapacity - totalActive) / totalCapacity) : 0;
        double cpuFactor = avgCpu < 60 ? 1.0 : Math.max(0.2, (95 - avgCpu) / 35);
        double rate = 2.0 * idleRatio * cpuFactor;
        return Math.max(0.2, Math.min(10, Math.round(rate * 10) / 10.0));
    }
}
