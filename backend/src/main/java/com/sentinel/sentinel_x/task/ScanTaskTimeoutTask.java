package com.sentinel.sentinel_x.task;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.baomidou.mybatisplus.core.conditions.update.UpdateWrapper;
import com.sentinel.sentinel_x.common.TaskStatus;
import com.sentinel.sentinel_x.entity.ScanTask;
import com.sentinel.sentinel_x.mapper.ScanTaskMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.time.LocalDateTime;
import java.util.List;

@Component
@RequiredArgsConstructor
@Slf4j
public class ScanTaskTimeoutTask {

    private final ScanTaskMapper scanTaskMapper;

    /**
     * 每 5 分钟检查一次，将超过 30 分钟无任何进展（update_time 未刷新）的 RUNNING 任务标记为 FAILED。
     * 引擎每完成一个阶段/主机都会推送进度消息刷新 update_time，
     * 因此正常运行的长任务（如一键扫描资产）不会被误杀；该定时器只兜底引擎宕机等极端情况。
     */
    @Scheduled(fixedDelay = 300000)
    public void checkTimeoutTasks() {
        LocalDateTime threshold = LocalDateTime.now().minusMinutes(30);
        QueryWrapper<ScanTask> wrapper = new QueryWrapper<>();
        wrapper.eq("status", TaskStatus.RUNNING.getCode())
                .lt("update_time", threshold);
        List<ScanTask> tasks = scanTaskMapper.selectList(wrapper);
        for (ScanTask task : tasks) {
            // 条件更新：仅当仍为 RUNNING 且 update_time 未变时才置 FAILED，
            // 避免把并发完成（FINISHED）的任务覆盖为 FAILED 并清空 result_json。
            UpdateWrapper<ScanTask> guard = new UpdateWrapper<>();
            guard.eq("id", task.getId())
                    .eq("status", TaskStatus.RUNNING.getCode())
                    .lt("update_time", threshold)
                    .set("status", TaskStatus.FAILED.getCode())
                    .set("error_msg", "任务长时间无进展，已被系统停止（引擎可能已离线）")
                    .set("update_time", LocalDateTime.now());
            int rows = scanTaskMapper.update(null, guard);
            if (rows > 0) {
                log.warn("任务 {} 超过 30 分钟无进展，已标记为失败", task.getId());
            }
        }
    }
}