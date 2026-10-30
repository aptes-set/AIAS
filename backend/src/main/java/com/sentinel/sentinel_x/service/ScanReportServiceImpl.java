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
import com.sentinel.sentinel_x.entity.Finding;
import com.sentinel.sentinel_x.entity.ScanReport;
import com.sentinel.sentinel_x.entity.ScanTask;
import com.sentinel.sentinel_x.mapper.FindingMapper;
import com.sentinel.sentinel_x.mapper.ScanReportMapper;
import com.sentinel.sentinel_x.mapper.ScanTaskMapper;
import com.sentinel.sentinel_x.service.ScanReportService;
import com.sentinel.sentinel_x.utils.HtmlPdfConverter;
import org.springframework.scheduling.concurrent.ThreadPoolTaskExecutor;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

@Service
public class ScanReportServiceImpl implements ScanReportService {

    /** 无自定义模板时的内置样式（与 PDF 渲染共用，保持打印/PDF 友好） */
    private static final String DEFAULT_CSS =
            "@page{size:A4;margin:1.8cm;}" +
            "body{font-family:'Microsoft YaHei','SimSun',sans-serif;color:#2c3e50;font-size:13px;margin:0;}" +
            "h2{font-size:22px;border-bottom:2px solid #2f6fb7;padding-bottom:8px;margin:0 0 12px;}" +
            "h3{font-size:16px;border-left:4px solid #2f6fb7;padding-left:8px;margin:16px 0 8px;}" +
            "h4{font-size:14px;margin:14px 0 6px;}" +
            "h5{font-size:13px;margin:12px 0 4px;}" +
            "table{border-collapse:collapse;width:100%;margin:10px 0;font-size:12px;}" +
            "th,td{border:1px solid #d7dde4;padding:6px 10px;text-align:left;word-break:break-all;}" +
            "th{background:#eef3f9;color:#2f6fb7;}" +
            ".info{margin:4px 0;line-height:1.8;}" +
            ".info strong{color:#34495e;}" +
            ".section{margin:18px 0;}" +
            "pre{background:#f5f7fa;border:1px solid #e3e8ee;padding:10px;white-space:pre-wrap;word-break:break-all;font-size:12px;}" +
            "hr{border:none;border-top:1px dashed #d7dde4;}" +
            ".tag{display:inline-block;background:#eef3f9;border:1px solid #d7dde4;border-radius:3px;padding:1px 6px;margin:0 3px;font-size:12px;}" +
            ".lv-high{color:#e74c3c;font-weight:bold;}" +
            ".lv-medium{color:#e67e22;font-weight:bold;}" +
            ".lv-low{color:#27ae60;}" +
            ".report-footer{margin-top:24px;color:#95a5a6;font-size:11px;text-align:center;}";

