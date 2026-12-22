package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.sentinel.sentinel_x.entity.ScanTask;
import com.sentinel.sentinel_x.mapper.ScanTaskMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.amqp.rabbit.core.RabbitTemplate;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * CP-9.1 队列可视化数据：MQ 队列深度 + 扫描任务状态分布 + 运行中任务。
 *
 * 只读，不修改任何队列/任务；RabbitMQ 不可用时对应字段为 null 而不是抛异常。
 */
@Service
@RequiredArgsConstructor
public class QueueStatsService {

    private static final String[] QUEUES = {"scan_task_queue", "scan_result_queue", "scan_task_dlq"};

    private final RabbitTemplate rabbitTemplate;
    private final ScanTaskMapper scanTaskMapper;

    public Map<String, Object> getQueueDetail() {
        Map<String, Object> out = new LinkedHashMap<>();

        List<Map<String, Object>> queues = new ArrayList<>();
        boolean available = false;
        for (String name : QUEUES) {
            Map<String, Object> q = new LinkedHashMap<>();
            q.put("name", name);
            Long depth = null;
            Long consumers = null;
            try {
                depth = rabbitTemplate.execute(channel -> (long) channel.messageCount(name));
                consumers = rabbitTemplate.execute(channel -> (long) channel.consumerCount(name));
                available = true;
            } catch (Exception ignored) {
                // RabbitMQ 不可用：保持 null，前端显示未知
            }
            q.put("messages", depth);
            q.put("consumers", consumers);
            q.put("ok", depth != null);
            queues.add(q);
        }
        out.put("available", available);
        out.put("queues", queues);

        // 任务状态分布
        Map<String, Object> taskStats = new LinkedHashMap<>();
        // Real scan_task states are WAITING/RUNNING/FINISHED/FAILED/STOPPED.
        for (String status : new String[]{"WAITING", "RUNNING", "FINISHED", "FAILED", "STOPPED"}) {
            try {
                Long count = scanTaskMapper.selectCount(
                        new QueryWrapper<ScanTask>().eq("status", status));
                taskStats.put(status, count == null ? 0L : count);
            } catch (Exception ignored) {
                taskStats.put(status, -1L);
            }
        }
        out.put("taskStats", taskStats);

        // 运行中任务（最多 10 条）
        List<Map<String, Object>> running = new ArrayList<>();
        try {
            List<ScanTask> tasks = scanTaskMapper.selectList(
                    new QueryWrapper<ScanTask>().eq("status", "RUNNING")
                            .orderByDesc("update_time").last("LIMIT 10"));
            for (ScanTask t : tasks) {
                Map<String, Object> row = new LinkedHashMap<>();
                row.put("id", t.getId());
                row.put("taskName", t.getTaskName());
                row.put("target", t.getTarget());
                row.put("progress", t.getProgress());
                row.put("updateTime", t.getUpdateTime());
                row.put("userId", t.getUserId());
                running.add(row);
            }
        } catch (Exception ignored) {
            // 表结构差异时降级为空列表
        }
        out.put("running", running);

        // 最近失败任务（最多 5 条，便于直接定位）
        List<Map<String, Object>> failed = new ArrayList<>();
        try {
            List<ScanTask> tasks = scanTaskMapper.selectList(
                    new QueryWrapper<ScanTask>().eq("status", "FAILED")
                            .orderByDesc("update_time").last("LIMIT 5"));
            for (ScanTask t : tasks) {
                Map<String, Object> row = new LinkedHashMap<>();
                row.put("id", t.getId());
                row.put("taskName", t.getTaskName());
                row.put("target", t.getTarget());
                row.put("updateTime", t.getUpdateTime());
                failed.add(row);
            }
        } catch (Exception ignored) {
        }
        out.put("recentFailed", failed);
        out.put("timestamp", System.currentTimeMillis());
        return out;
    }
}
