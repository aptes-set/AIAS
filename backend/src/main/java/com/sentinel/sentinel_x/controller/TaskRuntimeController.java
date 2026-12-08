package com.sentinel.sentinel_x.controller;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.TaskCreateRequest;
import com.sentinel.sentinel_x.dto.TaskEventPage;
import com.sentinel.sentinel_x.dto.TaskEventView;
import com.sentinel.sentinel_x.dto.TaskInterventionRequest;
import com.sentinel.sentinel_x.dto.TaskResumeRequest;
import com.sentinel.sentinel_x.dto.TaskStopRequest;
import com.sentinel.sentinel_x.dto.TaskView;
import com.sentinel.sentinel_x.service.UserAccountService;
import com.sentinel.sentinel_x.task.TaskRuntimeService;
import com.sentinel.sentinel_x.task.TaskState;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.servlet.mvc.method.annotation.StreamingResponseBody;

import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;

/**
 * AIAS 8.0 public task API. This replaces the old /api/ai/pentest and
 * /api/ai/orchestrator control surfaces at the P10 cutover.
 */
@RestController
@RequestMapping("/api/v1/tasks")
@RequiredArgsConstructor
public class TaskRuntimeController {

    private static final ObjectMapper JSON = new ObjectMapper().findAndRegisterModules();
    private static final long STREAM_MAX_MILLIS = 60_000L;
    private static final long STREAM_POLL_MILLIS = 500L;

    private final TaskRuntimeService taskRuntimeService;
    private final UserAccountService userAccountService;

    @PostMapping
    public Result<TaskView> create(@Valid @RequestBody TaskCreateRequest request) {
        return Result.success(taskRuntimeService.create(uid(), request));
    }

    /**
     * P2-11 分页列表：{@code page} 从 1 开始，{@code size} 默认 20、上限 100。
     * 返回 {@code {items,total,page,size}}，items 内仍是 TaskView。
     */
    @GetMapping
    public Result<Map<String, Object>> list(@RequestParam(defaultValue = "1") int page,
                                            @RequestParam(defaultValue = "20") int size) {
        return Result.success(taskRuntimeService.listPaged(uid(), page, size));
    }

    @GetMapping("/{taskId}")
    public Result<TaskView> get(@PathVariable String taskId) {
        return Result.success(taskRuntimeService.get(uid(), taskId));
    }

    @GetMapping("/{taskId}/events")
    public Result<TaskEventPage> events(@PathVariable String taskId,
                                        @RequestParam(defaultValue = "0") long since) {
        return Result.success(taskRuntimeService.events(uid(), taskId, since));
    }

    @GetMapping("/{taskId}/report")
    public Result<com.sentinel.sentinel_x.dto.TaskReportView> report(@PathVariable String taskId) {
        return Result.success(taskRuntimeService.report(uid(), taskId));
    }

    @GetMapping("/{taskId}/timeline")
    public Result<List<java.util.Map<String, Object>>> timeline(@PathVariable String taskId) {
        return Result.success(taskRuntimeService.timeline(uid(), taskId));
    }

    @PostMapping("/{taskId}/interventions")
    public Result<TaskEventView> intervention(@PathVariable String taskId,
                                              @RequestBody(required = false) TaskInterventionRequest request) {
        TaskInterventionRequest body = request == null ? new TaskInterventionRequest() : request;
        return Result.success(taskRuntimeService.intervene(
                uid(), taskId, body.getAction(), body.getMessage()));
    }

    /**
     * Minimal SSE bridge over the durable task_event table. It is intentionally
     * bounded (60s) so a disconnected client cannot hold a servlet thread forever.
     */
    @GetMapping(value = "/{taskId}/events/stream", produces = MediaType.TEXT_EVENT_STREAM_VALUE)
    public ResponseEntity<StreamingResponseBody> stream(@PathVariable String taskId,
                                                        @RequestParam(defaultValue = "0") long since,
                                                        @RequestHeader(value = "Last-Event-ID", required = false) Long lastEventId) {
        Long userId = uid();
        // Fail fast if the task is not owned by this user.
        taskRuntimeService.get(userId, taskId);

        StreamingResponseBody body = output -> {
            long cursor = Math.max(0, lastEventId == null ? since : lastEventId + 1);
            long deadline = System.currentTimeMillis() + STREAM_MAX_MILLIS;
            while (System.currentTimeMillis() < deadline) {
                TaskEventPage page = taskRuntimeService.events(userId, taskId, cursor);
                for (var event : page.getEvents()) {
                    writeEvent(output, event);
                }
                cursor = page.getNextSince();
                if (TaskState.from(page.getState()).terminal()) {
                    output.write(("data: {\"type\":\"done\",\"state\":\""
                            + page.getState() + "\"}\n\n").getBytes(StandardCharsets.UTF_8));
                    output.flush();
                    return;
                }
                try {
                    Thread.sleep(STREAM_POLL_MILLIS);
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    return;
                }
            }
        };

        return ResponseEntity.ok()
                .contentType(MediaType.TEXT_EVENT_STREAM)
                .header("Cache-Control", "no-cache, no-transform")
                .header("X-Accel-Buffering", "no")
                .body(body);
    }

    @PostMapping("/{taskId}/stop")
    public Result<TaskView> stop(@PathVariable String taskId,
                                 @RequestBody(required = false) TaskStopRequest request) {
        String reason = request == null ? "user requested" : request.getReason();
        return Result.success(taskRuntimeService.stop(uid(), taskId, reason));
    }

    @PostMapping("/{taskId}/resume")
    public Result<TaskView> resume(@PathVariable String taskId,
                                   @RequestBody(required = false) TaskResumeRequest request) {
        return Result.success(taskRuntimeService.resume(uid(), taskId,
                request == null ? new TaskResumeRequest() : request));
    }

    private void writeEvent(OutputStream output, com.sentinel.sentinel_x.dto.TaskEventView event)
            throws java.io.IOException {
        java.util.Map<String, Object> wire = new java.util.LinkedHashMap<>();
        wire.put("seq", event.getSeq());
        wire.put("type", event.getType());
        wire.put("payload", event.getPayload());
        wire.put("createdAt", event.getCreatedAt() == null ? null : event.getCreatedAt().toString());
        String json = JSON.writeValueAsString(wire);
        output.write(("id: " + event.getSeq() + "\nevent: " + event.getType() + "\ndata: " + json + "\n\n")
                .getBytes(StandardCharsets.UTF_8));
        output.flush();
    }

    private Long uid() {
        String username = SecurityContextHolder.getContext().getAuthentication().getName();
        return userAccountService.getUserIdByUsername(username);
    }
}
