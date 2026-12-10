package com.sentinel.sentinel_x.service;

import com.baomidou.mybatisplus.core.conditions.query.QueryWrapper;
import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.dto.ScanReportDTO;
import com.sentinel.sentinel_x.dto.ScanReportQueryDTO;
import com.sentinel.sentinel_x.entity.ScanReport;
import com.sentinel.sentinel_x.entity.ScanTask;
import com.sentinel.sentinel_x.common.TaskStatus;
import com.sentinel.sentinel_x.entity.VulnEvidence;
import com.sentinel.sentinel_x.entity.Vulnerability;
import com.sentinel.sentinel_x.mapper.ScanReportMapper;
import com.sentinel.sentinel_x.mapper.ScanTaskMapper;
import com.sentinel.sentinel_x.mapper.VulnEvidenceMapper;
import com.sentinel.sentinel_x.mapper.VulnerabilityMapper;
import com.sentinel.sentinel_x.service.ScanReportService;
import com.sentinel.sentinel_x.utils.HtmlPdfConverter;
import org.springframework.scheduling.concurrent.ThreadPoolTaskExecutor;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

@Service
public class ScanReportServiceImpl implements ScanReportService {

    /** 无自定义模板时的内置样式（与应用 Apple 工作台同源；打印/PDF 友好） */
    private static final String DEFAULT_CSS =
            "@page{size:A4;margin:16mm 15mm;}" +
            ":root{color-scheme:light;}" +
            "body{font-family:-apple-system,'SF Pro Text','SF Pro Display','PingFang SC','Helvetica Neue','Microsoft YaHei',sans-serif;"
            + "color:#1d1d1f;font-size:13.5px;line-height:1.72;margin:0;background:#fff;"
            + "-webkit-font-smoothing:antialiased;}" +
            "h2{font-size:21px;font-weight:600;letter-spacing:-.01em;border-bottom:1px solid rgba(0,0,0,.08);"
            + "padding-bottom:10px;margin:0 0 18px;}" +
            "h3{font-size:15px;font-weight:600;margin:22px 0 10px;}" +
            "h4{font-size:13.5px;font-weight:600;margin:16px 0 6px;}" +
            "h5{font-size:13px;font-weight:600;margin:12px 0 4px;color:#1d1d1f;}" +
            "p{margin:0 0 8px;}" +
            "table{border-collapse:separate;border-spacing:0;width:100%;margin:12px 0 18px;font-size:12.5px;"
            + "border:1px solid rgba(0,0,0,.08);border-radius:10px;overflow:hidden;}" +
            "th,td{padding:9px 12px;text-align:left;vertical-align:top;word-break:break-word;"
            + "border-bottom:1px solid rgba(0,0,0,.06);}" +
            "th{background:#f5f5f7;color:#6e6e73;font-weight:600;font-size:12px;letter-spacing:.01em;}" +
            "tr:last-child td{border-bottom:none;}" +
            ".info{margin:5px 0;line-height:1.75;}" +
            ".info strong{color:#1d1d1f;font-weight:600;}" +
            ".section{margin:20px 0;}" +
            "pre{background:#f5f5f7;border-radius:10px;padding:12px 14px;white-space:pre-wrap;word-break:break-all;"
            + "font-family:'SF Mono',ui-monospace,Menlo,Consolas,monospace;font-size:12px;color:#1d1d1f;}" +
            "code{font-family:'SF Mono',ui-monospace,Menlo,Consolas,monospace;font-size:12px;}" +
            "hr{border:none;border-top:1px solid rgba(0,0,0,.08);margin:20px 0;}" +
            ".tag{display:inline-block;background:#f5f5f7;border-radius:6px;padding:2px 8px;margin:0 4px 2px 0;"
            + "font-size:11.5px;color:#6e6e73;}" +
            ".lv-high{color:#d70015;font-weight:600;}" +
            ".lv-medium{color:#b25000;font-weight:600;}" +
            ".lv-low{color:#248a3d;}" +
            ".report-footer{margin-top:28px;padding-top:12px;border-top:1px solid rgba(0,0,0,.06);"
            + "color:#86868b;font-size:11px;text-align:center;}" +
            "@media print{body{background:#fff;}table{page-break-inside:auto;}tr{page-break-inside:avoid;}}" +
            "@media screen{html{background:#fff;}body{padding:30px 34px;max-width:860px;margin:0 auto;}}";

    private final ScanReportMapper scanReportMapper;
    private final ScanTaskMapper scanTaskMapper;
    private final ObjectMapper objectMapper;
    private final ReportTemplateService reportTemplateService;
    /** D0：报告正文/统计一律读 vulnerability（旧 finding 链路已删除，见契约 §1/§2） */
    private final VulnerabilityMapper vulnerabilityMapper;
    /** 仅用于"证据引用"段补充 vuln_evidence 明细；缺失时静默降级 */
    private final VulnEvidenceMapper vulnEvidenceMapper;
    private final ThreadPoolTaskExecutor reportExecutor = createReportExecutor();

    private static ThreadPoolTaskExecutor createReportExecutor() {
        ThreadPoolTaskExecutor executor = new ThreadPoolTaskExecutor();
        executor.setCorePoolSize(2);
        executor.setMaxPoolSize(4);
        executor.setQueueCapacity(100);
        executor.setThreadNamePrefix("report-gen-");
        executor.initialize();
        return executor;
    }

    public ScanReportServiceImpl(ScanReportMapper scanReportMapper, ScanTaskMapper scanTaskMapper,
                                 ObjectMapper objectMapper, ReportTemplateService reportTemplateService,
                                 VulnerabilityMapper vulnerabilityMapper,
                                 VulnEvidenceMapper vulnEvidenceMapper) {
        this.scanReportMapper = scanReportMapper;
        this.scanTaskMapper = scanTaskMapper;
        this.objectMapper = objectMapper;
        this.reportTemplateService = reportTemplateService;
        this.vulnerabilityMapper = vulnerabilityMapper;
        this.vulnEvidenceMapper = vulnEvidenceMapper;
    }

