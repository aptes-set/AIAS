package com.sentinel.sentinel_x.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.entity.ScanTask;
import com.sentinel.sentinel_x.mapper.ScanTaskMapper;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * S1 / S2：信息类扫描结果"放宽入库"的唯一实现。
 *
 * <p>契约 docs/contracts/v8/SCAN-AI-RESTORE-CONTRACT.md §4 / §5：</p>
 * <ul>
 *   <li>漏洞类（{@link #VULN_SCAN_TYPES}）保持原规则，直接走
 *       {@link VulnerabilityService#importFromScanResult}（confidence &gt; 0 才入库，AI 路径语义不变）；</li>
 *   <li>信息类（{@link #INFO_SCAN_TYPES}）在结果里存在**明确问题项**时入库：
 *       http_header 的 missing 头 → low、sensitive_file 的 found_files → medium、
 *       cookie_audit / config_check 的 issue / findings → low；</li>
 *   <li>两条入口共用本类，避免 MQ 自动入库（S1）与一键入库（S2）出现两套判定：
 *       {@code ScanTaskConsumer.importInfoScanFindings} 与
 *       {@code POST /api/vulns/import-from-scan/{scanTaskId}}。</li>
 * </ul>
 *
 * <p>幂等：仍由 {@code VulnerabilityServiceImpl.importFromScanResult} 的
 * (user_id, vuln_name, description) 去重兜底，重复调用只会 skipped++。</p>
 */
@Service
@Slf4j
public class ScanVulnImportService {

    /** 结果会产出漏洞记录的扫描类型（与 ScanTaskConsumer 原规则一致） */
    public static final Set<String> VULN_SCAN_TYPES = Set.of(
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

    /**
     * S1 放宽入库的信息类扫描类型。
     * 其中 api_route / web_fingerprint / dir_scan / port_scan / subdomain_scan
     * 只产出"资产信息"而不是"明确问题项"，因此规则里没有对应的入库分支（保持原规则：只留 result_json）。
     */
    public static final Set<String> INFO_SCAN_TYPES = Set.of(
            "http_header",
            "sensitive_file",
            "cookie_audit",
            "config_check",
            "api_route",
            "web_fingerprint",
            "dir_scan",
            "port_scan",
            "subdomain_scan"
    );

    /** 入库结果计数：imported=新增，skipped=已存在/无明确问题项 */
    public record ImportStat(int imported, int skipped) {
    }

    private final VulnerabilityService vulnerabilityService;
    private final ScanTaskMapper scanTaskMapper;
    private final ObjectMapper objectMapper;

    public ScanVulnImportService(VulnerabilityService vulnerabilityService,
                                 ScanTaskMapper scanTaskMapper,
                                 ObjectMapper objectMapper) {
        this.vulnerabilityService = vulnerabilityService;
        this.scanTaskMapper = scanTaskMapper;
        this.objectMapper = objectMapper;
    }

    /**
     * S2：对已完成的扫描任务按已保存的 result_json 重新入库（幂等）。
     * 返回 {imported, skipped, taskId}，只含契约要求的三个键。
     */
    public Map<String, Object> importFromScanTask(Long scanTaskId, Long userId) {
        ScanTask task = scanTaskMapper.selectById(scanTaskId);
        if (task == null || userId == null || !userId.equals(task.getUserId())) {
            throw new BusinessException(ErrorCode.NO_PERMISSION, "任务不存在或无权操作");
        }
        String resultJson = task.getResultJson();
        ImportStat stat = (resultJson == null || resultJson.isBlank())
                ? new ImportStat(0, 0)
                : importFromResult(task, resultJson);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("imported", stat.imported());
        out.put("skipped", stat.skipped());
        out.put("taskId", scanTaskId);
        return out;
    }

    /**
     * 按扫描类型选择入库规则：信息类走 S1 放宽规则，其余沿用原单条漏洞规则。
     */
    public ImportStat importFromResult(ScanTask task, String resultJson) {
        if (task == null || resultJson == null || resultJson.isBlank()) {
            return new ImportStat(0, 0);
        }
        Long taskId = task.getId();
        Long userId = task.getUserId();
        if (!INFO_SCAN_TYPES.contains(task.getScanType())) {
            int imported = vulnerabilityService.importFromScanResult(taskId, userId, resultJson);
            return new ImportStat(imported, imported > 0 ? 0 : 1);
        }
        JsonNode root;
        try {
            root = objectMapper.readTree(resultJson);
        } catch (Exception e) {
            log.warn("任务 {} 的 result_json 无法解析，跳过信息类入库: {}", taskId, e.getMessage());
            return new ImportStat(0, 0);
        }
        List<String> payloads = buildInfoVulnPayloads(task.getScanType(), root, task.getTarget());
        int imported = 0;
        int skipped = 0;
        for (String payload : payloads) {
            int n = vulnerabilityService.importFromScanResult(taskId, userId, payload);
            if (n > 0) {
                imported++;
            } else {
                skipped++;
            }
        }
        return new ImportStat(imported, skipped);
    }

    /**
     * S1 规则本体：把插件结果里的"明确问题项"翻译成 vulnerability 可入库的单条 JSON。
     *
     * <p>生成的 JSON 结构与引擎漏洞插件的输出一致（vuln_name / level / target /
     * confidence / evidence / _asset_target），因此下游 {@code importFromScanResult}
     * 的解析、资产关联、结构化证据写入全部复用，不需要第二套落库逻辑。</p>
     */
    List<String> buildInfoVulnPayloads(String scanType, JsonNode root, String taskTarget) {
        List<String> payloads = new ArrayList<>();
        if (scanType == null || root == null) {
            return payloads;
        }
        String target = firstNonBlank(
                taskTarget,
                root.path("target").asText(""));
        switch (scanType) {
            case "http_header" -> {
                // 只入库 status=missing 的头（invalid 是"配置错误"，契约 §4 未点名，保持不猜）
                for (JsonNode f : arrayAt(root, "findings")) {
                    if (!"missing".equalsIgnoreCase(f.path("status").asText(""))) {
                        continue;
                    }
                    String header = f.path("header").asText("");
                    if (header.isBlank()) {
                        continue;
                    }
                    Map<String, Object> evidence = new LinkedHashMap<>();
                    evidence.put("header", header);
                    evidence.put("status", "missing");
                    evidence.put("description", f.path("description").asText(""));
                    evidence.put("recommendation", f.path("recommendation").asText(""));
                    payloads.add(payload("缺少安全响应头: " + header, "low", target, evidence));
                }
            }
            case "sensitive_file" -> {
                for (JsonNode f : arrayAt(root, "found_files")) {
                    String path = firstNonBlank(f.path("path").asText(""), f.path("url").asText(""));
                    if (path.isBlank()) {
                        continue;
                    }
                    Map<String, Object> evidence = new LinkedHashMap<>();
                    evidence.put("path", path);
                    evidence.put("url", f.path("url").asText(""));
                    evidence.put("size", f.path("size").asLong(0));
                    payloads.add(payload("敏感文件暴露: " + path, "medium", target, evidence));
                }
            }
            case "cookie_audit" -> {
                for (JsonNode issue : arrayAt(root, "issues")) {
                    String cookie = issue.path("cookie").asText("");
                    String text = issue.path("issue").asText("");
                    if (text.isBlank()) {
                        continue;
                    }
                    String name = cookie.isBlank()
                            ? "Cookie 安全配置问题: " + text
                            : "Cookie 安全配置问题: " + cookie + " - " + text;
                    Map<String, Object> evidence = new LinkedHashMap<>();
                    evidence.put("cookie", cookie);
                    evidence.put("issue", text);
                    evidence.put("risk", issue.path("risk").asText(""));
                    payloads.add(payload(name, "low", target, evidence));
                }
            }
            case "config_check" -> {
                for (JsonNode f : arrayAt(root, "findings")) {
                    String detail = f.path("detail").asText("");
                    String path = firstNonBlank(f.path("path").asText(""), f.path("url").asText(""));
                    if (detail.isBlank() && path.isBlank()) {
                        continue;
                    }
                    String name = path.isBlank()
                            ? "配置风险: " + detail
                            : "配置风险: " + path + " - " + detail;
                    Map<String, Object> evidence = new LinkedHashMap<>();
                    evidence.put("path", path);
                    evidence.put("url", f.path("url").asText(""));
                    evidence.put("status_code", f.path("status_code").asInt(0));
                    evidence.put("detail", detail);
                    evidence.put("fix", f.path("fix").asText(""));
                    evidence.put("severity", f.path("severity").asText(""));
                    evidence.put("evidence", f.path("evidence").asText(""));
                    payloads.add(payload(name, "low", target, evidence));
                }
            }
            default -> {
                // api_route / web_fingerprint / dir_scan / port_scan / subdomain_scan：
                // 只描述资产，不是"明确问题项"，不入库（保持原规则）。
            }
        }
        return payloads;
    }

    /**
     * 拼一条可入库的漏洞 JSON。
     *
     * <p>confidence 固定 1.0：这些都是"插件已直接观测到"的事实（头确实缺失、文件确实可读、
     * 配置项确实命中），不是推断；下游 {@code importFromScanResult} 的 confidence&gt;0 门槛
     * 与 AI 路径语义都保持不变。</p>
     *
     * <p>evidence 里放 param / response_snippet 两个下游认识的键，使
     * importFromScanResult 生成的 description 天然带上区分度
     * （"目标: X，参数: Y，响应摘要: Z"），保证 (vuln_name, description) 去重准确。</p>
     */
    private String payload(String vulnName, String level, String target, Map<String, Object> evidence) {
        String safeTarget = target == null ? "" : target;
        ObjectNode node = objectMapper.createObjectNode();
        node.put("vuln_name", vulnName);
        node.put("level", level);
        node.put("target", safeTarget);
        node.put("confidence", 1.0);
        if (!safeTarget.isBlank()) {
            // 与 ScanTaskConsumer.importVulnsFromAutoScan 同一机制：让漏洞能关联到资产
            node.put("_asset_target", safeTarget);
        }
        ObjectNode ev = node.putObject("evidence");
        ev.put("param", firstNonBlank(
                String.valueOf(evidence.getOrDefault("header", "")),
                String.valueOf(evidence.getOrDefault("path", "")),
                String.valueOf(evidence.getOrDefault("cookie", ""))));
        ev.put("response_snippet", buildSnippet(evidence));
        for (Map.Entry<String, Object> entry : evidence.entrySet()) {
            Object value = entry.getValue();
            if (value == null) {
                continue;
            }
            if (value instanceof Integer || value instanceof Long) {
                ev.put(entry.getKey(), ((Number) value).longValue());
            } else {
                ev.put(entry.getKey(), String.valueOf(value));
            }
        }
        return node.toString();
    }

    private static String buildSnippet(Map<String, Object> evidence) {
        StringBuilder sb = new StringBuilder();
        for (String key : new String[]{"description", "issue", "detail", "evidence", "url", "recommendation", "fix", "risk"}) {
            String value = evidence.get(key) == null ? "" : String.valueOf(evidence.get(key)).trim();
            if (value.isEmpty()) {
                continue;
            }
            if (sb.length() > 0) {
                sb.append("；");
            }
            sb.append(value);
            if (sb.length() >= 80) {
                break;
            }
        }
        String text = sb.toString();
        return text.length() <= 100 ? text : text.substring(0, 100);
    }

    /** 兼容沙箱/包装层：先取顶层数组，取不到再看 result 节点下（契约外但成本极低） */
    private static JsonNode arrayAt(JsonNode root, String field) {
        JsonNode direct = root.path(field);
        if (direct.isArray()) {
            return direct;
        }
        JsonNode nested = root.path("result").path(field);
        return nested.isArray() ? nested : com.fasterxml.jackson.databind.node.JsonNodeFactory.instance.arrayNode();
    }

    private static String firstNonBlank(String... values) {
        for (String v : values) {
            if (v != null && !v.isBlank()) {
                return v;
            }
        }
        return "";
    }
}
