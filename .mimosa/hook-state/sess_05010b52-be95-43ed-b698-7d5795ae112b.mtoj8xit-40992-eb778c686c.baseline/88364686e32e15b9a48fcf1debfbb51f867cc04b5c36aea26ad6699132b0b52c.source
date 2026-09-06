package com.sentinel.sentinel_x.service;

import java.util.Map;

public interface CheckpointService {
    /**
     * 获取任务的所有检查点
     * @param taskId 任务ID
     * @param userId 当前用户ID（用于权限校验）
     * @return 检查点信息，包含分片键和对应数据
     */
    Map<String, Object> getTaskCheckpoints(Long taskId, Long userId);

    /**
     * 重试指定分片
     * @param taskId 任务ID
     * @param userId 当前用户ID（用于权限校验）
     * @param shardKey 分片标识（格式：target:stage）
     */
    void retryShard(Long taskId, Long userId, String shardKey);
}