    @Override
    public IPage<ScanReport> getReportPage(ScanReportQueryDTO dto, Long userId) {
        Page<ScanReport> page = new Page<>(dto.getPageNum(), dto.getPageSize());
        QueryWrapper<ScanReport> wrapper = new QueryWrapper<>();
        wrapper.eq("user_id", userId);
        if (dto.getKeyword() != null && !dto.getKeyword().isEmpty()) {
            wrapper.like("report_name", dto.getKeyword());
        }
        wrapper.orderByDesc("create_time");
        return scanReportMapper.selectPage(page, wrapper);
    }

    @Override
    public void addReport(ScanReportDTO dto, Long userId) {
        // 保留，但前端已移除手动新增，可留空或抛出异常引导使用生成接口
        throw new BusinessException(ErrorCode.PARAM_ERROR, "请使用从任务生成报告接口");
    }

    @Override
    public void deleteReport(Long id, Long userId) {
        ScanReport report = scanReportMapper.selectById(id);
        if (report == null || !report.getUserId().equals(userId)) {
            throw new BusinessException(ErrorCode.NO_PERMISSION, "报告不存在或无权限操作");
        }
        scanReportMapper.deleteById(id);
    }

    @Override
    @Transactional
    public Long generateReport(Long taskId, Long userId) {
        // 1. 检查任务是否存在且属于当前用户
        ScanTask task = scanTaskMapper.selectById(taskId);
        if (task == null || !task.getUserId().equals(userId)) {
            throw new BusinessException(ErrorCode.NO_PERMISSION, "任务不存在或无权限");
        }

        // 2. 检查是否已经生成过报告
        ScanReport existing = scanReportMapper.selectOne(
                new QueryWrapper<ScanReport>().eq("task_id", taskId)
        );
        if (existing != null) {
            return existing.getId();
        }

        // 3. 获取结果 JSON；AI 渗透任务可能只有漏洞记录没有 result_json，
        //    此时仍允许出报告（只渲染"漏洞"章节），避免“有漏洞却导不出报告”。
        String resultJson = task.getResultJson();
        boolean stopped = TaskStatus.STOPPED.getCode().equals(task.getStatus());
        if (resultJson == null || resultJson.isBlank()) {
            Long vulnCount = vulnerabilityMapper.selectCount(new QueryWrapper<Vulnerability>()
                    .eq("task_id", taskId).eq("user_id", userId));
            if (vulnCount == null || vulnCount == 0) {
                // B2：停止任务 0 结果时给出可执行的明确文案（前端展示同一句）
                throw new BusinessException(ErrorCode.PARAM_ERROR, stopped
                        ? "任务已停止且没有产生任何结果，无法生成报告"
                        : "任务无结果，无法生成报告");
            }
            resultJson = null;
        }

        // 4. 构建 HTML 报告（套用默认报告模板的 CSS，无模板时使用内置样式）
        String css = reportTemplateService.getDefaultCss();
        String htmlContent = buildHtmlReport(task, resultJson, css != null ? css : DEFAULT_CSS);

        // 5. 保存报告；停止任务出的报告名带「（未完成）」后缀，避免被当成完整交付
        ScanReport report = new ScanReport();
        report.setReportName("扫描报告-" + taskId + "-" + System.currentTimeMillis()
                + (stopped ? "（未完成）" : ""));
        report.setTaskId(taskId);
        report.setReportContent(htmlContent);
        report.setUserId(userId);
        report.setCreateTime(LocalDateTime.now());
        scanReportMapper.insert(report);
        return report.getId();
    }

    @Override
    public boolean hasReport(Long taskId) {
        if (taskId == null) {
            return false;
        }
        Long count = scanReportMapper.selectCount(
                new QueryWrapper<ScanReport>().eq("task_id", taskId));
        return count != null && count > 0;
    }

    @Override
    public String getReportContent(Long reportId, Long userId) {
        ScanReport report = scanReportMapper.selectById(reportId);
        if (report == null || !report.getUserId().equals(userId)) {
            throw new BusinessException(ErrorCode.NO_PERMISSION, "报告不存在或无权限");
        }
        return report.getReportContent();
    }

    @Override
    public byte[] exportReportPdf(Long reportId, Long userId) {
        String content = getReportContent(reportId, userId);
        try {
            return HtmlPdfConverter.convertToPdf(content);
        } catch (RuntimeException e) {
            throw new BusinessException(ErrorCode.SYSTEM_ERROR, e.getMessage());
        }
    }

    /**
     * HTML 转义：所有来自任务/扫描结果的动态内容必须经过此方法再拼入 HTML，
     * 防止目标地址、banner、标题等字段夹带脚本造成存储型 XSS。
     * 覆盖文本节点与带引号属性两种上下文（& < > " '）。
     */
    private static String esc(String s) {
        if (s == null) return "";
        return s.replace("&", "&amp;")
                .replace("<", "&lt;")
                .replace(">", "&gt;")
                .replace("\"", "&quot;")
                .replace("'", "&#39;");
    }

    /**
     * 模板 CSS 净化：cssStyle 为用户可编辑输入（报告模板管理），嵌入报告 <style> 块前
     * 必须中和上下文逃逸与脚本注入：
     * 1) "<" 全部转义为 CSS 十六进制转义 \3c，从根源杜绝 "</style><script>..." 逃逸出
     *    样式上下文（CSS 中 "<" 仅可能出现在字符串/content 内，\3c 与之等价，不影响正常渲染）；
     * 2) 剥离 expression()/behavior:/javascript:/-moz-binding: 等历史脚本执行点。
     */
    private static String sanitizeCss(String css) {
        if (css == null) return "";
        String safe = css.replace("<", "\\3c ");
        safe = safe.replaceAll("(?i)expression\\s*\\(", "");
        safe = safe.replaceAll("(?i)javascript\\s*:", "");
        safe = safe.replaceAll("(?i)behavior\\s*:", "");
        safe = safe.replaceAll("(?i)-moz-binding\\s*:", "");
        return safe;
    }

