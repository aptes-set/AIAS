package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.ContractException;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.TaskReportFeedItem;
import com.sentinel.sentinel_x.entity.TaskReportRecord;
import com.sentinel.sentinel_x.mapper.TaskReportRecordMapper;
import com.sentinel.sentinel_x.service.ReportPdfRenderer;
import com.sentinel.sentinel_x.service.UserAccountService;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.security.authentication.AnonymousAuthenticationToken;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.bind.annotation.*;

import java.nio.charset.StandardCharsets;
import java.time.LocalDateTime;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * B1：AI 任务报告（task_report）的公开列表与内容接口。
 *
 * <p>为什么单独一层：{@code task_report} 原来只有"按 taskId 单取"
 * （{@code GET /api/v1/tasks/{taskId}/report}），前端做不出分页列表，报告页只能展示
 * 扫描报告（scan_report）。这里补 <b>列表 + 内容 + 下载 + PDF</b> 四个入口，
 * 与扫描报告并列成"两个 tab"。</p>
 *
 * <p>鉴权：JWT + 归属。列表按 {@code t.user_id = 当前用户} 过滤，跨用户返回空 items
 * （**不返回 403**，避免用状态码枚举他人报告）；单份报告不属于当前用户 → 404。</p>
 *
 * <p>红线：不建视图、不加表/列、不合并 scan_report 与 task_report。</p>
 */
@Slf4j
@RestController
@RequestMapping("/api/v1/task-reports")
@RequiredArgsConstructor
public class TaskReportListController {

    private static final int MAX_PAGE_SIZE = 100;
    private static final int DEFAULT_PAGE_SIZE = 20;
    private static final MediaType TEXT_MARKDOWN =
            new MediaType("text", "markdown", StandardCharsets.UTF_8);

    private final TaskReportRecordMapper taskReportMapper;
    private final UserAccountService userAccountService;
    private final ReportPdfRenderer reportPdfRenderer;

    /** 分页列表：{@code {items,total,page,size}}，按 created_at 倒序。 */
    @GetMapping
    public Result<Map<String, Object>> list(@RequestParam(defaultValue = "1") int page,
                                            @RequestParam(defaultValue = "20") int size,
                                            @RequestParam(required = false) String keyword) {
        Long userId = uid();
        int safePage = Math.max(1, page);
        int safeSize = size <= 0 ? DEFAULT_PAGE_SIZE : Math.min(size, MAX_PAGE_SIZE);
        String trimmed = keyword == null ? null : keyword.trim();
        String safeKeyword = trimmed == null || trimmed.isEmpty() ? null : trimmed;

        long total = taskReportMapper.countFeed(userId, safeKeyword);
        List<TaskReportFeedItem> items = total == 0
                ? List.of()
                : taskReportMapper.selectFeed(userId, safeKeyword,
                        (safePage - 1) * safeSize, safeSize);
        List<TaskReportFeedItem> out = new ArrayList<>(items);
        for (TaskReportFeedItem item : out) {
            item.setTitle(title(item));
        }

        Map<String, Object> data = new LinkedHashMap<>();
        data.put("items", out);
        data.put("total", total);
        data.put("page", safePage);
        data.put("size", safeSize);
        return Result.success(data);
    }

    /** markdown 正文（前端复用 TaskReportPanel 的 DOMPurify 渲染，不写第二套）。 */
    @GetMapping("/{reportId}/content")
    public ResponseEntity<String> content(@PathVariable String reportId) {
        TaskReportRecord report = requireOwnedReport(reportId);
        return ResponseEntity.ok()
                .contentType(TEXT_MARKDOWN)
                .body(report.getContent() == null ? "" : report.getContent());
    }

    /** 下载 markdown 文件。 */
    @GetMapping("/{reportId}/download")
    public ResponseEntity<byte[]> download(@PathVariable String reportId) {
        TaskReportRecord report = requireOwnedReport(reportId);
        byte[] body = (report.getContent() == null ? "" : report.getContent())
                .getBytes(StandardCharsets.UTF_8);
        return ResponseEntity.ok()
                .contentType(TEXT_MARKDOWN)
                .header(HttpHeaders.CONTENT_DISPOSITION,
                        "attachment; filename=\"" + safeFileName(report) + ".md\"")
                .contentLength(body.length)
                .body(body);
    }

    /**
     * PDF：AI 渲染优先，AI 不可用时降级到后端本地渲染（N-14）。
     * 响应头 {@code X-Aias-Pdf-Mode: degraded|native} 供前端/验收判断走了哪条路。
     */
    @GetMapping("/{reportId}/pdf")
    public ResponseEntity<byte[]> pdf(@PathVariable String reportId) {
        TaskReportRecord report = requireOwnedReport(reportId);
        ReportPdfRenderer.RenderedPdf rendered = reportPdfRenderer.render(
                report.getTaskId(), "渗透测试报告", report.getContent());
        return ResponseEntity.ok()
                .contentType(MediaType.APPLICATION_PDF)
                .header(HttpHeaders.CONTENT_DISPOSITION,
                        "attachment; filename=\"" + safeFileName(report) + ".pdf\"")
                .header("X-Aias-Pdf-Mode", rendered.degraded() ? "degraded" : "native")
                .contentLength(rendered.bytes().length)
                .body(rendered.bytes());
    }

    // ------------------------------------------------------------------ 内部

    private TaskReportRecord requireOwnedReport(String reportId) {
        Long userId = uid();
        TaskReportRecord report = reportId == null || reportId.isBlank()
                ? null : taskReportMapper.selectOwned(reportId, userId);
        if (report == null) {
            throw new ContractException(404, "REPORT_NOT_FOUND", "报告不存在或不属于当前用户",
                    Map.of("report_id", reportId == null ? "" : reportId));
        }
        return report;
    }

    private String title(TaskReportFeedItem item) {
        String kind = item.getKind() == null || item.getKind().isBlank() ? "AI 任务报告" : item.getKind();
        if (item.getTargetUrl() == null || item.getTargetUrl().isBlank()) {
            return kind;
        }
        return kind + " · " + item.getTargetUrl();
    }

    private String safeFileName(TaskReportRecord report) {
        String taskId = report.getTaskId() == null ? "task" : report.getTaskId();
        LocalDateTime at = report.getCreatedAt();
        return "ai-report-" + taskId + (at == null ? "" : "-" + at.toLocalDate());
    }

    private Long uid() {
        Authentication authentication = SecurityContextHolder.getContext().getAuthentication();
        if (authentication == null || authentication instanceof AnonymousAuthenticationToken
                || !authentication.isAuthenticated()) {
            throw ContractException.unauthorized();
        }
        Long userId = userAccountService.getUserIdByUsername(authentication.getName());
        if (userId == null || userId <= 0) {
            throw ContractException.unauthorized();
        }
        return userId;
    }
}
