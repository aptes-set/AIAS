package com.sentinel.sentinel_x.task;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.entity.TaskEventRecord;
import com.sentinel.sentinel_x.mapper.TaskEventRecordMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.stereotype.Component;

import java.time.LocalDateTime;
import java.util.Map;

/**
 * P5 事件追加入口。
 *
 * <p>契约 §1：事件溯源是真相源，claim / experiment / poc / report 的写入都必须
 * 同时落一条 {@code task_event}。seq 用 {@code MAX(seq)+1}，DB 的
 * {@code uk_event_task_seq} 是最终并发保护；冲突时重试几次再放弃（表本身已是
 * 物化视图，丢一条事件不应让主写入回滚，但必须留下日志）。</p>
 */
@Slf4j
@Component
@RequiredArgsConstructor
public class TaskEventAppender {

    private static final ObjectMapper JSON = new ObjectMapper();
    private static final int MAX_RETRIES = 5;

    private final TaskEventRecordMapper eventMapper;

    public TaskEventRecord append(String taskId, String type, Map<String, Object> payload) {
        for (int attempt = 0; attempt < MAX_RETRIES; attempt++) {
            try {
                TaskEventRecord event = new TaskEventRecord();
                event.setTaskId(taskId);
                event.setSeq(eventMapper.maxSeq(taskId) + 1);
                event.setType(type);
                event.setPayload(write(payload == null ? Map.of() : payload));
                event.setCreatedAt(LocalDateTime.now());
                eventMapper.insert(event);
                return event;
            } catch (DuplicateKeyException concurrent) {
                sleep(15L * (attempt + 1));
            }
        }
        log.warn("事件写入放弃 taskId={} type={}（seq 并发冲突超过 {} 次）",
                taskId, type, MAX_RETRIES);
        return null;
    }

    private String write(Object value) {
        try {
            return JSON.writeValueAsString(value);
        } catch (JsonProcessingException e) {
            return "{}";
        }
    }

    private void sleep(long millis) {
        try {
            Thread.sleep(millis);
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
        }
    }
}