    private final ScanReportMapper scanReportMapper;
    private final ScanTaskMapper scanTaskMapper;
    private final ObjectMapper objectMapper;
    private final ReportTemplateService reportTemplateService;
    private final FindingMapper findingMapper;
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
                                 FindingMapper findingMapper) {
        this.scanReportMapper = scanReportMapper;
        this.scanTaskMapper = scanTaskMapper;
        this.objectMapper = objectMapper;
        this.reportTemplateService = reportTemplateService;
        this.findingMapper = findingMapper;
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

        // 3. 获取结果 JSON；AI 渗透任务可能只有 Finding 没有 result_json，
        //    此时仍允许出报告（只渲染 Finding 章节），避免“有发现却导不出报告”。
        String resultJson = task.getResultJson();
        if (resultJson == null || resultJson.isBlank()) {
            Long findingCount = findingMapper.selectCount(new QueryWrapper<Finding>()
                    .eq("task_id", taskId).eq("user_id", userId));
            if (findingCount == null || findingCount == 0) {
                throw new BusinessException(ErrorCode.PARAM_ERROR, "任务无结果，无法生成报告");
            }
            resultJson = null;
        }

        // 4. 构建 HTML 报告（套用默认报告模板的 CSS，无模板时使用内置样式）
        String css = reportTemplateService.getDefaultCss();
        String htmlContent = buildHtmlReport(task, resultJson, css != null ? css : DEFAULT_CSS);

        // 5. 保存报告
        ScanReport report = new ScanReport();
        report.setReportName("扫描报告-" + taskId + "-" + System.currentTimeMillis());
        report.setTaskId(taskId);
        report.setReportContent(htmlContent);
        report.setUserId(userId);
        report.setCreateTime(LocalDateTime.now());
        scanReportMapper.insert(report);
        return report.getId();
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
                sb.append("<p class='info'>该任务为 Agent 渗透任务，无原始扫描结果 JSON，以下为发现汇总。</p>");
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
                sb.append("<p style='color:red;'>报告解析失败: ").append(esc(e.getMessage())).append("</p>");
            }
        }
        appendFindingSections(sb, task);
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
            sb.append("<p style='color:#e67e22;'>自动链统计解析失败: ")
                    .append(esc(e.getMessage())).append("</p>");
        }
    }


    // ==================== CP-9.4：攻击链 / 修复建议 / 证据引用 ====================

    private void appendFindingSections(StringBuilder sb, ScanTask task) {
        try {
            List<Finding> findings = findingMapper.selectList(new QueryWrapper<Finding>()
                    .eq("task_id", task.getId())
                    .eq("user_id", task.getUserId())
                    .orderByDesc("confidence")
                    .last("LIMIT 50"));
            if (findings == null || findings.isEmpty()) {
                return;
            }
            appendAttackChains(sb, findings);
            appendRemediations(sb, findings);
            appendEvidenceRefs(sb, findings);
        } catch (Exception e) {
            sb.append("<p class='info'>Finding 关联章节跳过：").append(esc(e.getMessage())).append("</p>");
        }
    }

    private void appendAttackChains(StringBuilder sb, List<Finding> findings) {
        sb.append("<div class='section'><h3>攻击链</h3>");
        int idx = 1;
        boolean any = false;
        for (Finding f : findings) {
            Object chain = f.getAttackChain();
            if (chain == null) {
                continue;
            }
            any = true;
            sb.append("<h4>").append(idx++).append(". ").append(esc(f.getTitle())).append("</h4>");
            sb.append("<p class='info'><span class='tag'>").append(esc(f.getSeverity()))
                    .append("</span> <span class='tag'>").append(esc(f.getVulnType())).append("</span></p>");
            renderChain(sb, chain);
        }
        if (!any) {
            sb.append("<p class='info'>暂无攻击链数据</p>");
        }
        sb.append("</div>");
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

    private void appendRemediations(StringBuilder sb, List<Finding> findings) {
        Map<String, String> seen = new LinkedHashMap<>();
        for (Finding f : findings) {
            String fix = f.getFixSuggestion();
            if (fix == null || fix.isBlank()) {
                continue;
            }
            String key = (f.getVulnType() == null ? "" : f.getVulnType()) + "|" + (f.getTitle() == null ? "" : f.getTitle());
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

    private void appendEvidenceRefs(StringBuilder sb, List<Finding> findings) {
        List<Finding> withEvidence = new ArrayList<>();
        for (Finding f : findings) {
            if (f.getEvidenceIds() != null || (f.getPocCurl() != null && !f.getPocCurl().isBlank())) {
                withEvidence.add(f);
            }
        }
        if (withEvidence.isEmpty()) {
            return;
        }
        sb.append("<div class='section'><h3>证据引用</h3>");
        for (Finding f : withEvidence) {
            sb.append("<h4>").append(esc(f.getTitle())).append("</h4>");
            if (f.getLocationUrl() != null) {
                sb.append("<p class='info'><strong>位置：</strong>")
                        .append(esc(f.getLocationMethod())).append(" ").append(esc(f.getLocationUrl()));
                if (f.getLocationParam() != null) {
                    sb.append("（参数：").append(esc(f.getLocationParam())).append("）");
                }
                sb.append("</p>");
            }
            if (f.getEvidenceIds() != null) {
                String ev = String.valueOf(f.getEvidenceIds());
                if (ev.length() > 800) ev = ev.substring(0, 800) + "...";
                sb.append("<p class='info'><strong>证据 ID：</strong>").append(esc(ev)).append("</p>");
            }
            if (f.getPocCurl() != null && !f.getPocCurl().isBlank()) {
                String poc = f.getPocCurl();
                if (poc.length() > 600) poc = poc.substring(0, 600) + "...";
                sb.append("<pre>").append(esc(poc)).append("</pre>");
            }
        }
        sb.append("</div>");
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
