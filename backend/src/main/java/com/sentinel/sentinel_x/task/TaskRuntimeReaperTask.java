package com.sentinel.sentinel_x.task;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.sentinel.sentinel_x.entity.TaskRecord;
import com.sentinel.sentinel_x.mapper.TaskRecordMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.time.LocalDateTime;
import java.util.List;

/**
 * P1-4：新 task 的超时回收。
 *
 * <p>问题：8.0 的 task 只有 runtime worker 推进；worker 掉线（容器重启/OOM/网络断）后
 * 任务会永久停在 planning / running，前端一直转圈，P5 的 final report 也永远等不到
 * finalizing。旧链路只有 {@link ScanTaskTimeoutTask} 覆盖 scan_task，新 task 没人管。</p>
 *
 * <p>规则：</p>
 * <ul>
 *   <li>只回收 planning / running —— waiting_* 是等人，不能当超时；</li>
 *   <li>阈值默认 30 分钟（{@code aias.task.stale-minutes}），可通过环境变量覆盖；</li>
 *   <li>回收动作走 {@link TaskRuntimeService#finalizeExternal}：FINALIZING → 生成
 *       incomplete 报告 → STOPPED，并写 transition / 事件，不做无声的 UPDATE；</li>
 *   <li>状态机不允许 running → failed，所以这里不伪造 failed，语义落在“被系统停止”。</li>
 * </ul>
 */
@Component
@RequiredArgsConstructor
@Slf4j
public class TaskRuntimeReaperTask {

    private static final List<String> ACTIVE_STATES = List.of("planning", "running");
    private static final int BATCH = 50;

    private final TaskRecordMapper taskMapper;
    private final TaskRuntimeService taskRuntimeService;

    @Value("${aias.task.stale-minutes:30}")
    private int staleMinutes = 30;

    @Scheduled(fixedDelay = 120000, initialDelay = 60000)
    public void scheduledReap() {
        try {
            reapStaleTasks(LocalDateTime.now());
        } catch (RuntimeException e) {
            log.warn("task reaper 执行失败：{}", e.getMessage());
        }
    }

    /** 供测试直接调用（now 显式传入，避免依赖系统时钟）。 */
    public int reapStaleTasks(LocalDateTime now) {
        LocalDateTime threshold = now.minusMinutes(Math.max(staleMinutes, 1));
        QueryWrapper<TaskRecord> query = new QueryWrapper<>();
        query.in("state", ACTIVE_STATES)
                .apply("COALESCE(heartbeat_at, updated_at) < {0}", threshold)
                .orderByAsc("heartbeat_at")
                .last("LIMIT " + BATCH);
        List<TaskRecord> stale = taskMapper.selectList(query);
        int reaped = 0;
        for (TaskRecord task : stale) {
            String reason = "worker_lost: 超过 " + staleMinutes + " 分钟无进展（worker 掉线/超时）";
            try {
                taskRuntimeService.finalizeExternal(task.getId(), reason);
                reaped++;
                log.warn("任务 {} 超时无进展，已停止并生成 incomplete 报告", task.getId());
            } catch (RuntimeException e) {
                // 单个任务失败不影响其它任务；保留日志供人工处理
                log.warn("任务 {} 超时回收失败：{}", task.getId(), e.getMessage());
            }
        }
        if (reaped > 0) {
            log.info("task reaper: reaped={} threshold={}", reaped, threshold);
        }
        return reaped;
    }

    int staleMinutes() {
        return staleMinutes;
    }
}
