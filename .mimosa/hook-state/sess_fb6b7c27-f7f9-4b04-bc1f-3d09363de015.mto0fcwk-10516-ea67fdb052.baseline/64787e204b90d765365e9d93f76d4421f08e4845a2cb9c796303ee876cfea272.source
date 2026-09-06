package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.entity.Asset;
import com.sentinel.sentinel_x.entity.ScanTask;
import com.sentinel.sentinel_x.entity.Vulnerability;
import com.sentinel.sentinel_x.mapper.AssetMapper;
import com.sentinel.sentinel_x.mapper.ScanTaskMapper;
import com.sentinel.sentinel_x.mapper.VulnerabilityMapper;
import com.sentinel.sentinel_x.mapper.OperationLogMapper;
import com.sentinel.sentinel_x.service.DashboardService;
import com.sentinel.sentinel_x.utils.RedisUtils;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;

import java.time.LocalDate;
import java.util.*;

/**
 * 工作台统计：前端实时轮询（统计卡片约 10s 一次），直接查库压力过大，
 * 这里使用 Redis 旁路缓存兜底，TTL 与轮询周期对齐；
 * Redis 异常时自动降级为直接查库，不影响接口可用性
 */
@Slf4j
@Service
@RequiredArgsConstructor
public class DashboardServiceImpl implements DashboardService {

    private final AssetMapper assetMapper;
    private final ScanTaskMapper scanTaskMapper;
    private final VulnerabilityMapper vulnerabilityMapper;
    private final OperationLogMapper operationLogMapper;
    private final RedisUtils redisUtils;
    private final ObjectMapper objectMapper;

    private static final String STATS_CACHE_PREFIX = "dashboard:stats:";
    private static final String VULN_DIST_CACHE_PREFIX = "dashboard:vuln-dist:";
    private static final String LOGIN_TREND_CACHE_PREFIX = "dashboard:login-trend:";

    // 统计卡片前端 10s 轮询，缓存 15s 既削峰又保证准实时；图表变化慢，可以缓存更久
    private static final long STATS_CACHE_TTL_SECONDS = 15;
    private static final long VULN_DIST_CACHE_TTL_SECONDS = 30;
    private static final long LOGIN_TREND_CACHE_TTL_SECONDS = 60;

    @Override
    public Map<String, Object> getStats(Long userId) {
        String cacheKey = STATS_CACHE_PREFIX + userId;
        Map<String, Object> cached = readCache(cacheKey, new TypeReference<Map<String, Object>>() {});
        if (cached != null) {
            return cached;
        }
        Map<String, Object> stats = loadStatsFromDb(userId);
        writeCache(cacheKey, stats, STATS_CACHE_TTL_SECONDS);
        return stats;
    }

    @Override
    public List<Map<String, Object>> getLoginTrend(int days) {
        String cacheKey = LOGIN_TREND_CACHE_PREFIX + days;
        List<Map<String, Object>> cached = readCache(cacheKey, new TypeReference<List<Map<String, Object>>>() {});
        if (cached != null) {
            return cached;
        }
        List<Map<String, Object>> trend = operationLogMapper.countLoginTrendByDays(days);
        writeCache(cacheKey, trend, LOGIN_TREND_CACHE_TTL_SECONDS);
        return trend;
    }

    @Override
    public Map<String, Long> getVulnDistribution(Long userId) {
        String cacheKey = VULN_DIST_CACHE_PREFIX + userId;
        Map<String, Long> cached = readCache(cacheKey, new TypeReference<LinkedHashMap<String, Long>>() {});
        if (cached != null) {
            return cached;
        }
        List<Map<String, Object>> rows = vulnerabilityMapper.countByLevelGroup(userId);
        Map<String, Long> distribution = new LinkedHashMap<>();
        for (Map<String, Object> row : rows) {
            String level = (String) row.get("level");
            Long count = ((Number) row.get("count")).longValue();
            distribution.put(level, count);
        }
        writeCache(cacheKey, distribution, VULN_DIST_CACHE_TTL_SECONDS);
        return distribution;
    }

    @Override
    public void evictUserCache(Long userId) {
        if (userId == null) {
            return;
        }
        try {
            redisUtils.delete(STATS_CACHE_PREFIX + userId);
            redisUtils.delete(VULN_DIST_CACHE_PREFIX + userId);
        } catch (Exception e) {
            // 缓存清理失败只影响 freshness，TTL 兜底
            log.warn("清除工作台统计缓存失败, userId={}", userId, e);
        }
    }

    private Map<String, Object> loadStatsFromDb(Long userId) {
        Map<String, Object> stats = new HashMap<>();

        // 资产总数
        QueryWrapper<Asset> assetWrapper = new QueryWrapper<>();
        assetWrapper.eq("user_id", userId).eq("deleted", 0);
        long assetCount = assetMapper.selectCount(assetWrapper);

        // 任务总数
        QueryWrapper<ScanTask> taskWrapper = new QueryWrapper<>();
        taskWrapper.eq("user_id", userId);
        long taskCount = scanTaskMapper.selectCount(taskWrapper);

        // 漏洞总数
        QueryWrapper<Vulnerability> vulnWrapper = new QueryWrapper<>();
        vulnWrapper.eq("user_id", userId);
        long vulnCount = vulnerabilityMapper.selectCount(vulnWrapper);

        // 今日新增漏洞
        LocalDate today = LocalDate.now();
        QueryWrapper<Vulnerability> todayWrapper = new QueryWrapper<>();
        todayWrapper.eq("user_id", userId)
                .ge("create_time", today.atStartOfDay());
        long todayNewVuln = vulnerabilityMapper.selectCount(todayWrapper);

        stats.put("assetCount", assetCount);
        stats.put("taskCount", taskCount);
        stats.put("vulnCount", vulnCount);
        stats.put("todayNewVulnCount", todayNewVuln);
        return stats;
    }

    private <T> T readCache(String key, TypeReference<T> type) {
        try {
            String cached = redisUtils.get(key);
            if (cached == null || cached.isEmpty()) {
                return null;
            }
            return objectMapper.readValue(cached, type);
        } catch (Exception e) {
            // Redis 异常或反序列化失败都按未命中处理，直接查库
            log.warn("读取工作台统计缓存失败, key={}", key, e);
            return null;
        }
    }

    private void writeCache(String key, Object value, long ttlSeconds) {
        try {
            redisUtils.set(key, objectMapper.writeValueAsString(value), ttlSeconds);
        } catch (Exception e) {
            log.warn("写入工作台统计缓存失败, key={}", key, e);
        }
    }
}
