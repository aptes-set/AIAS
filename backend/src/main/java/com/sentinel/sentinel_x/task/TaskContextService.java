package com.sentinel.sentinel_x.task;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.entity.TaskContextRecord;
import com.sentinel.sentinel_x.entity.TaskRecord;
import com.sentinel.sentinel_x.mapper.TaskContextRecordMapper;
import com.sentinel.sentinel_x.mapper.TaskRecordMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.LocalDateTime;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * P4.5：任务运行时状态（预算 + 上下文投影）。
 *
 * <p>为什么需要它：worker 原来用进程内计数器 + 硬上限 6 步，到点直接 finalize，
 * 推理被掐断且重启即重置。现在把“已用步数/秒数/token/投影摘要”落到 task_context，
 * worker 每步读写，预算耗尽才终止，重启可从后端继续。</p>
 *
 * <p>并发：同一任务同一时刻只有持 Redis 租约的 worker 在写，因此
 * “读-改-写”安全；这里仍用 upsert 兜住重复初始化。</p>
 */
@Service
@RequiredArgsConstructor
public class TaskContextService {

    private static final ObjectMapper JSON = new ObjectMapper();

    private final TaskContextRecordMapper contextMapper;
    private final TaskRecordMapper taskMapper;

    /** 读状态；不存在时初始化一条（steps/seconds/tokens 归零，context 为初始投影）。 */
    @Transactional
    public Map<String, Object> getOrInit(String taskId, Map<String, Object> initialContext) {
        requireTask(taskId);
        TaskContextRecord record = contextMapper.selectById(taskId);
        if (record == null) {
            record = new TaskContextRecord();
            record.setTaskId(taskId);
            record.setContext(write(initialContext == null ? Map.of() : initialContext));
            record.setSteps(0);
            record.setSecondsSpent(0);
            record.setTokensSpent(0L);
            record.setUpdatedAt(LocalDateTime.now());
            try {
                contextMapper.insert(record);
            } catch (DuplicateKeyException ignored) {
                record = contextMapper.selectById(taskId);
            }
        }
        return view(record);
    }

    /**
     * 保存状态。context 允许为空（表示“只更新计数”）；负数会被夹到 0，
     * 避免 worker 传错把预算算成负值。
     */
    @Transactional
    public Map<String, Object> save(String taskId, Map<String, Object> context,
                                    Integer steps, Integer secondsSpent, Long tokensSpent) {
        requireTask(taskId);
        TaskContextRecord record = contextMapper.selectById(taskId);
        boolean insert = record == null;
        if (insert) {
            record = new TaskContextRecord();
            record.setTaskId(taskId);
            record.setContext(write(context == null ? Map.of() : context));
        } else if (context != null) {
            record.setContext(write(context));
        }
        if (steps != null) {
            record.setSteps(Math.max(0, steps));
        }
        if (secondsSpent != null) {
            record.setSecondsSpent(Math.max(0, secondsSpent));
        }
        if (tokensSpent != null) {
            record.setTokensSpent(Math.max(0L, tokensSpent));
        }
        record.setUpdatedAt(LocalDateTime.now());
        if (insert) {
            try {
                contextMapper.insert(record);
            } catch (DuplicateKeyException ignored) {
                contextMapper.updateById(record);
            }
        } else {
            contextMapper.updateById(record);
        }
        return view(record);
    }

    public Map<String, Object> get(String taskId) {
        requireTask(taskId);
        TaskContextRecord record = contextMapper.selectById(taskId);
        if (record == null) {
            return getOrInit(taskId, Map.of());
        }
        return view(record);
    }

    /**
     * P4.5：用户 resume 时追加预算 chunk。
     *
     * <p>语义：预算不是“系统替用户停”，而是“到线先问用户”。用户点继续 →
     * 这里把 steps/seconds/tokens 三个额度按 chunk 往上加，worker 下一 tick 读到新额度继续跑。</p>
     */
    @Transactional
    public Map<String, Object> extendBudget(String taskId, int baseSteps, int baseSeconds, long baseTokens,
                                            int addSteps, int addSeconds, long addTokens) {
        requireTask(taskId);
        TaskContextRecord record = contextMapper.selectById(taskId);
        if (record == null) {
            record = new TaskContextRecord();
            record.setTaskId(taskId);
            record.setContext(write(Map.of()));
            record.setSteps(0);
            record.setSecondsSpent(0);
            record.setTokensSpent(0L);
            record.setUpdatedAt(LocalDateTime.now());
            contextMapper.insert(record);
        }
        Map<String, Object> context = readMap(record.getContext());
        Map<String, Object> budget = new LinkedHashMap<>();
        Object existing = context.get("budget");
        if (existing instanceof Map<?, ?> map) {
            map.forEach((k, v) -> budget.put(String.valueOf(k), v));
        }
        // 没有历史额度时以 base（backend 配置的默认额度）为起点，再加一个 chunk
        budget.put("steps_limit", number(budget.get("steps_limit"), baseSteps) + addSteps);
        budget.put("seconds_limit", number(budget.get("seconds_limit"), baseSeconds) + addSeconds);
        budget.put("tokens_limit", number(budget.get("tokens_limit"), baseTokens) + addTokens);
        budget.put("extended_at", LocalDateTime.now().toString());
        context.put("budget", budget);
        record.setContext(write(context));
        record.setUpdatedAt(LocalDateTime.now());
        contextMapper.updateById(record);
        return view(record);
    }

    private long number(Object value, long fallback) {
        if (value instanceof Number n) {
            return n.longValue();
        }
        try {
            return value == null ? fallback : Long.parseLong(String.valueOf(value));
        } catch (NumberFormatException e) {
            return fallback;
        }
    }

    @SuppressWarnings("unchecked")
    private Map<String, Object> readMap(String value) {
        Object parsed = readValue(value);
        return parsed instanceof Map<?, ?> map
                ? new LinkedHashMap<>((Map<String, Object>) map)
                : new LinkedHashMap<>();
    }

    // ------------------------------------------------------------------ helpers

    private Map<String, Object> view(TaskContextRecord record) {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("task_id", record.getTaskId());
        out.put("steps", record.getSteps() == null ? 0 : record.getSteps());
        out.put("seconds_spent", record.getSecondsSpent() == null ? 0 : record.getSecondsSpent());
        out.put("tokens_spent", record.getTokensSpent() == null ? 0L : record.getTokensSpent());
        out.put("updated_at", record.getUpdatedAt() == null ? null : record.getUpdatedAt().toString());
        out.put("context", readValue(record.getContext()));
        return out;
    }

    private void requireTask(String taskId) {
        TaskRecord task = taskId == null ? null : taskMapper.selectById(taskId);
        if (task == null) {
            throw new BusinessException(ErrorCode.TASK_NOT_FOUND, "任务不存在");
        }
    }

    private String write(Object value) {
        try {
            return JSON.writeValueAsString(value);
        } catch (JsonProcessingException e) {
            throw new BusinessException(ErrorCode.SYSTEM_ERROR, "任务上下文序列化失败");
        }
    }

    private Object readValue(String value) {
        if (value == null || value.isBlank()) {
            return Map.of();
        }
        try {
            return JSON.readValue(value, Object.class);
        } catch (Exception e) {
            return Map.of();
        }
    }
}