    /** 漏洞等级着色：兼容中英文等级值 */
    private static String levelSpan(String level) {
        String text = esc(level);
        if (level == null) return "";
        String lower = level.toLowerCase();
        if (lower.contains("high") || level.contains("严重") || level.contains("高危") || level.contains("高")) {
            return "<span class='lv-high'>" + text + "</span>";
        }
        if (lower.contains("medium") || level.contains("中")) {
            return "<span class='lv-medium'>" + text + "</span>";
        }
        if (lower.contains("low") || level.contains("低")) {
            return "<span class='lv-low'>" + text + "</span>";
        }
        return text;
    }

    /** 端口列表统一渲染为标签样式 */
    private static void appendPortTags(StringBuilder sb, JsonNode arrayNode) {
        if (arrayNode.isArray()) {
            for (JsonNode p : arrayNode) {
                sb.append("<span class='tag'>").append(p.asInt()).append("</span>");
            }
        }
    }

    private String buildHtmlReport(ScanTask task, String resultJson, String css) {
        StringBuilder sb = new StringBuilder();
        sb.append("<!DOCTYPE html><html><head><meta charset='UTF-8'>")
                .append("<title>扫描报告</title>")
                .append("<style>")
                .append(sanitizeCss(css))
                .append("</style></head><body>");
        sb.append("<h2>扫描报告 - ").append(esc(task.getTaskName())).append("</h2>");
        sb.append("<p class='info'><strong>目标:</strong> ").append(esc(task.getTarget())).append("</p>");
        sb.append("<p class='info'><strong>扫描类型:</strong> ").append(esc(task.getScanType())).append("</p>");
        sb.append("<p class='info'><strong>状态:</strong> ").append(esc(task.getStatus())).append("</p>");
        sb.append("<p class='info'><strong>创建时间:</strong> ").append(esc(String.valueOf(task.getCreateTime()))).append("</p>");

        try {
            if (resultJson == null || resultJson.isBlank()) {
                sb.append("<p class='info'>该任务为 Agent 渗透任务，无原始扫描结果 JSON，以下为漏洞汇总。</p>");
                throw new IllegalStateException("__SKIP_RESULT__");
            }
            JsonNode root = objectMapper.readTree(resultJson);
            switch (task.getScanType()) {
                case "port_scan":
                    appendPortScanResult(sb, root);
                    break;
                case "subdomain_scan":
                    appendSubdomainResult(sb, root);
                    break;
                case "web_fingerprint":
                    appendWebFingerprintResult(sb, root);
                    break;
                case "dir_scan":
                    appendDirScanResult(sb, root);
                    break;
                case "auto_scan_asset":
                    appendAutoScanAssetResult(sb, root);
                    break;
                case "alive_detect":
                    appendAliveDetectResult(sb, root);
                    break;
                case "os_fingerprint":
                    appendOsFingerprintResult(sb, root);
                    break;
                case "service_version":
                    appendServiceVersionResult(sb, root);
                    break;
                case "sensitive_file":
                    appendSensitiveFileResult(sb, root);
                    break;
                case "http_header":
                    appendHttpHeaderResult(sb, root);
                    break;
                case "cookie_audit":
                    appendCookieAuditResult(sb, root);
                    break;
                case "config_check":
                    appendConfigCheckResult(sb, root);
                    break;
                case "api_route":
                    appendApiRouteResult(sb, root);
                    break;
                case "sql_injection":
                case "xss":
                case "weak_password":
                case "unauthorized_access":
                case "command_execution":
                case "file_inclusion":
                case "path_traversal":
                case "ssrf":
                case "info_leak":
                    appendVulnResult(sb, root);
                    break;
                default:
                    sb.append("<pre>").append(esc(resultJson)).append("</pre>");
            }
        } catch (Exception e) {
            if (!"__SKIP_RESULT__".equals(e.getMessage())) {
                sb.append("<p style='color:#d70015;'>报告解析失败: ").append(esc(e.getMessage())).append("</p>");
            }
        }
        appendVulnSections(sb, task);
        appendAutoplanStats(sb, task);
        sb.append("<p class='report-footer'>Sentinel-X 安全运营平台 自动生成</p>");
        sb.append("</body></html>");
        return sb.toString();
    }

