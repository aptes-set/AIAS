package com.sentinel.sentinel_x.service;

import java.util.Map;
import java.util.List;

public interface DashboardService {
    Map<String, Object> getStats(Long userId);
    List<Map<String, Object>> getLoginTrend(int days);
    Map<String, Long> getVulnDistribution(Long userId);

    /**
     * 清除指定用户的工作台统计缓存（统计卡片 + 漏洞等级分布），
     * 在任务、漏洞等数据发生变更时调用，保证轮询数据及时更新
     */
    void evictUserCache(Long userId);
}
