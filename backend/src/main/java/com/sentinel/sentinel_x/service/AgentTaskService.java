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

@Service
@RequiredArgsConstructor
@Slf4j
public class AgentTaskService {

    private static final String ASSET_SANDBOX = "sandbox";
    private static final String ASSET_REAL = "real";
    private static final String DEFAULT_SCAN_TYPE = "ai_pentest";
    private static final String STATUS_STOPPED = "STOPPED";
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
        options.putIfAbsent("source", "ai_agent");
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

    public boolean heartbeat(Long taskId) {
        if (taskId == null || taskId <= 0) return false;
        int rows = scanTaskMapper.update(null,
                new UpdateWrapper<ScanTask>()
                        .eq("id", taskId)
                        .set("update_time", LocalDateTime.now()));
        return rows > 0;
    }

    /** 6.0 0.6：AI 侧拉取任务状态与预算，用于软着陆。 */
    public Map<String, Object> getStatusForCall(Long taskId) {
        ScanTask t = scanTaskMapper.selectById(taskId);
        if (t == null) return null;
        Map<String, Object> m = new HashMap<>();
        m.put("taskId", t.getId());
        m.put("status", t.getStatus());
        m.put("stopReason", t.getStopReason());
        m.put("tokenBudget", t.getTokenBudget());
        m.put("tokenUsed", t.getTokenUsed() == null ? 0 : t.getTokenUsed());
        m.put("maxDurationSeconds", t.getMaxDurationSeconds());
        // P1：任务所属交战（授权边界），AI 侧据此做范围强制
        m.put("engagementId", t.getEngagementId());
        m.put("updateTime", t.getUpdateTime() == null ? null : t.getUpdateTime().toString());
        return m;
    }

    /** 6.0 0.6：AI 侧主动上报停止，写 status + stop_reason。幂等。 */
    @Transactional(rollbackFor = Exception.class)
    public boolean stopByAi(Long taskId, String reason) {
        if (taskId == null || taskId <= 0) return false;
        String why = StringUtils.hasText(reason) ? reason.trim() : "user_stop";
        int rows = scanTaskMapper.update(null,
                new UpdateWrapper<ScanTask>()
                        .eq("id", taskId)
                        .ne("status", STATUS_STOPPED)
                        .set("status", STATUS_STOPPED)
                        .set("stop_reason", why)
                        .set("update_time", LocalDateTime.now()));
        return rows > 0;
    }

    /** 6.0 0.6：增量上报 token 使用。返回最新总量。 */
    @Transactional(rollbackFor = Exception.class)
    public long addTokenUsage(Long taskId, int delta) {
        if (taskId == null || taskId <= 0 || delta <= 0) return 0;
        scanTaskMapper.update(null,
                new UpdateWrapper<ScanTask>()
                        .eq("id", taskId)
                        .setSql("token_used = token_used + " + delta));
        ScanTask t = scanTaskMapper.selectById(taskId);
        return t == null || t.getTokenUsed() == null ? 0 : t.getTokenUsed();
    }
}