    /**
     * A8-6：把 Agent 的自动规划链（stats.autoplan）写进后端报告页。
     * 结果 JSON 里没有该键时静默跳过（普通扫描任务不受影响）。
     */
    private void appendAutoplanStats(StringBuilder sb, ScanTask task) {
        try {
            String raw = task.getResultJson();
            if (raw == null || raw.isBlank()) {
                return;
            }
            JsonNode autoplan = objectMapper.readTree(raw).path("stats").path("autoplan");
            if (autoplan.isMissingNode() || autoplan.isNull() || autoplan.isEmpty()) {
                return;
            }
            JsonNode goal = autoplan.path("next_action").path("goal");
            sb.append("<div class='section'><h3>自动规划攻击链（Autoplan）</h3>");
            if (!goal.path("predicate").asText("").isBlank()) {
                String args = goal.path("args").isObject() ? goal.path("args").toString() : "";
                sb.append("<p class='info'><strong>目标：</strong><code>")
                        .append(esc(goal.path("predicate").asText()))
                        .append("</code> ").append(esc(args)).append("</p>");
            }
            JsonNode steps = autoplan.path("steps");
            if (steps.isArray() && steps.size() > 0) {
                sb.append("<table><thead><tr><th>#</th><th>原语</th><th>结论</th>")
                        .append("<th>probe</th><th>control</th><th>信号</th></tr></thead><tbody>");
                int idx = 1;
                for (JsonNode step : steps) {
                    JsonNode probe = step.path("probe");
                    JsonNode control = step.path("control");
                    boolean ok = step.path("ok").asBoolean(false);
                    String verdict = ok ? "成立" : "未成立（" + step.path("rule").asText("-") + "）";
                    sb.append("<tr><td>").append(idx++).append("</td>")
                            .append("<td><code>").append(esc(step.path("primitive").asText())).append("</code></td>")
                            .append("<td>").append(esc(verdict)).append("</td>")
                            .append("<td>").append(probe.path("status").asText("-")).append("/")
                            .append(probe.path("matched").asBoolean(false) ? "命中" : "未命中").append("</td>")
                            .append("<td>").append(control.path("status").asText("-")).append("/")
                            .append(control.path("matched").asBoolean(false) ? "命中" : "未命中").append("</td>")
                            .append("<td>").append(esc(step.path("signal").path("kind").asText("-"))).append("</td></tr>");
                }
                sb.append("</tbody></table>");
            }
            String stopped = autoplan.path("stopped_for").asText("");
            if (!stopped.isBlank()) {
                sb.append("<p class='info'><strong>停止原因：</strong>").append(esc(stopped)).append("</p>");
            }
            JsonNode facts = autoplan.path("facts");
            if (facts.isArray() && facts.size() > 0) {
                sb.append("<p class='info'><strong>已确认事实：</strong>")
                        .append(facts.size()).append(" 条</p>");
            }
            sb.append("</div>");
        } catch (Exception e) {
            // 报告附加信息失败不能影响主报告
            sb.append("<p style='color:#b25000;'>自动链统计解析失败: ")
                    .append(esc(e.getMessage())).append("</p>");
        }
    }


    // ==================== CP-9.4：漏洞 / 攻击链 / 修复建议 / 证据引用 ====================

    /** 等级分组的固定展示顺序（中英文等级值都归一到这四组） */
    private static final String[] LEVEL_ORDER = {"高危", "中危", "低危", "信息/其他"};

    /** 漏洞等级归一化：兼容 high/medium/low、critical/info 与中文等级 */
    private static String levelGroup(String level) {
        if (level == null || level.isBlank()) {
            return "信息/其他";
        }
        String lower = level.toLowerCase();
        if (lower.contains("critical") || lower.contains("high")
                || level.contains("严重") || level.contains("高危") || level.contains("高")) {
            return "高危";
        }
        if (lower.contains("medium") || level.contains("中")) {
            return "中危";
        }
        if (lower.contains("low") || level.contains("低")) {
            return "低危";
        }
        return "信息/其他";
    }

    /** 长文本保护：报告里放全量证据会把 PDF 撑到几百页，统一截断 */
    private static String truncate(String s, int max) {
        if (s == null) {
            return "";
        }
        String text = s.trim();
        return text.length() <= max ? text : text.substring(0, max) + "...";
    }

    /**
     * D0：报告"漏洞"段的唯一数据源是 vulnerability（旧 finding 链路已删除）。
     * 结构保持 CP-9.4 的四段：漏洞总览 / 攻击链 / 修复建议 / 证据引用。
     */
    private void appendVulnSections(StringBuilder sb, ScanTask task) {
        List<Vulnerability> vulns;
        try {
            vulns = vulnerabilityMapper.selectList(new QueryWrapper<Vulnerability>()
                    .eq("task_id", task.getId())
                    .eq("user_id", task.getUserId())
                    .orderByDesc("create_time")
                    .last("LIMIT 50"));
        } catch (Exception e) {
            sb.append("<p class='info'>漏洞章节跳过：").append(esc(e.getMessage())).append("</p>");
            return;
        }
        if (vulns == null || vulns.isEmpty()) {
            return;
        }
        appendVulnOverview(sb, vulns);
        appendAttackChains(sb, vulns);
        appendRemediations(sb, vulns);
        appendEvidenceRefs(sb, vulns);
    }

    /** 按等级分组的漏洞表：漏洞名称 / 状态 / 描述 / 证据 / 修复建议 */
    private void appendVulnOverview(StringBuilder sb, List<Vulnerability> vulns) {
        Map<String, List<Vulnerability>> grouped = new LinkedHashMap<>();
        for (String group : LEVEL_ORDER) {
            grouped.put(group, new ArrayList<>());
        }
        for (Vulnerability v : vulns) {
            grouped.computeIfAbsent(levelGroup(v.getLevel()), k -> new ArrayList<>()).add(v);
        }
        sb.append("<div class='section'><h3>漏洞</h3>");
        sb.append("<p class='info'><strong>漏洞总数:</strong> ").append(vulns.size()).append(" 条</p>");
        for (Map.Entry<String, List<Vulnerability>> entry : grouped.entrySet()) {
            List<Vulnerability> items = entry.getValue();
            if (items == null || items.isEmpty()) {
                continue;
            }
            sb.append("<h4>").append(esc(entry.getKey())).append("（").append(items.size()).append("）</h4>");
            sb.append("<table><thead><tr><th>#</th><th>漏洞名称</th><th>状态</th>")
                    .append("<th>描述</th><th>证据</th><th>修复建议</th></tr></thead><tbody>");
            int idx = 1;
            for (Vulnerability v : items) {
                sb.append("<tr><td>").append(idx++).append("</td>")
                        .append("<td>").append(esc(v.getVulnName())).append("</td>")
                        .append("<td>").append(esc(v.getStatus())).append("</td>")
                        .append("<td>").append(esc(truncate(v.getDescription(), 400))).append("</td>")
                        .append("<td>").append(esc(truncate(v.getEvidence(), 300))).append("</td>")
                        .append("<td>").append(esc(truncate(v.getFixSuggestion(), 400))).append("</td></tr>");
            }
            sb.append("</tbody></table>");
        }
        sb.append("</div>");
    }

