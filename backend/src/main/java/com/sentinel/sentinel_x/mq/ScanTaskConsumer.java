package com.sentinel.sentinel_x.mq;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.rabbitmq.client.Channel;
import com.sentinel.sentinel_x.common.TaskStatus;
import com.sentinel.sentinel_x.dto.AssetImportDTO;
import com.sentinel.sentinel_x.entity.ScanTask;
import com.sentinel.sentinel_x.mapper.ScanTaskMapper;
import com.sentinel.sentinel_x.service.AssetService;
import com.sentinel.sentinel_x.service.CrawlResultImportService;
import com.sentinel.sentinel_x.service.ScanReportService;
import com.sentinel.sentinel_x.service.ScanTaskService;
import com.sentinel.sentinel_x.service.VulnerabilityService;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.amqp.core.Message;
import org.springframework.amqp.rabbit.annotation.RabbitListener;
import org.springframework.amqp.rabbit.core.RabbitTemplate;
import org.springframework.scheduling.concurrent.ThreadPoolTaskExecutor;
import org.springframework.stereotype.Component;

import java.io.IOException;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

@Component
@RequiredArgsConstructor
@Slf4j
public class ScanTaskConsumer {

    /** 爬虫扫描类型 */
    private static final String CRAWL_TYPE = "web_crawler";

    /** 结果会产出漏洞记录的扫描类型 */
    private static final java.util.Set<String> VULN_SCAN_TYPES =
            java.util.Set.of(
                    "sql_injection",
                    "xss",
                    "unauthorized_access",
                    "command_execution",
                    "file_inclusion",
                    "path_traversal",
                    "ssrf",
                    "info_leak",
                    "weak_password",
                    "authorized_pentest"
            );

    private final ScanTaskService scanTaskService;
    private final ObjectMapper objectMapper;
    private final ScanTaskMapper scanTaskMapper;
    private final ScanReportService scanReportService;
    private final VulnerabilityService vulnerabilityService;
    private final AssetService assetService;
    private final CrawlResultImportService crawlResultImportService;
    private final RabbitTemplate rabbitTemplate;

    // 报告生成线程池
    private final ThreadPoolTaskExecutor reportExecutor = createReportExecutor();

    private static ThreadPoolTaskExecutor createReportExecutor() {
        ThreadPoolTaskExecutor executor = new ThreadPoolTaskExecutor();
        executor.setCorePoolSize(2);
        executor.setMaxPoolSize(4);
        executor.setQueueCapacity(100);
        executor.setThreadNamePrefix("report-gen-");
        // 拒绝策略改为 CallerRuns：队列满时由消费线程执行，避免报告任务被静默丢弃
        executor.setRejectedExecutionHandler(new java.util.concurrent.ThreadPoolExecutor.CallerRunsPolicy());
        executor.initialize();
        return executor;
    }

    @RabbitListener(queues = "scan_result_queue", ackMode = "MANUAL", concurrency = "3")
    public void onResult(Message message, Channel channel) throws IOException {
        long deliveryTag = message.getMessageProperties().getDeliveryTag();
        try {
            String body = new String(message.getBody());
            Map<String, Object> resultMap = objectMapper.readValue(body, Map.class);

            Long taskId = parseTaskId(resultMap.get("taskId"));
            if (taskId == null) {
                log.error("任务ID无效，丢弃消息: {}", body);
                channel.basicNack(deliveryTag, false, false);
                return;
            }

            String type = resultMap.get("type") instanceof String t ? t : "result";
            if ("progress".equals(type)) {
                // 实时进度/增量结果：入库供前端实时展示；失败不影响 ack
                handleProgress(taskId, resultMap);
            } else {
                handleResult(taskId, resultMap);
            }
            channel.basicAck(deliveryTag, false);
        } catch (Exception e) {
            // 首次失败重投一次；已重投仍失败 → 转 DLQ 后 ack，避免 poison message 无限循环，
            // 同时保留原始消息供人工重放（scan_result_dlq）。
            boolean redelivered = message.getMessageProperties().isRedelivered();
            log.error("处理结果消息失败 redelivered={}", redelivered, e);
            if (!redelivered) {
                channel.basicNack(deliveryTag, false, true);
                return;
            }
            try {
                rabbitTemplate.send(
                        com.sentinel.sentinel_x.config.RabbitDlqConfig.DLX_EXCHANGE,
                        com.sentinel.sentinel_x.config.RabbitDlqConfig.DLQ_ROUTING_KEY,
                        message);
                channel.basicAck(deliveryTag, false);
                log.error("消息已转入 DLQ: exchange={} key={}",
                        com.sentinel.sentinel_x.config.RabbitDlqConfig.DLX_EXCHANGE,
                        com.sentinel.sentinel_x.config.RabbitDlqConfig.DLQ_ROUTING_KEY);
            } catch (Exception dlqEx) {
                log.error("DLQ 转发失败，丢弃消息避免阻塞队列", dlqEx);
                channel.basicNack(deliveryTag, false, false);
            }
        }
    }

