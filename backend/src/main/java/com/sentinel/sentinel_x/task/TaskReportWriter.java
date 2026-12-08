package com.sentinel.sentinel_x.task;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.sentinel.sentinel_x.entity.TaskReportRecord;
import com.sentinel.sentinel_x.mapper.TaskReportRecordMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;

import java.time.LocalDateTime;

/**
 * Report write boundary in its own transaction.
 *
 * The task transition (finalizing) must not be rolled back forever because a
 * transient report insert failed; task_id UNIQUE makes retry idempotent.
 */
@Service
@RequiredArgsConstructor
public class TaskReportWriter {

    private final TaskReportRecordMapper reportMapper;

    @Transactional(propagation = Propagation.REQUIRES_NEW)
    public TaskReportRecord createIfAbsent(String taskId, String kind, String content) {
        TaskReportRecord existing = find(taskId);
        if (existing != null) {
            return existing;
        }
        TaskReportRecord report = new TaskReportRecord();
        report.setId(java.util.UUID.randomUUID().toString());
        report.setTaskId(taskId);
        report.setKind(kind);
        report.setContent(content);
        report.setCreatedAt(LocalDateTime.now());
        try {
            reportMapper.insert(report);
            return report;
        } catch (DuplicateKeyException ignored) {
            return find(taskId);
        }
    }

    private TaskReportRecord find(String taskId) {
        QueryWrapper<TaskReportRecord> query = new QueryWrapper<>();
        query.eq("task_id", taskId).last("LIMIT 1");
        return reportMapper.selectOne(query);
    }
}