    private void appendAttackChains(StringBuilder sb, List<Vulnerability> vulns) {
        sb.append("<div class='section'><h3>攻击链</h3>");
        int idx = 1;
        boolean any = false;
        for (Vulnerability v : vulns) {
            Object chain = extractChain(v.getEvidence());
            if (chain == null) {
                continue;
            }
            any = true;
            sb.append("<h4>").append(idx++).append(". ").append(esc(v.getVulnName())).append("</h4>");
            sb.append("<p class='info'><span class='tag'>").append(esc(v.getLevel())).append("</span></p>");
            renderChain(sb, chain);
        }
        if (!any) {
            sb.append("<p class='info'>暂无攻击链数据</p>");
        }
        sb.append("</div>");
    }

    /** 漏洞证据里若带 attack_chain/attackChain/chain 结构化字段则渲染成链 */
    private Object extractChain(String evidenceJson) {
        if (evidenceJson == null || evidenceJson.isBlank()) {
            return null;
        }
        try {
            JsonNode root = objectMapper.readTree(evidenceJson);
            for (String key : new String[]{"attack_chain", "attackChain", "chain"}) {
                JsonNode node = root.path(key);
                if (!node.isMissingNode() && !node.isNull() && !node.isEmpty()) {
                    return objectMapper.convertValue(node, Object.class);
                }
            }
        } catch (Exception ignored) {
            // 证据不是合法 JSON 时跳过攻击链渲染，不影响其他章节
        }
        return null;
    }

    @SuppressWarnings("unchecked")
    private void renderChain(StringBuilder sb, Object chain) {
        if (chain instanceof List) {
            sb.append("<ol>");
            for (Object step : (List<Object>) chain) {
                if (step instanceof Map) {
                    Map<String, Object> m = (Map<String, Object>) step;
                    Object desc = m.get("description");
                    if (desc == null) desc = m.get("action");
                    if (desc == null) desc = m.get("step");
                    if (desc == null) desc = m;
                    sb.append("<li>").append(esc(String.valueOf(desc))).append("</li>");
                } else {
                    sb.append("<li>").append(esc(String.valueOf(step))).append("</li>");
                }
            }
            sb.append("</ol>");
        } else if (chain instanceof Map) {
            sb.append("<table>");
            for (Map.Entry<String, Object> e : ((Map<String, Object>) chain).entrySet()) {
                sb.append("<tr><th>").append(esc(e.getKey())).append("</th><td>")
                        .append(esc(String.valueOf(e.getValue()))).append("</td></tr>");
            }
            sb.append("</table>");
        } else {
            sb.append("<pre>").append(esc(String.valueOf(chain))).append("</pre>");
        }
    }

    private void appendRemediations(StringBuilder sb, List<Vulnerability> vulns) {
        Map<String, String> seen = new LinkedHashMap<>();
        for (Vulnerability v : vulns) {
            String fix = v.getFixSuggestion();
            if (fix == null || fix.isBlank()) {
                continue;
            }
            String key = (v.getLevel() == null ? "" : v.getLevel())
                    + "|" + (v.getVulnName() == null ? "" : v.getVulnName());
            seen.putIfAbsent(key, fix);
        }
        sb.append("<div class='section'><h3>修复建议</h3>");
        if (seen.isEmpty()) {
            sb.append("<p class='info'>暂无修复建议</p>");
        } else {
            sb.append("<table><tr><th>漏洞</th><th>建议</th></tr>");
            for (Map.Entry<String, String> e : seen.entrySet()) {
                String title = e.getKey().contains("|") ? e.getKey().substring(e.getKey().indexOf('|') + 1) : e.getKey();
                sb.append("<tr><td>").append(esc(title)).append("</td><td>")
                        .append(esc(e.getValue())).append("</td></tr>");
            }
            sb.append("</table>");
        }
        sb.append("</div>");
    }

    /** 证据引用：漏洞自带的 evidence 文本 + vuln_evidence 明细表（有则合并展示） */
    private void appendEvidenceRefs(StringBuilder sb, List<Vulnerability> vulns) {
        List<Long> ids = new ArrayList<>();
        for (Vulnerability v : vulns) {
            if (v.getId() != null) {
                ids.add(v.getId());
            }
        }
        Map<Long, List<VulnEvidence>> evidenceByVuln = new HashMap<>();
        if (!ids.isEmpty()) {
            try {
                List<VulnEvidence> rows = vulnEvidenceMapper.selectList(new QueryWrapper<VulnEvidence>()
                        .in("vuln_id", ids)
                        .orderByAsc("id")
                        .last("LIMIT 200"));
                if (rows != null) {
                    for (VulnEvidence ev : rows) {
                        evidenceByVuln.computeIfAbsent(ev.getVulnId(), k -> new ArrayList<>()).add(ev);
                    }
                }
            } catch (Exception ignored) {
                // 证据表异常时降级为只用 vulnerability.evidence，不影响报告主内容
            }
        }

        boolean any = false;
        for (Vulnerability v : vulns) {
            List<VulnEvidence> rows = evidenceByVuln.get(v.getId());
            boolean hasInline = v.getEvidence() != null && !v.getEvidence().isBlank();
            if (!hasInline && (rows == null || rows.isEmpty())) {
                continue;
            }
            if (!any) {
                sb.append("<div class='section'><h3>证据引用</h3>");
                any = true;
            }
            sb.append("<h4>").append(esc(v.getVulnName())).append("</h4>");
            if (v.getDescription() != null && !v.getDescription().isBlank()) {
                sb.append("<p class='info'><strong>位置：</strong>")
                        .append(esc(truncate(v.getDescription(), 200))).append("</p>");
            }
            if (hasInline) {
                sb.append("<pre>").append(esc(truncate(v.getEvidence(), 800))).append("</pre>");
            }
            if (rows != null) {
                for (VulnEvidence ev : rows) {
                    sb.append("<p class='info'><strong>证据 ").append(esc(ev.getEvidenceType()))
                            .append("：</strong>").append(esc(truncate(ev.getContent(), 300))).append("</p>");
                }
            }
        }
        if (any) {
            sb.append("</div>");
        }
    }