    /**
     * 处理引擎的实时进度消息：更新进度百分比并合并增量结果
     */
    private void handleProgress(Long taskId, Map<String, Object> resultMap) {
        try {
            Integer progress = null;
            if (resultMap.get("progress") instanceof Number n) {
                progress = (int) Math.max(0, Math.min(100, Math.round(n.doubleValue())));
            }
            String payloadJson = null;
            if (resultMap.get("payload") != null) {
                payloadJson = objectMapper.writeValueAsString(resultMap.get("payload"));
            }
            scanTaskService.updateTaskProgress(taskId, progress, payloadJson);
        } catch (Exception e) {
            log.warn("更新任务 {} 实时进度失败: {}", taskId, e.getMessage());
        }
    }

    /**
     * 处理引擎的最终结果消息。
     * 状态词汇：SUCCESS/PARTIAL（也兼容旧的 completed/partial）、STOPPED、FAILED。
     */
    private void handleResult(Long taskId, Map<String, Object> resultMap) throws IOException {
        String status = (String) resultMap.get("status");
        String errorMsg = (String) resultMap.get("errorMsg");
        Object resultObj = resultMap.get("result");
        String resultJson = resultObj != null ? objectMapper.writeValueAsString(resultObj) : null;

        // 终态保护：任务已被用户停止或已完成时，丢弃迟到的结果消息，
        // 防止停止任务后引擎的迟到结果把状态改回 FAILED/FINISHED
        ScanTask current = scanTaskMapper.selectById(taskId);
        if (current == null) {
            log.warn("结果消息对应的任务不存在，丢弃: taskId={}", taskId);
            return;
        }
        if (TaskStatus.STOPPED.getCode().equals(current.getStatus())
                || TaskStatus.FINISHED.getCode().equals(current.getStatus())) {
            log.info("任务 {} 已处于终态({})，丢弃迟到的结果消息(status={})", taskId, current.getStatus(), status);
            return;
        }

        String s = status == null ? "" : status.trim().toUpperCase();
        switch (s) {
            case "SUCCESS", "COMPLETED" -> {
                // 先落派生数据（findings/report/asset），全部成功后再置 FINISHED；
                // 任一步抛异常会触发消息重投，避免“100% 完成但零漏洞零报告”。
                handleScanSuccess(taskId, resultJson);
                scanTaskService.updateTaskStatusAndResult(taskId, TaskStatus.FINISHED.getCode(), null, resultJson);
            }
            case "PARTIAL" -> {
                handleScanSuccess(taskId, resultJson);
                // 部分完成：已扫描到的结果完整有效，正常入库并标记完成
                scanTaskService.updateTaskStatusAndResult(taskId, TaskStatus.FINISHED.getCode(),
                        "部分目标未完成扫描，结果可能不完整", resultJson);
            }
            case "STOPPED" -> {
                scanTaskService.updateTaskStatus(taskId, TaskStatus.STOPPED.getCode(),
                        errorMsg != null ? errorMsg : "任务被手动停止");
            }
            default -> {
                scanTaskService.updateTaskStatusAndResult(taskId, TaskStatus.FAILED.getCode(), errorMsg, null);
            }
        }
    }

    private Long parseTaskId(Object obj) {
        if (obj == null) return null;
        if (obj instanceof Number) {
            return ((Number) obj).longValue();
        }
        if (obj instanceof String) {
            try {
                return Long.parseLong((String) obj);
            } catch (NumberFormatException e) {
                return null;
            }
        }
        return null;
    }

