package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.task.ReportFinalizerService;
import com.sentinel.sentinel_x.task.TaskPocService;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

/**
 * P5 内部端点（契约 §2）：AI ExecutionRuntime 写报告 / claim / experiment / poc。
 *
 * <p>鉴权由 {@code InternalTokenFilter}（default-deny，{@code X-Internal-Token}）负责，
 * 这里不再重复校验。P5-05 的 confirmed finding 门禁也在这里生效：
 * internal 写 finding 的入口是 {@code POST /api/internal/v1/tasks/{id}/tree/finding}，
 * 它在 {@code TaskTreeService} 里走同一个 PoC 校验，AI 没有旁路。</p>
 */
@RestController
@RequestMapping("/api/internal/v1/tasks")
@RequiredArgsConstructor
public class InternalTaskP5Controller {

    private final ReportFinalizerService reportFinalizerService;
    private final TaskPocService taskPocService;

    /**
     * AI finalize：body {@code {kind, markdown, five_lens?, reason?}}，幂等。
     * 重复调用（markdown/kind 不变）返回同一 report_id，不递增版本。
     */
    @PostMapping("/{taskId}/report")
    public Result<Map<String, Object>> report(@PathVariable String taskId,
                                              @RequestBody(required = false) Map<String, Object> body) {
        Map<String, Object> safe = body == null ? Map.of() : body;
        String kind = safe.get("kind") == null ? null : String.valueOf(safe.get("kind"));
        String markdown = safe.get("markdown") == null ? null : String.valueOf(safe.get("markdown"));
        String reason = safe.get("reason") == null ? null : String.valueOf(safe.get("reason"));
        Map<String, Object> fiveLens = null;
        if (safe.get("five_lens") instanceof Map<?, ?> raw) {
            Map<String, Object> copy = new java.util.LinkedHashMap<>();
            raw.forEach((k, v) -> copy.put(String.valueOf(k), v));
            fiveLens = copy;
        }
        return Result.success(reportFinalizerService.finalizeFromAi(taskId, kind, markdown, fiveLens, reason));
    }

    @GetMapping("/{taskId}/claims")
    public Result<List<Map<String, Object>>> claims(@PathVariable String taskId) {
        return Result.success(taskPocService.listClaims(taskId));
    }

    @PostMapping("/{taskId}/claims")
    public Result<Map<String, Object>> claim(@PathVariable String taskId,
                                             @RequestBody(required = false) Map<String, Object> body) {
        return Result.success(taskPocService.upsertClaim(taskId, body == null ? Map.of() : body));
    }

    @GetMapping("/{taskId}/experiments")
    public Result<List<Map<String, Object>>> experiments(@PathVariable String taskId) {
        return Result.success(taskPocService.listExperiments(taskId));
    }

    @PostMapping("/{taskId}/experiments")
    public Result<Map<String, Object>> experiment(@PathVariable String taskId,
                                                  @RequestBody(required = false) Map<String, Object> body) {
        return Result.success(taskPocService.addExperiment(taskId, body == null ? Map.of() : body));
    }

    @GetMapping("/{taskId}/pocs")
    public Result<List<Map<String, Object>>> pocs(@PathVariable String taskId) {
        return Result.success(taskPocService.listPocs(taskId));
    }

    @PostMapping("/{taskId}/pocs")
    public Result<Map<String, Object>> poc(@PathVariable String taskId,
                                           @RequestBody(required = false) Map<String, Object> body) {
        return Result.success(taskPocService.addPoc(taskId, body == null ? Map.of() : body));
    }
}