    private void appendPortScanResult(StringBuilder sb, JsonNode root) {
        sb.append("<div class='section'><h3>开放端口</h3>");
        JsonNode openPorts = root.path("open_ports");
        sb.append("<table><tr><th>端口</th><th>服务</th><th>Banner</th></tr>");
        if (openPorts.isArray()) {
            for (JsonNode p : openPorts) {
                sb.append("<tr><td>").append(p.path("port").asInt()).append("</td>");
                sb.append("<td>").append(esc(p.path("service").asText())).append("</td>");
                sb.append("<td>").append(esc(p.path("banner").asText())).append("</td></tr>");
            }
        }
        sb.append("</table>");

        String hostname = root.path("hostname").asText(null);
        String osGuess = root.path("os_guess").asText(null);
        if (hostname != null || osGuess != null) {
            sb.append("<h3>主机信息</h3>");
            sb.append("<p class='info'><strong>主机名:</strong> ").append(hostname != null ? esc(hostname) : "未知").append("</p>");
            sb.append("<p class='info'><strong>操作系统猜测:</strong> ").append(osGuess != null ? esc(osGuess) : "未知").append("</p>");
        }
        sb.append("<p class='info'><strong>总扫描端口数:</strong> ").append(root.path("total_scanned").asInt()).append("</p></div>");
    }

    private void appendSubdomainResult(StringBuilder sb, JsonNode root) {
        sb.append("<div class='section'><h3>发现的子域名</h3>");
        JsonNode subdomains = root.path("subdomains");
        sb.append("<table><tr><th>子域名</th><th>IP地址</th></tr>");
        if (subdomains.isArray()) {
            for (JsonNode s : subdomains) {
                sb.append("<tr><td>").append(esc(s.path("domain").asText())).append("</td>");
                sb.append("<td>").append(esc(s.path("ip").asText())).append("</td></tr>");
            }
        }
        sb.append("</table>");
        sb.append("<p class='info'><strong>总测试条目数:</strong> ").append(root.path("total_tested").asInt()).append("</p></div>");
    }

    private void appendWebFingerprintResult(StringBuilder sb, JsonNode root) {
        sb.append("<div class='section'><h3>指纹识别结果</h3>");
        sb.append("<table><tr><th>项目</th><th>结果</th></tr>");
        sb.append("<tr><td>目标</td><td>").append(esc(root.path("target").asText())).append("</td></tr>");
        sb.append("<tr><td>状态码</td><td>").append(root.path("status_code").asInt()).append("</td></tr>");
        sb.append("<tr><td>CMS</td><td>").append(esc(getJsonText(root, "cms"))).append("</td></tr>");
        sb.append("<tr><td>框架</td><td>").append(esc(getJsonText(root, "framework"))).append("</td></tr>");
        sb.append("<tr><td>服务器</td><td>").append(esc(getJsonText(root, "server"))).append("</td></tr>");
        sb.append("<tr><td>CDN</td><td>").append(esc(getJsonText(root, "cdn"))).append("</td></tr>");
        sb.append("<tr><td>语言</td><td>").append(esc(getJsonText(root, "language"))).append("</td></tr>");
        sb.append("<tr><td>标题</td><td>").append(esc(getJsonText(root, "title"))).append("</td></tr>");
        sb.append("</table></div>");
    }

    private void appendDirScanResult(StringBuilder sb, JsonNode root) {
        sb.append("<div class='section'><h3>目录扫描结果</h3>");
        sb.append("<p class='info'>共测试 ").append(root.path("total_tested").asInt()).append(" 个路径</p>");
        JsonNode foundPaths = root.path("found_paths");
        sb.append("<table><tr><th>路径</th><th>状态码</th><th>内容长度</th><th>标题</th></tr>");
        if (foundPaths.isArray()) {
            for (JsonNode p : foundPaths) {
                sb.append("<tr>");
                sb.append("<td>").append(esc(p.path("path").asText())).append("</td>");
                sb.append("<td>").append(p.path("status_code").asInt()).append("</td>");
                sb.append("<td>").append(p.path("content_length").asInt()).append("</td>");
                sb.append("<td>").append(esc(getJsonText(p, "title"))).append("</td>");
                sb.append("</tr>");
            }
        }
        sb.append("</table></div>");
    }

