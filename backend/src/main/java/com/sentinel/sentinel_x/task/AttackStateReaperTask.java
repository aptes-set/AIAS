package com.sentinel.sentinel_x.task;

import com.sentinel.sentinel_x.service.AttackStateService;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.util.Map;

/**
 * 6.0 0.12：僵死 intent 回收定时任务。
 * 每 60 秒扫全库，把 verifying 超过 10 分钟的 intent：
 *   - attempts < max_attempts → 退回 pending
 *   - attempts >= max_attempts → 标 rejected
 */
@Component
@RequiredArgsConstructor
@Slf4j
public class AttackStateReaperTask {

    private static final int STALE_MINUTES = 10;

    private final AttackStateService attackStateService;

    @Scheduled(fixedDelay = 60000, initialDelay = 30000)
    public void reap() {
        try {
            Map<String, Object> r = attackStateService.reapStale(null, STALE_MINUTES);
            int total = ((Number) r.get("returned")).intValue()
                      + ((Number) r.get("rejected")).intValue();
            if (total > 0) {
                log.warn("AttackState reaper: scanned={} returned={} rejected={}",
                        r.get("scanned"), r.get("returned"), r.get("rejected"));
            }
        } catch (Exception e) {
            log.error("AttackState reaper 失败", e);
        }
    }
}