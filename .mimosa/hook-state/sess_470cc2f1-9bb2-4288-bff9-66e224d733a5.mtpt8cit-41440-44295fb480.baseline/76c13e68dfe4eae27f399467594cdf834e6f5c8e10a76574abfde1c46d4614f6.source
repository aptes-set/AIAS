package com.sentinel.sentinel_x.service;

import com.rabbitmq.client.Channel;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.amqp.rabbit.core.RabbitTemplate;
import org.springframework.data.redis.core.RedisTemplate;
import org.springframework.data.redis.core.ScanOptions;
import org.springframework.stereotype.Service;

import java.lang.management.ManagementFactory;
import java.lang.management.MemoryMXBean;
import java.lang.management.MemoryUsage;
import java.lang.management.RuntimeMXBean;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * 系统监控数据聚合服务：
 * 汇聚扫描引擎心跳（Redis）、RabbitMQ 队列深度、JVM 运行指标，
 * 供前端系统监控页展示，替代原 Prometheus 占位数据。
 */
@Service
@RequiredArgsConstructor
@Slf4j
public class MonitorService {

    private final EngineStatusService engineStatusService;
    private final RedisTemplate<String, String> redisTemplate;
    private final RabbitTemplate rabbitTemplate;

    /**
     * 全局监控概览：引擎聚合指标 + 队列状态 + JVM 指标
     */
    public Map<String, Object> getOverview() {
        Map<String, Object> overview = new LinkedHashMap<>();

        // ===== 引擎聚合指标 =====
        List<Map<String, Object>> engines = engineStatusService.getFreshEngines();
        Map<String, Object> engineSummary = new LinkedHashMap<>();
        engineSummary.put("onlineCount", engines.size());
        double avgCpu = engines.stream()
                .mapToDouble(e -> ((Number) e.getOrDefault("cpuPercent", 0)).doubleValue())
                .average().orElse(0);
        double avgMem = engines.stream()
                .mapToDouble(e -> ((Number) e.getOrDefault("memoryPercent", 0)).doubleValue())
                .average().orElse(0);
        int totalActive = engines.stream()
                .mapToInt(e -> ((Number) e.getOrDefault("activeTasks", 0)).intValue())
                .sum();
        int totalCapacity = engines.stream()
                .mapToInt(e -> ((Number) e.getOrDefault("maxWorkers", 0)).intValue())
                .sum();
        engineSummary.put("avgCpuPercent", round1(avgCpu));
        engineSummary.put("avgMemoryPercent", round1(avgMem));
        engineSummary.put("activeTasks", totalActive);
        engineSummary.put("totalCapacity", totalCapacity);
        overview.put("engine", engineSummary);

        // ===== 消息队列状态 =====
        Map<String, Object> queue = new LinkedHashMap<>();
        queue.put("taskQueueDepth", getQueueDepth("scan_task_queue"));
        queue.put("resultQueueDepth", getQueueDepth("scan_result_queue"));
        queue.put("deadLetterQueueDepth", getQueueDepth("scan_task_dlq"));
        queue.put("available", queue.get("taskQueueDepth") != null);
        overview.put("queue", queue);

        // ===== Redis 状态 =====
        Map<String, Object> redis = new LinkedHashMap<>();
        redis.put("available", pingRedis());
        redis.put("checkpointKeyCount", countByPattern("checkpoint:*"));
        redis.put("idempotentKeyCount", countByPattern("processed:*"));
        overview.put("redis", redis);

        // ===== JVM 指标 =====
        overview.put("jvm", getJvmMetrics());

        return overview;
    }

    /**
     * 在线引擎明细列表（负载感知调度同样依赖这份数据）
     */
    public List<Map<String, Object>> getEngines() {
        return engineStatusService.getFreshEngines();
    }

    /**
     * 被动查询队列深度；RabbitMQ 不可用时返回 null（前端显示"未知"而非报错）
     */
    private Integer getQueueDepth(String queueName) {
        try {
            return rabbitTemplate.execute((Channel channel) ->
                    channel.queueDeclarePassive(queueName).getMessageCount());
        } catch (Exception e) {
            log.debug("查询队列深度失败: {} - {}", queueName, e.getMessage());
            return null;
        }
    }

    private boolean pingRedis() {
        try {
            Boolean ok = redisTemplate.execute(
                    (org.springframework.data.redis.core.RedisCallback<Boolean>) connection ->
                            connection.ping() != null);
            return Boolean.TRUE.equals(ok);
        } catch (Exception e) {
            return false;
        }
    }

    /**
     * 使用 SCAN 统计匹配键数量，避免 keys() 阻塞 Redis
     */
    private long countByPattern(String pattern) {
        try {
            final long[] count = {0};
            redisTemplate.execute((org.springframework.data.redis.core.RedisCallback<Object>) connection -> {
                try (var cursor = connection.keyCommands().scan(
                        ScanOptions.scanOptions().match(pattern).count(500).build())) {
                    while (cursor.hasNext()) {
                        cursor.next();
                        count[0]++;
                    }
                } catch (Exception ignored) {
                }
                return null;
            });
            return count[0];
        } catch (Exception e) {
            return -1;
        }
    }

    private Map<String, Object> getJvmMetrics() {
        Map<String, Object> jvm = new LinkedHashMap<>();
        MemoryMXBean memoryMXBean = ManagementFactory.getMemoryMXBean();
        MemoryUsage heap = memoryMXBean.getHeapMemoryUsage();
        RuntimeMXBean runtime = ManagementFactory.getRuntimeMXBean();
        jvm.put("heapUsedMb", heap.getUsed() / 1024 / 1024);
        jvm.put("heapMaxMb", heap.getMax() / 1024 / 1024);
        jvm.put("heapUsagePercent", heap.getMax() > 0
                ? round1(heap.getUsed() * 100.0 / heap.getMax()) : 0);
        jvm.put("uptimeSeconds", runtime.getUptime() / 1000);
        jvm.put("javaVersion", System.getProperty("java.version"));
        return jvm;
    }

    private double round1(double v) {
        return Math.round(v * 10.0) / 10.0;
    }
}
