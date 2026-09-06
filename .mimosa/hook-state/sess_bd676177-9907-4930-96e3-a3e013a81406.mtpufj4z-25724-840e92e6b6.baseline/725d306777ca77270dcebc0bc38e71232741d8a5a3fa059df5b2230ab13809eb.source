package com.sentinel.sentinel_x.service;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.entity.ScanTask;
import com.sentinel.sentinel_x.mapper.ScanTaskMapper;
import com.sentinel.sentinel_x.mq.ScanTaskProducer;
import com.sentinel.sentinel_x.service.CheckpointService;
import com.sentinel.sentinel_x.utils.RedisUtils;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.data.redis.core.Cursor;
import org.springframework.data.redis.core.ScanOptions;
import org.springframework.stereotype.Service;

import java.util.HashMap;
import java.util.Map;

@Service
@RequiredArgsConstructor
@Slf4j
public class CheckpointServiceImpl implements CheckpointService {

    private final RedisUtils redisUtils;
    private final ScanTaskMapper scanTaskMapper;
    private final ScanTaskProducer scanTaskProducer;
    private final ObjectMapper objectMapper;

    @Override
    public Map<String, Object> getTaskCheckpoints(Long taskId, Long userId) {
        // 校验任务归属
        ScanTask task = scanTaskMapper.selectById(taskId);
        if (task == null || !task.getUserId().equals(userId)) {
            throw new BusinessException(ErrorCode.NO_PERMISSION, "任务不存在或无权限");
        }

        String pattern = "checkpoint:" + taskId + ":*";
        Map<String, Object> result = new HashMap<>();
        result.put("taskId", taskId);
        result.put("checkpoints", new HashMap<String, Object>());

        ScanOptions options = ScanOptions.scanOptions().match(pattern).count(100).build();
        try (Cursor<String> cursor = redisUtils.getRedisTemplate().scan(options)) {
            while (cursor.hasNext()) {
                String key = cursor.next();
                String value = redisUtils.get(key);
                if (value != null) {
                    try {
                        Object data = objectMapper.readValue(value, Object.class);
                        ((Map<String, Object>) result.get("checkpoints")).put(key, data);
                    } catch (Exception e) {
                        log.warn("解析检查点失败: {}", key, e);
                    }
                }
            }
        } catch (Exception e) {
            log.error("扫描检查点失败", e);
            throw new BusinessException(ErrorCode.SYSTEM_ERROR, "获取检查点失败");
        }
        return result;
    }

    @Override
    public void retryShard(Long taskId, Long userId, String shardKey) {
        ScanTask task = scanTaskMapper.selectById(taskId);
        if (task == null || !task.getUserId().equals(userId)) {
            throw new BusinessException(ErrorCode.NO_PERMISSION, "任务不存在或无权限");
        }

        // 根据分片键解析目标（分片键格式：target:stage，取 target 部分）
        String target = shardKey.split(":")[0];

        // 构造仅针对该分片的任务消息（简化：重新发送完整任务，引擎侧会跳过已完成的阶段）
        Map<String, Object> options = parseOptions(task.getOptions());
        options.put("_task_id", taskId);
        options.put("_retry_shard", shardKey); // 可选，供引擎识别

        scanTaskProducer.sendTask(task, options);
        log.info("已发送分片重试指令，taskId={}, shardKey={}", taskId, shardKey);
    }

    private Map<String, Object> parseOptions(String optionsJson) {
        if (optionsJson == null || optionsJson.isBlank()) {
            return new HashMap<>();
        }
        try {
            return objectMapper.readValue(optionsJson, Map.class);
        } catch (Exception e) {
            log.warn("解析任务选项失败，返回空Map", e);
            return new HashMap<>();
        }
    }
}