    private void appendAutoScanAssetResult(StringBuilder sb, JsonNode root) {
        sb.append("<div class='section'><h3>一键扫描资产结果</h3>");
        sb.append("<p class='info'><strong>总目标数:</strong> ")
                .append(root.path("total_targets").asInt()).append("</p>");

        // 子域名列表
        JsonNode subdomains = root.path("subdomains");
        if (subdomains.isArray() && subdomains.size() > 0) {
            sb.append("<h4>发现的子域名</h4>");
            sb.append("<table><tr><th>子域名</th><th>IP</th><th>来源</th></tr>");
            for (JsonNode sub : subdomains) {
                sb.append("<tr>")
                        .append("<td>").append(esc(sub.path("domain").asText())).append("</td>")
                        .append("<td>").append(esc(sub.path("ip").asText(""))).append("</td>")
                        .append("<td>").append(esc(sub.path("sources").toString())).append("</td>")
                        .append("</tr>");
            }
            sb.append("</table>");
        } else {
            sb.append("<p class='info'>未发现子域名</p>");
        }

        // 资产详情
        JsonNode assets = root.path("assets");
        if (assets.isArray()) {
            for (JsonNode asset : assets) {
                sb.append("<h4>目标: ").append(esc(asset.path("target").asText())).append("</h4>");

                // 开放端口
                JsonNode openPorts = asset.path("open_ports");
                if (openPorts.isArray() && openPorts.size() > 0) {
                    sb.append("<h5>开放端口</h5>");
                    sb.append("<table><tr><th>端口</th><th>服务</th><th>Banner</th></tr>");
                    for (JsonNode p : openPorts) {
                        sb.append("<tr>")
                                .append("<td>").append(p.path("port").asInt()).append("</td>")
                                .append("<td>").append(esc(p.path("service").asText())).append("</td>")
                                .append("<td>").append(esc(p.path("banner").asText())).append("</td>")
                                .append("</tr>");
                    }
                    sb.append("</table>");
                } else {
                    sb.append("<p class='info'>无开放端口</p>");
                }

                // 指纹
                JsonNode fp = asset.path("fingerprint");
                if (fp.isObject()) {
                    sb.append("<h5>指纹</h5>");
                    sb.append("<p class='info'>CMS: ").append(esc(fp.path("cms").asText("未识别")))
                            .append("，框架: ").append(esc(fp.path("framework").asText("未识别")))
                            .append("，服务器: ").append(esc(fp.path("server").asText("未识别")))
                            .append("，语言: ").append(esc(fp.path("language").asText("未识别")))
                            .append("</p>");
                }

                // 漏洞
                JsonNode vulns = asset.path("vulns");
                if (vulns.isArray() && vulns.size() > 0) {
                    sb.append("<h5>漏洞</h5>");
                    sb.append("<table><tr><th>漏洞名称</th><th>等级</th><th>置信度</th></tr>");
                    for (JsonNode v : vulns) {
                        sb.append("<tr>")
                                .append("<td>").append(esc(v.path("vuln_name").asText())).append("</td>")
                                .append("<td>").append(levelSpan(v.path("level").asText())).append("</td>")
                                .append("<td>").append(String.format("%.0f%%", v.path("confidence").asDouble() * 100)).append("</td>")
                                .append("</tr>");
                    }
                    sb.append("</table>");
                } else {
                    sb.append("<p class='info'>未发现漏洞</p>");
                }
                sb.append("<hr>");
            }
        }
        sb.append("</div>");
    }

    private void appendVulnResult(StringBuilder sb, JsonNode root) {
        sb.append("<div class='section'><h3>漏洞检测结果</h3>");
        sb.append("<table><tr><th>漏洞名称</th><th>等级</th><th>置信度</th><th>详情</th></tr>");
        sb.append("<tr>");
        sb.append("<td>").append(esc(root.path("vuln_name").asText("未知"))).append("</td>");
        sb.append("<td>").append(levelSpan(root.path("level").asText("未知"))).append("</td>");
        sb.append("<td>").append(root.path("confidence").asDouble()).append("</td>");
        sb.append("<td>").append(esc(root.path("detail").asText(root.path("error").asText("无")))).append("</td>");
        sb.append("</tr></table>");

        JsonNode evidence = root.path("evidence");
        if (evidence.isObject() || evidence.isArray()) {
            sb.append("<h4>证据详情</h4>");
            sb.append("<pre>").append(esc(evidence.toString())).append("</pre>");
        }
        sb.append("</div>");
    }

    /** 存活探测：target / alive / open_ports(int[]) / detail */
    private void appendAliveDetectResult(StringBuilder sb, JsonNode root) {
        sb.append("<div class='section'><h3>存活探测结果</h3>");
        sb.append("<p class='info'><strong>目标:</strong> ").append(esc(root.path("target").asText())).append("</p>");
        boolean alive = root.path("alive").asBoolean(false);
        sb.append("<p class='info'><strong>存活状态:</strong> ")
                .append(alive ? "<span class='lv-low'>存活</span>" : "<span class='lv-high'>不存活</span>")
                .append("</p>");
        sb.append("<p class='info'><strong>开放端口:</strong> ");
        int before = sb.length();
        appendPortTags(sb, root.path("open_ports"));
        if (sb.length() == before) sb.append("无");
        sb.append("</p>");
        sb.append("<p class='info'><strong>详情:</strong> ").append(esc(root.path("detail").asText("无"))).append("</p></div>");
    }

    /** OS 指纹：target / open_ports(int[]) / os_guess / detail */
    private void appendOsFingerprintResult(StringBuilder sb, JsonNode root) {
        sb.append("<div class='section'><h3>OS 指纹探测结果</h3>");
        sb.append("<p class='info'><strong>目标:</strong> ").append(esc(root.path("target").asText())).append("</p>");
        sb.append("<p class='info'><strong>开放端口:</strong> ");
        int before = sb.length();
        appendPortTags(sb, root.path("open_ports"));
        if (sb.length() == before) sb.append("无");
        sb.append("</p>");
        sb.append("<p class='info'><strong>猜测操作系统:</strong> ").append(esc(root.path("os_guess").asText("未知"))).append("</p>");
        sb.append("<p class='info'><strong>详情:</strong> ").append(esc(root.path("detail").asText("-"))).append("</p></div>");
    }

    /** 服务版本识别：services[] {port, service, version} */
    private void appendServiceVersionResult(StringBuilder sb, JsonNode root) {
        sb.append("<div class='section'><h3>服务版本识别结果</h3>");
        sb.append("<table><tr><th>端口</th><th>服务</th><th>版本/Banner</th></tr>");
        JsonNode services = root.path("services");
        if (services.isArray()) {
            for (JsonNode s : services) {
                sb.append("<tr>")
                        .append("<td>").append(s.path("port").asInt()).append("</td>")
                        .append("<td>").append(esc(s.path("service").asText())).append("</td>")
                        .append("<td>").append(esc(s.path("version").asText())).append("</td>")
                        .append("</tr>");
            }
        }
        sb.append("</table></div>");
    }

