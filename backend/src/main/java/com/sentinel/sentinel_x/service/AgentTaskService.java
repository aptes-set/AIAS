package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.conditions.update.UpdateWrapper;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.common.TaskStatus;
import com.sentinel.sentinel_x.dto.AgentTaskCreateDTO;
import com.sentinel.sentinel_x.entity.ScanTask;
import com.sentinel.sentinel_x.mapper.ScanTaskMapper;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.util.StringUtils;

import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.util.HashMap;
import java.util.Map;

/**
 * AI 自主渗透任务的落库服务。
 *
 * 为什么不复用 ScanTaskServiceImpl.createTask：
 *   1. 它要求 engineStatusService.isEngineOnline()，AI 任务不依赖扫描引擎；
 *   2. 它在 afterCommit 里 scanTaskProducer.sendTask() → 投递 scan_task_queue，
 *      引擎会拿着同一个 target 真去扫一遍——同一目标被打两次；
 *   3. 它把状态置为 RUNNING 后依赖引擎回写进度。
 *
 * 这里只做一件事：插入一行 scan_task，返回 id 供 6.0 各表作为 task_id 关联。
 */
@Service
@RequiredArgsConstructor
@Slf4j
public class AgentTaskService {

    /** 与 V8 的 ck_task_asset 保持一致 */
    private static final String ASSET_SANDBOX = "sandbox";
    private static final String ASSET_REAL = "real";
    private static final String DEFAULT_SCAN_TYPE = "ai_pentest";
    private static final DateTimeFormatter TS =
            DateTimeFormatter.ofPattern("yyyyMMddHHmmss");

    private final ScanTaskMapper scanTaskMapper;
    private final ObjectMapper objectMapper;

    @Transactional(rollbackFor = Exception.class)
    public Long createAgentTask(AgentTaskCreateDTO dto, Long userId) {
        String target = dto.getTarget() == null ? "" : dto.getTarget().trim();
        if (target.isEmpty()) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "target 不能为空");
        }

        String assetType = StringUtils.hasText(dto.getAssetType())
                ? dto.getAssetType().trim().toLowerCase() : ASSET_SANDBOX;
        if (!ASSET_SANDBOX.equals(assetType) && !ASSET_REAL.equals(assetType)) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "assetType 只能是 sandbox 或 real");
        }
        // 与 DB 的 ck_task_asset_real 同一规则，提前给出可读错误而不是 500
        if (ASSET_REAL.equals(assetType) && !StringUtils.hasText(dto.getAuthorizationRef())) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "真实资产任务必须提供 authorizationRef");
        }

        String scanType = StringUtils.hasText(dto.getScanType())
                ? dto.getScanType().trim() : DEFAULT_SCAN_TYPE;

        String taskName = StringUtils.hasText(dto.getTaskName())
                ? dto.getTaskName().trim()
                : scanType + "-" + target + "-" + LocalDateTime.now().format(TS);

        ScanTask task = new ScanTask();
        task.setTaskName(taskName.length() > 128 ? taskName.substring(0, 128) : taskName);
        task.setTarget(target.length() > 255 ? target.substring(0, 255) : target);
        task.setScanType(scanType);
        // RUNNING：AI 正在跑。看门狗靠 update_time 判断"仍在推进"，
        // 所以 AI 侧必须按心跳间隔调用 heartbeat()，否则长任务会被标 FAILED。
        task.setStatus(TaskStatus.RUNNING.getCode());
        task.setProgress(0);
        task.setUserId(userId);
        task.setCreateTime(LocalDateTime.now());
        task.setUpdateTime(LocalDateTime.now());
        task.setAutoReport(false);
        task.setAssetType(assetType);
        task.setAuthorizationRef(StringUtils.hasText(dto.getAuthorizationRef())
                ? dto.getAuthorizationRef().trim() : null);

        Map<String, Object> options = dto.getOptions() != null
                ? new HashMap<>(dto.getOptions()) : new HashMap<>();
        options.putIfAbsent("source", "ai_agent");   // 标记来源，便于与引擎任务区分
        try {
            task.setOptions(objectMapper.writeValueAsString(options));
        } catch (JsonProcessingException e) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "options 序列化失败");
        }

        scanTaskMapper.insert(task);
        log.info("创建 AI 任务 taskId={} userId={} assetType={} target={}",
                task.getId(), userId, assetType, target);
        return task.getId();
    }

    /**
     * 心跳：只刷新 update_time，不改状态、不碰其它列。
     * 返回 false 表示任务不存在或被删除。
     */
    public boolean heartbeat(Long taskId) {
        if (taskId == null || taskId <= 0) {
            return false;
        }
        int rows = scanTaskMapper.update(null,
                new UpdateWrapper<ScanTask>()
                        .eq("id", taskId)
                        .set("update_time", LocalDateTime.now()));
        return rows > 0;
    }
}
