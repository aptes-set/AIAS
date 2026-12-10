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
import com.sentinel.sentinel_x.service.ScanVulnImportService;
import com.sentinel.sentinel_x.service.VulnerabilityService;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.amqp.core.Message;
import org.springframework.amqp.rabbit.annotation.RabbitListener;
import org.springframework.amqp.rabbit.core.RabbitTemplate;
import org.springframework.beans.factory.annotation.Value;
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

    /**
     * 结果会产出漏洞记录的扫描类型（10 类，原规则不变）。
     * 常量本体放在 {@link ScanVulnImportService}，与 S2 一键入库共用一份定义。
     */
    private static final java.util.Set<String> VULN_SCAN_TYPES = ScanVulnImportService.VULN_SCAN_TYPES;

    private final ScanTaskService scanTaskService;
    private final ObjectMapper objectMapper;
    private final ScanTaskMapper scanTaskMapper;
    private final ScanReportService scanReportService;
    private final VulnerabilityService vulnerabilityService;
    private final ScanVulnImportService scanVulnImportService;
    private final AssetService assetService;
    private final CrawlResultImportService crawlResultImportService;
    private final RabbitTemplate rabbitTemplate;

    /**
     * S1 信息类结果是否在任务 FINISHED 时自动入库。
     *
     * <p>默认 <b>false</b>：契约 §5 的一键入库验收是「对已完成的 http_header 任务调用 →
     * imported &gt; 0；再调一次 → imported=0」，而 §7 的 ScanDetailView 也明确带「一键入库」
     * 按钮。若 FINISHED 时已经自动入库，用户第一次点按钮只会得到 imported=0，按钮永远没反馈。
     * 因此自动入库做成显式开关（env {@code INFO_SCAN_AUTO_IMPORT=true}），
     * 默认走 S2 手动入库；S1 的判定规则本身在 {@link ScanVulnImportService}，两条路径共用。</p>
     */
    @Value("${aias.scan.info-auto-import:false}")
    private boolean infoAutoImport;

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

        // 终态保护：
        // - FINISHED：保持原行为，丢弃迟到消息（结果已入库、报告已生成）。
        // - STOPPED（B2）：不再一律丢弃。用户停止后引擎回执里往往带着"已经扫到的部分结果"，
        //   丢弃就等于停止任务永远没有报告。改为走 handleStoppedResult：补结果 → 入库 →
        //   生成未完成报告，状态仍保持 STOPPED（不会被改回 FINISHED）。
        ScanTask current = scanTaskMapper.selectById(taskId);
        if (current == null) {
            log.warn("结果消息对应的任务不存在，丢弃: taskId={}", taskId);
            return;
        }
        if (TaskStatus.FINISHED.getCode().equals(current.getStatus())) {
            log.info("任务 {} 已完成，丢弃迟到的结果消息(status={})", taskId, status);
            return;
        }
        if (TaskStatus.STOPPED.getCode().equals(current.getStatus())) {
            String stoppedStatus = status == null ? "" : status.trim().toUpperCase();
            switch (stoppedStatus) {
                case "SUCCESS", "COMPLETED", "PARTIAL", "STOPPED" -> handleStoppedResult(taskId, resultJson);
                default -> log.info("任务 {} 已停止，丢弃迟到的 {} 结果消息", taskId, status);
            }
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
        importResults(task, resultJson);
        maybeGenerateReport(task);
    }

    /**
     * B2：结果入库段（资产 / 漏洞 / 爬虫），FINISHED 与「已停止后补回执」共用。
     * 只做入库，不改任务状态、不生成报告——这两件事由调用方决定。
     */
    private void importResults(ScanTask task, String resultJson) {
        Long taskId = task.getId();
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
                } else if (ScanVulnImportService.INFO_SCAN_TYPES.contains(task.getScanType())) {
                    // S1：信息类扫描（http_header / sensitive_file / cookie_audit / config_check …）
                    // 自动入库默认关闭，见 infoAutoImport 的注释；手动入口是 S2 一键入库接口。
                    if (infoAutoImport) {
                        importInfoScanFindings(task, resultJson);
                    } else {
                        log.info("任务 {}（{}）为信息类结果，等待一键入库（POST /api/vulns/import-from-scan/{}）",
                                taskId, task.getScanType(), taskId);
                    }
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

    }

    /** B2：自动生成报告（异步执行）；STOPPED 补结果路径复用同一入口。 */
    private void maybeGenerateReport(ScanTask task) {
        if (!Boolean.TRUE.equals(task.getAutoReport())) {
            return;
        }
        Long taskId = task.getId();
        Long userId = task.getUserId();
        reportExecutor.execute(() -> {
            try {
                scanReportService.generateReport(taskId, userId);
            } catch (Exception e) {
                log.error("自动生成报告失败, taskId={}", taskId, e);
            }
        });
    }

    /**
     * B2 / A2：任务已被用户停止后，引擎迟到的终态回执不再丢弃，而是
     * 「补结果 → 入库 → 生成未完成报告」，任务状态保持 STOPPED。
     *
     * <p>幂等键 = scan_report 是否已存在：已存在就只补 result_json，
     * 不重复入库、不重复出报告（连投两次只入库一次）。</p>
     */
    private void handleStoppedResult(Long taskId, String resultJson) {
        ScanTask task = scanTaskMapper.selectById(taskId);
        if (task == null) {
            return;
        }
        boolean reportExists = scanReportService.hasReport(taskId);
        if (resultJson != null && !resultJson.isBlank()) {
            scanTaskService.updateTaskStatusAndResult(taskId, TaskStatus.STOPPED.getCode(),
                    task.getErrorMsg(), resultJson);
        }
        if (reportExists) {
            log.info("任务 {} 已停止且已有报告，只补结果、不重复入库", taskId);
            return;
        }
        importResults(task, resultJson);
        maybeGenerateReport(task);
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

    /**
     * S1：信息类扫描结果的放宽入库（契约 §4）。
     *
     * <p>判定规则集中在 {@link ScanVulnImportService}：http_header 的 missing 头 → low、
     * sensitive_file 的 found_files → medium、cookie_audit / config_check 的 issue → low；
     * 漏洞类类型不经过这里（保持 {@code importFromScanResult} 的 confidence 语义）。</p>
     *
     * <p>异常只记日志不抛出：信息类入库失败不能把 FINISHED 状态和报告一起拖掉。</p>
     */
    private void importInfoScanFindings(ScanTask task, String resultJson) {
        try {
            ScanVulnImportService.ImportStat stat = scanVulnImportService.importFromResult(task, resultJson);
            if (stat.imported() > 0 || stat.skipped() > 0) {
                log.info("任务 {}（{}）信息类结果入库: imported={}, skipped={}",
                        task.getId(), task.getScanType(), stat.imported(), stat.skipped());
            }
        } catch (Exception e) {
            log.error("信息类结果入库失败, taskId={}, type={}", task.getId(), task.getScanType(), e);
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