    private void handleScanSuccess(Long taskId, String resultJson) {
        ScanTask task = scanTaskMapper.selectById(taskId);
        if (task == null) return;

        // ========== 调整顺序：先资产入库，再漏洞入库，保证漏洞可关联资产 ==========
        // 1. 资产自动入库（仅 auto_scan_asset）
        if ("auto_scan_asset".equals(task.getScanType()) && resultJson != null) {
            try {
                importAssetsFromAutoScan(taskId, task.getUserId(), resultJson);
            } catch (Exception e) {
                log.error("资产自动入库失败, taskId={}", taskId, e);
            }
        }

        // 2. 漏洞自动入库
        if (resultJson != null) {
            try {
                if (VULN_SCAN_TYPES.contains(task.getScanType())) {
                    int imported = vulnerabilityService.importFromScanResult(taskId, task.getUserId(), resultJson);
                    if (imported > 0) log.info("任务 {} 检出漏洞，已自动入库 {} 条", taskId, imported);
                } else if ("auto_scan_asset".equals(task.getScanType())) {
                    importVulnsFromAutoScan(taskId, task.getUserId(), resultJson);
                }
            } catch (Exception e) {
                log.error("漏洞自动入库失败, taskId={}", taskId, e);
            }
        }

        // 2.5 爬虫结果入库
        if (CRAWL_TYPE.equals(task.getScanType()) && resultJson != null) {
            try {
                crawlResultImportService.importFromCrawlResult(task, resultJson);
            } catch (Exception e) {
                log.error("爬虫结果入库失败, taskId={}", taskId, e);
            }
        }

        // 3. 自动生成报告（异步执行）
        if (Boolean.TRUE.equals(task.getAutoReport())) {
            reportExecutor.execute(() -> {
                try {
                    scanReportService.generateReport(taskId, task.getUserId());
                } catch (Exception e) {
                    log.error("自动生成报告失败, taskId={}", taskId, e);
                }
            });
        }
    }

    private void importVulnsFromAutoScan(Long taskId, Long userId, String resultJson) {
        try {
            JsonNode root = objectMapper.readTree(resultJson);
            JsonNode assets = root.path("assets");
            if (!assets.isArray()) return;

            int totalImported = 0;
            for (JsonNode asset : assets) {
                JsonNode vulns = asset.path("vulns");
                if (!vulns.isArray()) continue;
                // 资产目标，用于后续关联
                String assetTarget = asset.path("target").asText("");
                for (JsonNode vuln : vulns) {
                    if (vuln.path("confidence").asDouble(0) <= 0) continue;

                    // 将资产目标注入漏洞JSON，供 VulnerabilityServiceImpl 解析并关联 assetId
                    if (vuln.isObject()) {
                        ((ObjectNode) vuln).put("_asset_target", assetTarget);
                    }
                    String vulnJson = objectMapper.writeValueAsString(vuln);
                    totalImported += vulnerabilityService.importFromScanResult(taskId, userId, vulnJson);
                }
            }
            if (totalImported > 0) {
                log.info("一键扫描资产任务 {} 共入库漏洞 {} 条", taskId, totalImported);
            }
        } catch (Exception e) {
            log.error("解析一键扫描资产漏洞结果失败", e);
        }
    }

    private void importAssetsFromAutoScan(Long taskId, Long userId, String resultJson) {
        try {
            JsonNode root = objectMapper.readTree(resultJson);
            JsonNode subdomains = root.path("subdomains");
            if (!subdomains.isArray()) return;

            AssetImportDTO dto = new AssetImportDTO();
            dto.setTaskId(taskId);
            List<AssetImportDTO.AssetItem> items = new ArrayList<>();

            // 主目标本身必须入库：主目标上检出的漏洞通过 _asset_target 关联资产，
            // 若只入库子域名，主目标的漏洞将因查不到资产而 assetId 为 null
            String primaryTarget = root.path("target_host").asText("");
            if (primaryTarget.isBlank()) {
                primaryTarget = root.path("target").asText("");
            }
            if (!primaryTarget.isBlank()) {
                AssetImportDTO.AssetItem primary = new AssetImportDTO.AssetItem();
                primary.setAssetName(primaryTarget);
                primary.setTarget(primaryTarget);
                primary.setAssetType(detectAssetType(primaryTarget));
                items.add(primary);
            }

            for (JsonNode sub : subdomains) {
                AssetImportDTO.AssetItem item = new AssetImportDTO.AssetItem();
                item.setAssetName(sub.path("domain").asText());
                item.setTarget(sub.path("domain").asText());
                item.setAssetType("DOMAIN");
                items.add(item);
            }
            dto.setAssets(items);
            int imported = assetService.importAssets(dto, userId);
            if (imported > 0) log.info("一键扫描资产任务 {} 共入库资产 {} 个", taskId, imported);
        } catch (Exception e) {
            log.error("解析一键扫描资产资产结果失败", e);
        }
    }

    private String detectAssetType(String target) {
        if (target == null || target.isBlank()) return "DOMAIN";
        if (target.startsWith("http://") || target.startsWith("https://")) return "URL";
        if (target.matches("\\d{1,3}(\\.\\d{1,3}){3}") || target.contains(":")) return "IP";
        return "DOMAIN";
    }
}