    /** 敏感文件探测：found_files[] {path, url, size} + total_tested */
    private void appendSensitiveFileResult(StringBuilder sb, JsonNode root) {
        sb.append("<div class='section'><h3>敏感文件探测结果</h3>");
        JsonNode files = root.path("found_files");
        if (files.isArray() && files.size() > 0) {
            sb.append("<table><tr><th>路径</th><th>URL</th><th>大小(字节)</th></tr>");
            for (JsonNode f : files) {
                sb.append("<tr>")
                        .append("<td>").append(esc(f.path("path").asText())).append("</td>")
                        .append("<td>").append(esc(f.path("url").asText())).append("</td>")
                        .append("<td>").append(f.path("size").asInt()).append("</td>")
                        .append("</tr>");
            }
            sb.append("</table>");
        } else {
            sb.append("<p class='info'>未发现敏感文件</p>");
        }
        sb.append("<p class='info'><strong>共测试路径数:</strong> ").append(root.path("total_tested").asInt()).append("</p></div>");
    }

    /** HTTP 安全头检测：missing_headers[] / present_headers[] / score / total */
    private void appendHttpHeaderResult(StringBuilder sb, JsonNode root) {
        sb.append("<div class='section'><h3>HTTP 安全头检测结果</h3>");
        String error = root.path("error").asText(null);
        if (error != null && !error.isBlank()) {
            sb.append("<p class='info'><span class='lv-high'>检测失败: ").append(esc(error)).append("</span></p></div>");
            return;
        }
        JsonNode missing = root.path("missing_headers");
        sb.append("<h4>缺失的安全头</h4>");
        if (missing.isArray() && missing.size() > 0) {
            sb.append("<table><tr><th>Header</th><th>描述</th></tr>");
            for (JsonNode m : missing) {
                sb.append("<tr>")
                        .append("<td>").append(esc(m.path("header").asText())).append("</td>")
                        .append("<td>").append(esc(m.path("description").asText())).append("</td>")
                        .append("</tr>");
            }
            sb.append("</table>");
        } else {
            sb.append("<p class='info'>无缺失</p>");
        }

        JsonNode present = root.path("present_headers");
        sb.append("<h4>已存在的安全头</h4>");
        if (present.isArray() && present.size() > 0) {
            sb.append("<table><tr><th>Header</th><th>值</th></tr>");
            for (JsonNode p : present) {
                sb.append("<tr>")
                        .append("<td>").append(esc(p.path("header").asText())).append("</td>")
                        .append("<td>").append(esc(p.path("value").asText())).append("</td>")
                        .append("</tr>");
            }
            sb.append("</table>");
        } else {
            sb.append("<p class='info'>无</p>");
        }
        sb.append("<p class='info'><strong>安全评分:</strong> ")
                .append(root.path("score").asInt()).append(" / ").append(root.path("total").asInt()).append("</p></div>");
    }

    /** Cookie 安全审计：issues[] {cookie, issue, risk} */
    private void appendCookieAuditResult(StringBuilder sb, JsonNode root) {
        sb.append("<div class='section'><h3>Cookie 安全审计结果</h3>");
        JsonNode issues = root.path("issues");
        if (issues.isArray() && issues.size() > 0) {
            sb.append("<table><tr><th>Cookie名称</th><th>问题</th><th>风险</th></tr>");
            for (JsonNode i : issues) {
                sb.append("<tr>")
                        .append("<td>").append(esc(i.path("cookie").asText())).append("</td>")
                        .append("<td>").append(esc(i.path("issue").asText())).append("</td>")
                        .append("<td>").append(levelSpan(i.path("risk").asText())).append("</td>")
                        .append("</tr>");
            }
            sb.append("</table>");
        } else {
            sb.append("<p class='info'>Cookie 安全配置良好</p>");
        }
        sb.append("</div>");
    }

    /** 配置风险核查：findings[] {path, detail, status} + total_tested */
    private void appendConfigCheckResult(StringBuilder sb, JsonNode root) {
        sb.append("<div class='section'><h3>配置风险核查结果</h3>");
        JsonNode findings = root.path("findings");
        if (findings.isArray() && findings.size() > 0) {
            sb.append("<table><tr><th>路径</th><th>风险描述</th><th>状态码</th></tr>");
            for (JsonNode f : findings) {
                sb.append("<tr>")
                        .append("<td>").append(esc(f.path("path").asText())).append("</td>")
                        .append("<td>").append(esc(f.path("detail").asText())).append("</td>")
                        .append("<td>").append(f.path("status").asInt()).append("</td>")
                        .append("</tr>");
            }
            sb.append("</table>");
        } else {
            sb.append("<p class='info'>未发现配置风险</p>");
        }
        sb.append("<p class='info'><strong>共测试项数:</strong> ").append(root.path("total_tested").asInt()).append("</p></div>");
    }

    /** API 接口探测：found_routes[] (字符串数组) + total_found */
    private void appendApiRouteResult(StringBuilder sb, JsonNode root) {
        sb.append("<div class='section'><h3>API 接口探测结果</h3>");
        JsonNode routes = root.path("found_routes");
        if (routes.isArray() && routes.size() > 0) {
            sb.append("<table><tr><th>#</th><th>接口路径</th></tr>");
            int idx = 1;
            for (JsonNode r : routes) {
                sb.append("<tr>")
                        .append("<td>").append(idx++).append("</td>")
                        .append("<td>").append(esc(r.asText())).append("</td>")
                        .append("</tr>");
            }
            sb.append("</table>");
        } else {
            sb.append("<p class='info'>未发现 API 接口</p>");
        }
        sb.append("<p class='info'><strong>共发现接口数:</strong> ").append(root.path("total_found").asInt()).append("</p></div>");
    }

    private String getJsonText(JsonNode node, String field) {
        JsonNode value = node.get(field);
        return (value == null || value.isNull()) ? "未识别" : value.asText();
    }
}
