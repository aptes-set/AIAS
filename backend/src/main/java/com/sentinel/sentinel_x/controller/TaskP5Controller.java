package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.BusinessException;
import com.sentinel.sentinel_x.common.ContractException;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.entity.TaskReportRecord;
import com.sentinel.sentinel_x.service.UserAccountService;
import com.sentinel.sentinel_x.task.ReportFinalizerService;
import com.sentinel.sentinel_x.task.TaskPocService;
import com.sentinel.sentinel_x.task.TaskRuntimeService;
import com.sentinel.sentinel_x.service.ReportPdfRenderer;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.security.authentication.AnonymousAuthenticationToken;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.bind.annotation.*;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * P5 公开端点（契约 §2）：报告定稿 / PDF / claims / experiments / pocs / replay。
 *
 * <p>与既有 {@link TaskRuntimeController} 同前缀但方法路径不同（GET /report 仍在
 * TaskRuntimeController，这里只加 POST /report、GET /report/pdf 与三类子资源）。
 * 鉴权 = JWT + 归属；他人任务一律 **HTTP 404**（不是 200 + 40401，
 * 这是 P5 契约与历史 TaskRuntime 端点的一个刻意差异）。</p>
 */
@RestController
@RequestMapping("/api/v1/tasks")
@RequiredArgsConstructor
public class TaskP5Controller {

    private final TaskRuntimeService taskRuntimeService;
    private final ReportFinalizerService reportFinalizerService;
    private final TaskPocService taskPocService;
    private final ReportPdfRenderer reportPdfRenderer;
    private final UserAccountService userAccountService;

    // ------------------------------------------------------------------ report

    /**
     * 手动出报告，任何状态可用。body {@code {reason?, regenerate?}}。
     * 无报告 → 生成；有报告 + regenerate=true → 用当前数据重写（report_id 不变）。
     */
    @PostMapping("/{taskId}/report")
    public Result<Map<String, Object>> finalize(@PathVariable String taskId,
                                                @RequestBody(required = false) Map<String, Object> body) {
        requireOwned(taskId);
        String reason = body == null || body.get("reason") == null
                ? "manual" : String.valueOf(body.get("reason"));
        boolean regenerate = body != null && asBool(body.get("regenerate"));
        return Result.success(reportFinalizerService.finalizeForUser(taskId, reason, regenerate));
    }

    /**
     * PDF：鉴权 + 归属 → 取报告 markdown → AI 渲染；AI 不可用时降级本地渲染（N-14）。
     *
     * <p>响应头 {@code X-Aias-Pdf-Mode: native|degraded} 标明走了哪条路；
     * 两条路都拿不到 PDF 时才 503 {@code PDF_UNAVAILABLE}，不返回空文件。</p>
     */
    @GetMapping("/{taskId}/report/pdf")
    public ResponseEntity<byte[]> pdf(@PathVariable String taskId) {
        requireOwned(taskId);
        TaskReportRecord report = reportFinalizerService.findReport(taskId);
        if (report == null) {
            throw new ContractException(404, "REPORT_NOT_FOUND",
                    "报告尚未生成，先 POST /api/v1/tasks/{id}/report", Map.of("task_id", taskId));
        }
        String title = "渗透测试报告";
        ReportPdfRenderer.RenderedPdf rendered =
                reportPdfRenderer.render(taskId, title, report.getContent());
        return ResponseEntity.ok()
                .contentType(MediaType.APPLICATION_PDF)
                .header(HttpHeaders.CONTENT_DISPOSITION,
                        "attachment; filename=\"report-" + taskId + ".pdf\"")
                .header("X-Aias-Pdf-Mode", rendered.degraded() ? "degraded" : "native")
                .contentLength(rendered.bytes().length)
                .body(rendered.bytes());
    }

    // ------------------------------------------------------------------ claims

    @GetMapping("/{taskId}/claims")
    public Result<List<Map<String, Object>>> claims(@PathVariable String taskId) {
        requireOwned(taskId);
        return Result.success(taskPocService.listClaims(taskId));
    }

    @PostMapping("/{taskId}/claims")
    public Result<Map<String, Object>> claim(@PathVariable String taskId,
                                             @RequestBody(required = false) Map<String, Object> body) {
        requireOwned(taskId);
        return Result.success(taskPocService.upsertClaim(taskId, body == null ? Map.of() : body));
    }

    // ------------------------------------------------------------------ experiments

    @GetMapping("/{taskId}/experiments")
    public Result<List<Map<String, Object>>> experiments(@PathVariable String taskId) {
        requireOwned(taskId);
        return Result.success(taskPocService.listExperiments(taskId));
    }

    @PostMapping("/{taskId}/experiments")
    public Result<Map<String, Object>> experiment(@PathVariable String taskId,
                                                  @RequestBody(required = false) Map<String, Object> body) {
        requireOwned(taskId);
        return Result.success(taskPocService.addExperiment(taskId, body == null ? Map.of() : body));
    }

    // ------------------------------------------------------------------ pocs

    @GetMapping("/{taskId}/pocs")
    public Result<List<Map<String, Object>>> pocs(@PathVariable String taskId) {
        requireOwned(taskId);
        return Result.success(taskPocService.listPocs(taskId));
    }

    @PostMapping("/{taskId}/pocs")
    public Result<Map<String, Object>> poc(@PathVariable String taskId,
                                           @RequestBody(required = false) Map<String, Object> body) {
        requireOwned(taskId);
        return Result.success(taskPocService.addPoc(taskId, body == null ? Map.of() : body));
    }

    /** 按 request_raw 真发一次请求；目标 host 不在 task_scope 允许列表 → 409 SCOPE_DENIED。 */
    @PostMapping("/{taskId}/pocs/{pocId}/replay")
    public Result<Map<String, Object>> replay(@PathVariable String taskId,
                                              @PathVariable String pocId) {
        requireOwned(taskId);
        return Result.success(taskPocService.replay(taskId, pocId));
    }

    // ------------------------------------------------------------------ auth

    /** JWT + 归属：他人任务 / 不存在统一 404，未登录 401。 */
    private void requireOwned(String taskId) {
        Long userId = uid();
        try {
            taskRuntimeService.get(userId, taskId);
        } catch (BusinessException e) {
            throw ContractException.notFound(taskId);
        }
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

    private boolean asBool(Object value) {
        if (value instanceof Boolean bool) {
            return bool;
        }
        if (value == null) {
            return false;
        }
        String text = String.valueOf(value).trim().toLowerCase();
        return "1".equals(text) || "true".equals(text) || "yes".equals(text);
    }

    @SuppressWarnings("unused")
    private Map<String, Object> empty() {
        return new LinkedHashMap<>();
    }
}
