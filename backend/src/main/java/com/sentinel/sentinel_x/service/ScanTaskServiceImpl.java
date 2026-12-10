package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.common.TaskStatus;
import com.sentinel.sentinel_x.dto.ScanTaskCreateDTO;
import com.sentinel.sentinel_x.dto.ScanTaskQueryDTO;
import com.sentinel.sentinel_x.entity.ScanReport;
import com.sentinel.sentinel_x.entity.ScanTask;
import com.sentinel.sentinel_x.mapper.ScanReportMapper;
import com.sentinel.sentinel_x.mapper.ScanTaskMapper;
import com.sentinel.sentinel_x.mapper.VulnerabilityMapper;
import com.sentinel.sentinel_x.mq.ScanTaskProducer;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.util.StringUtils;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

@Service
@RequiredArgsConstructor
@Slf4j
public class ScanTaskServiceImpl implements ScanTaskService {

    private final ScanTaskMapper scanTaskMapper;
    private final ScanTaskProducer scanTaskProducer;
    private final ObjectMapper objectMapper;
    private final EngineStatusService engineStatusService;
    private final DashboardService dashboardService;
    private final ScanReportMapper scanReportMapper;
    private final VulnerabilityMapper vulnerabilityMapper;

    @Override
    @Transactional(rollbackFor = Exception.class)
    public Long createTask(ScanTaskCreateDTO dto, Long userId) {
        if (engineStatusService == null || !engineStatusService.isEngineOnline()) {
            throw new BusinessException(ErrorCode.SYSTEM_ERROR, "当前无在线扫描引擎，任务创建失败");
        }
        if (!engineStatusService.hasAvailableEngine()) {
            throw new BusinessException(ErrorCode.SYSTEM_ERROR, "所有引擎负载过高，请稍后重试");
        }
        // 1. 自动生成任务名称（如果为空）
        if (dto.getTaskName() == null || dto.getTaskName().trim().isEmpty()) {
            dto.setTaskName(generateDefaultTaskName(dto.getScanType(), dto.getTarget()));
        }

        // 2. 创建任务实体并保存基本信息
        ScanTask task = new ScanTask();
        task.setTaskName(dto.getTaskName());
        task.setTarget(dto.getTarget());
        task.setScanType(dto.getScanType());
        task.setStatus(TaskStatus.WAITING.getCode());
        task.setProgress(0);
        task.setUserId(userId);
        task.setCreateTime(LocalDateTime.now());
        task.setUpdateTime(LocalDateTime.now());
        task.setAutoReport(dto.getAutoReport() != null ? dto.getAutoReport() : false);

        // 3. 保存原始 options 到数据库（不进行端口展开，避免字段过长）
        Map<String, Object> rawOptions = dto.getOptions() != null ? dto.getOptions() : new HashMap<>();
        try {
            task.setOptions(objectMapper.writeValueAsString(rawOptions));
        } catch (JsonProcessingException e) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "options 序列化失败");
        }

        // 4. 插入任务记录
        scanTaskMapper.insert(task);
        dashboardService.evictUserCache(userId);

        // 5. 准备发送消息的 options（仅将数字或范围字符串解析为数组，预设组名保持原样）
        Map<String, Object> messageOptions = new HashMap<>(rawOptions);
        Object portsObj = messageOptions.get("ports");
        if (portsObj instanceof String portsStr && !portsStr.isBlank()) {
            if (!isPresetPortGroup(portsStr)) {
                messageOptions.put("ports", parsePorts(portsStr));
            }
        }

        // 6. 更新任务状态为 RUNNING（随事务一起提交，引擎侧超时兜底依赖 update_time）
        task.setStatus(TaskStatus.RUNNING.getCode());
        task.setUpdateTime(LocalDateTime.now());
        scanTaskMapper.updateById(task);

        // 7. 事务提交成功后再发送 MQ 消息：
        //    若事务回滚，任务记录不存在，消息也不会发出，避免引擎扫描一个不存在的任务 ID
        final ScanTask finalTask = task;
        final Map<String, Object> finalOptions = messageOptions;
        if (TransactionSynchronizationManager.isSynchronizationActive()) {
            TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
                @Override
                public void afterCommit() {
                    sendTaskMessage(finalTask, finalOptions);
                }
            });
        } else {
            // 无事务上下文时（理论上不会发生）直接发送
            sendTaskMessage(finalTask, finalOptions);
        }

        return task.getId();
    }

    /**
     * 事务提交后发送任务消息；发送失败则将任务标记为 FAILED，
     * 避免任务永远停留在 RUNNING 状态
     */
    private void sendTaskMessage(ScanTask task, Map<String, Object> messageOptions) {
        try {
            scanTaskProducer.sendTask(task, messageOptions);
        } catch (Exception e) {
            log.error("发送任务消息失败, taskId={}", task.getId(), e);
            task.setStatus(TaskStatus.FAILED.getCode());
            task.setErrorMsg("任务下发失败，请重试");
            task.setUpdateTime(LocalDateTime.now());
            scanTaskMapper.updateById(task);
        }
    }

    /**
     * 生成默认任务名称：扫描类型-目标-时间戳
     */
    private String generateDefaultTaskName(String scanType, String target) {
        String typeLabel = getScanTypeLabel(scanType);
        String timestamp = LocalDateTime.now()
                .format(java.time.format.DateTimeFormatter.ofPattern("yyyyMMddHHmmss"));
        return typeLabel + "-" + target + "-" + timestamp;
    }

    /**
     * 获取扫描类型中文标签
     */
    private String getScanTypeLabel(String scanType) {
        if (scanType == null) {
            return "扫描任务";
        }
        switch (scanType) {
            case "port_scan":
                return "端口扫描";
            case "subdomain_scan":
                return "子域名扫描";
            case "web_fingerprint":
                return "Web指纹识别";
            case "dir_scan":
                return "目录扫描";
            case "web_crawler":
                return "安全爬虫";
            default:
                return "扫描任务";
        }
    }

    @Override
    public IPage<ScanTask> getTaskPage(ScanTaskQueryDTO dto, Long userId) {
        Page<ScanTask> page = new Page<>(dto.getPageNum(), dto.getPageSize());
        QueryWrapper<ScanTask> wrapper = new QueryWrapper<>();
        wrapper.eq("user_id", userId);
        if (StringUtils.hasText(dto.getStatus())) {
            wrapper.eq("status", dto.getStatus());
        }
        if (StringUtils.hasText(dto.getKeyword())) {
            wrapper.and(w -> w.like("task_name", dto.getKeyword())
                    .or().like("target", dto.getKeyword()));
        }
        wrapper.orderByDesc("create_time");
        return scanTaskMapper.selectPage(page, wrapper);
    }

    @Override
    public ScanTask getTaskDetail(Long taskId, Long userId) {
        ScanTask task = scanTaskMapper.selectById(taskId);
        if (task == null || !task.getUserId().equals(userId)) {
            throw new BusinessException(ErrorCode.NO_PERMISSION, "任务不存在或无权限查看");
        }
        return task;
    }

    @Override
    public void updateTaskStatus(Long taskId, String status, String errorMsg) {
        updateTaskStatusAndResult(taskId, status, errorMsg, null);
    }

    @Override
    @Transactional(rollbackFor = Exception.class)
    public void updateTaskStatusAndResult(Long taskId, String status, String errorMsg, String resultJson) {
        ScanTask task = scanTaskMapper.selectById(taskId);
        if (task == null) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "任务不存在");
        }
        task.setStatus(status);
        task.setErrorMsg(errorMsg);
        if (TaskStatus.FINISHED.getCode().equals(status)) {
            task.setProgress(100);
            task.setResultJson(resultJson);
        } else if (TaskStatus.STOPPED.getCode().equals(status)) {
            // B2：停止任务不再无条件清空结果。停止前/停止瞬间引擎已产出的部分结果
            // 是出"未完成报告"的唯一依据，清空它等于让停止任务永远没有报告。
            if (resultJson != null && !resultJson.isBlank()) {
                task.setResultJson(resultJson);
            }
        } else {
            task.setResultJson(null);
        }
        task.setUpdateTime(LocalDateTime.now());
        scanTaskMapper.updateById(task);
        dashboardService.evictUserCache(task.getUserId());
    }

    @Override
    public void updateTaskProgress(Long taskId, Integer progress, String payloadJson) {
        ScanTask task = scanTaskMapper.selectById(taskId);
        if (task == null) {
            return;
        }
        // 终态保护：只有运行中的任务接受进度更新，停止/完成后迟到的进度直接丢弃，
        // 防止已停止的任务被迟到的进度消息"复活"
        if (!TaskStatus.RUNNING.getCode().equals(task.getStatus())
                && !TaskStatus.WAITING.getCode().equals(task.getStatus())) {
            return;
        }
        if (progress != null) {
            task.setProgress(Math.max(0, Math.min(100, progress)));
        }
        if (payloadJson != null) {
            try {
                task.setResultJson(mergeProgressPayload(task, payloadJson));
            } catch (Exception e) {
                log.warn("合并任务 {} 的增量结果失败: {}", taskId, e.getMessage());
            }
        }
        // 刷新 update_time：超时兜底任务据此识别"任务仍在推进"，避免误杀长任务
        task.setUpdateTime(LocalDateTime.now());
        scanTaskMapper.updateById(task);
    }

    /**
     * 将引擎推送的增量结果合并进任务当前的 resultJson：
     * {"subdomains":[...]} 覆盖子域名列表；{"asset":{...}} 按 target 更新/追加单台主机结果
     */
    @SuppressWarnings("unchecked")
    private String mergeProgressPayload(ScanTask task, String payloadJson) throws JsonProcessingException {
        com.fasterxml.jackson.databind.JsonNode payload = objectMapper.readTree(payloadJson);
        com.fasterxml.jackson.databind.node.ObjectNode root;
        if (task.getResultJson() != null && !task.getResultJson().isBlank()) {
            try {
                com.fasterxml.jackson.databind.JsonNode existing = objectMapper.readTree(task.getResultJson());
                root = existing.isObject()
                        ? (com.fasterxml.jackson.databind.node.ObjectNode) existing
                        : objectMapper.createObjectNode();
            } catch (Exception e) {
                root = objectMapper.createObjectNode();
            }
        } else {
            root = objectMapper.createObjectNode();
        }

        if (!root.has("subdomains") || !root.get("subdomains").isArray()) {
            root.set("subdomains", objectMapper.createArrayNode());
        }
        if (!root.has("assets") || !root.get("assets").isArray()) {
            root.set("assets", objectMapper.createArrayNode());
        }

        com.fasterxml.jackson.databind.JsonNode subs = payload.get("subdomains");
        if (subs != null && subs.isArray()) {
            root.set("subdomains", subs);
        }
        com.fasterxml.jackson.databind.JsonNode asset = payload.get("asset");
        if (asset != null && asset.isObject()) {
            String assetTarget = asset.path("target").asText("");
            com.fasterxml.jackson.databind.node.ArrayNode assets =
                    (com.fasterxml.jackson.databind.node.ArrayNode) root.get("assets");
            boolean replaced = false;
            for (int i = 0; i < assets.size(); i++) {
                if (assets.get(i).path("target").asText("").equals(assetTarget)) {
                    assets.set(i, asset);
                    replaced = true;
                    break;
                }
            }
            if (!replaced) {
                assets.add(asset);
            }
        }
        return objectMapper.writeValueAsString(root);
    }

    @Override
    public void stopTask(Long taskId, Long userId) {
        ScanTask task = scanTaskMapper.selectById(taskId);
        if (task == null || !task.getUserId().equals(userId)) {
            throw new BusinessException(ErrorCode.NO_PERMISSION, "任务不存在或无权限");
        }
        if (!TaskStatus.RUNNING.getCode().equals(task.getStatus()) &&
                !TaskStatus.WAITING.getCode().equals(task.getStatus())) {
            throw new BusinessException(ErrorCode.PARAM_ERROR, "任务已结束，无法停止");
        }

        // 更新任务状态为 STOPPED
        task.setStatus(TaskStatus.STOPPED.getCode());
        task.setUpdateTime(LocalDateTime.now());
        scanTaskMapper.updateById(task);
        dashboardService.evictUserCache(userId);

        // 发送停止指令
        scanTaskProducer.sendStopTask(taskId);
    }

    @Override
    @Transactional(rollbackFor = Exception.class)
    public void deleteTask(Long taskId, Long userId) {
        ScanTask task = scanTaskMapper.selectById(taskId);
        if (task == null || !task.getUserId().equals(userId)) {
            throw new BusinessException(ErrorCode.NO_PERMISSION, "任务不存在或无权限删除");
        }
        // 同步删除该任务关联的扫描报告，避免报告成为 taskId 无效的孤儿数据
        QueryWrapper<ScanReport> reportWrapper = new QueryWrapper<>();
        reportWrapper.eq("task_id", taskId).eq("user_id", userId);
        scanReportMapper.delete(reportWrapper);
        scanTaskMapper.deleteById(taskId);
        dashboardService.evictUserCache(userId);
    }

    @Override
    public List<Map<String, Object>> recentAiAnalysis(Long userId, int limit) {
        int safeLimit = Math.min(Math.max(limit, 1), 50);
        QueryWrapper<ScanTask> wrapper = new QueryWrapper<>();
        wrapper.eq("user_id", userId).orderByDesc("create_time");
        wrapper.last("LIMIT " + safeLimit);
        List<ScanTask> tasks = scanTaskMapper.selectList(wrapper);

        // 批量取 vulnIds，避免每个任务一次查询（原实现 50 条任务 = 51 次查询）
        List<Long> taskIds = tasks.stream().map(ScanTask::getId).toList();
        Map<Long, List<Long>> vulnIdsByTask = new HashMap<>();
        if (!taskIds.isEmpty()) {
            QueryWrapper<com.sentinel.sentinel_x.entity.Vulnerability> vw = new QueryWrapper<>();
            vw.in("task_id", taskIds).select("id", "task_id");
            for (com.sentinel.sentinel_x.entity.Vulnerability v : vulnerabilityMapper.selectList(vw)) {
                vulnIdsByTask.computeIfAbsent(v.getTaskId(), k -> new ArrayList<>()).add(v.getId());
            }
        }

        List<Map<String, Object>> out = new ArrayList<>();
        for (ScanTask task : tasks) {
            Map<String, Object> item = new HashMap<>();
            item.put("taskId", task.getId());
            item.put("taskName", task.getTaskName());
            item.put("target", task.getTarget());
            item.put("scanType", task.getScanType());
            item.put("status", task.getStatus());
            item.put("createTime", task.getCreateTime());
            item.put("aiSummary", extractAiSummary(task.getResultJson()));
            item.put("vulnIds", vulnIdsByTask.getOrDefault(task.getId(), List.of()));
            out.add(item);
        }
        return out;
    }

    /** 从任务 resultJson 的 evidence 键提取五维分析概要（引擎 AuthorizedPentestEngine 产出） */
    private Map<String, Object> extractAiSummary(String resultJson) {
        Map<String, Object> summary = new HashMap<>();
        if (resultJson == null || resultJson.isBlank()) {
            return summary;
        }
        com.fasterxml.jackson.databind.JsonNode root;
        try {
            root = objectMapper.readTree(resultJson);
        } catch (JsonProcessingException e) {
            return summary;
        }
        com.fasterxml.jackson.databind.JsonNode evidence = root.path("evidence");
        if (!evidence.isObject()) {
            return summary;
        }
        com.fasterxml.jackson.databind.JsonNode devMindset = evidence.path("dev_mindset_result");
        if (devMindset.isObject()) {
            Map<String, Object> dm = new HashMap<>();
            dm.put("present", true);
            dm.put("predictedVulnTypes", toStringList(devMindset.path("predicted_vuln_types")));
            dm.put("model", devMindset.path("model").asText(null));
            summary.put("devMindset", dm);
        }
        com.fasterxml.jackson.databind.JsonNode psychology = evidence.path("psychology_profile");
        if (psychology.isObject()) {
            Map<String, Object> psy = new HashMap<>();
            psy.put("present", true);
            psy.put("profileConfidence", psychology.path("profile_confidence").asDouble(0));
            psy.put("aiCodeRatio", psychology.path("ai_code_ratio").asDouble(0));
            summary.put("psychology", psy);
        }
        com.fasterxml.jackson.databind.JsonNode dataflow = evidence.path("dataflow_findings");
        if (dataflow.isObject()) {
            Map<String, Object> df = new HashMap<>();
            df.put("present", true);
            df.put("findingCount", dataflow.path("findings").size());
            summary.put("dataflow", df);
        }
        com.fasterxml.jackson.databind.JsonNode blackbox = evidence.path("ai_test_results");
        if (blackbox.isObject()) {
            Map<String, Object> bb = new HashMap<>();
            bb.put("present", true);
            bb.put("suggestionsTotal", blackbox.path("suggestions_total").asInt(0));
            bb.put("confirmedFindings", blackbox.path("confirmed_findings").asInt(0));
            summary.put("blackbox", bb);
        }
        com.fasterxml.jackson.databind.JsonNode fusion = evidence.path("ai_fusion");
        if (fusion.isObject()) {
            Map<String, Object> fu = new HashMap<>();
            fu.put("present", true);
            fu.put("riskLevel", fusion.path("risk_level").asText(null));
            fu.put("fusedScore", fusion.path("fused_score").asDouble(0));
            summary.put("fusion", fu);
        }
        return summary;
    }

    private List<String> toStringList(com.fasterxml.jackson.databind.JsonNode node) {
        List<String> out = new ArrayList<>();
        if (node.isArray()) {
            for (com.fasterxml.jackson.databind.JsonNode n : node) {
                out.add(n.asText());
            }
        }
        return out;
    }

    /** 按来源任务反查自动入库的漏洞 ID（vulnerability.task_id 由 importFromScanResult 回填） */
    private List<Long> findVulnIdsByTask(Long taskId) {
        try {
            QueryWrapper<com.sentinel.sentinel_x.entity.Vulnerability> wrapper = new QueryWrapper<>();
            wrapper.eq("task_id", taskId).select("id");
            return vulnerabilityMapper.selectList(wrapper).stream()
                    .map(com.sentinel.sentinel_x.entity.Vulnerability::getId)
                    .toList();
        } catch (Exception e) {
            // 查询失败不影响任务列表展示（如旧库未执行 V5 迁移）
            return List.of();
        }
    }

    private boolean isPresetPortGroup(String portsStr) {
        return "common".equalsIgnoreCase(portsStr)
                || "web".equalsIgnoreCase(portsStr)
                || "db".equalsIgnoreCase(portsStr)
                || "all".equalsIgnoreCase(portsStr);
    }

    private List<Integer> parsePorts(String portsStr) {
        List<Integer> ports = new ArrayList<>();
        String[] parts = portsStr.split(",");
        for (String part : parts) {
            part = part.trim();
            if (part.isEmpty()) continue;
            if (part.contains("-")) {
                String[] range = part.split("-");
                if (range.length == 2) {
                    try {
                        int start = Integer.parseInt(range[0].trim());
                        int end = Integer.parseInt(range[1].trim());
                        if (start > end) {
                            throw new BusinessException(ErrorCode.PARAM_ERROR, "端口范围无效: " + part);
                        }
                        for (int p = start; p <= end; p++) {
                            ports.add(p);
                        }
                    } catch (NumberFormatException e) {
                        throw new BusinessException(ErrorCode.PARAM_ERROR, "端口格式错误: " + part);
                    }
                } else {
                    throw new BusinessException(ErrorCode.PARAM_ERROR, "端口范围格式无效: " + part);
                }
            } else {
                try {
                    ports.add(Integer.parseInt(part));
                } catch (NumberFormatException e) {
                    throw new BusinessException(ErrorCode.PARAM_ERROR, "端口格式错误: " + part);
                }
            }
        }
        return ports;
    }
}