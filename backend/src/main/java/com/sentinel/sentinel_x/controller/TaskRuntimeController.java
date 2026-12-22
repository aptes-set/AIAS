package com.sentinel.sentinel_x.controller;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.common.Result;
import com.sentinel.sentinel_x.dto.TaskCreateRequest;
import com.sentinel.sentinel_x.dto.TaskAuthorizationUpdateRequest;
import com.sentinel.sentinel_x.dto.TaskEventPage;
import com.sentinel.sentinel_x.dto.TaskEventView;
import com.sentinel.sentinel_x.dto.TaskInterventionRequest;
import com.sentinel.sentinel_x.dto.TaskResumeRequest;
import com.sentinel.sentinel_x.dto.TaskStopRequest;
import com.sentinel.sentinel_x.dto.TaskView;
import com.sentinel.sentinel_x.service.UserAccountService;
import com.sentinel.sentinel_x.task.TaskRuntimeService;
import com.sentinel.sentinel_x.task.TaskMessageService;
import com.sentinel.sentinel_x.task.TaskState;
import jakarta.validation.Valid;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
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
public class TaskRuntimeController {

    private static final ObjectMapper JSON = new ObjectMapper().findAndRegisterModules();
    private static final MediaType SSE_UTF8 = MediaType.parseMediaType("text/event-stream;charset=UTF-8");
    private static final byte[] SSE_HEARTBEAT = ": heartbeat\n\n".getBytes(StandardCharsets.UTF_8);

    /** 单条 SSE 连接的最长寿命；到期后客户端按 Last-Event-ID/since 重连续传。 */
    @Value("${aias.task.stream.max-millis:60000}")
    private long streamMaxMillis = 60_000L;
    @Value("${aias.task.stream.poll-millis:500}")
    private long streamPollMillis = 500L;
    @Value("${aias.task.stream.heartbeat-millis:10000}")
    private long streamHeartbeatMillis = 10_000L;

    private final TaskRuntimeService taskRuntimeService;
    private final UserAccountService userAccountService;
    private final TaskMessageService taskMessageService;

    /** Compatibility constructor used by existing controller unit tests. */
    public TaskRuntimeController(TaskRuntimeService taskRuntimeService,
                                 UserAccountService userAccountService) {
        this(taskRuntimeService, userAccountService, null);
    }

    @Autowired
    public TaskRuntimeController(TaskRuntimeService taskRuntimeService,
                                 UserAccountService userAccountService,
                                 TaskMessageService taskMessageService) {
        this.taskRuntimeService = taskRuntimeService;
        this.userAccountService = userAccountService;
        this.taskMessageService = taskMessageService;
    }

    @PostMapping
    public Result<TaskView> create(@Valid @RequestBody TaskCreateRequest request) {
        return Result.success(taskRuntimeService.create(uid(), request));
    }

    @PutMapping("/{taskId}/authorization")
    public Result<TaskView> updateAuthorization(
            @PathVariable String taskId,
            @RequestBody TaskAuthorizationUpdateRequest request) {
        return Result.success(taskRuntimeService.updateAuthorization(uid(), taskId, request));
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
     * Durable task_event SSE bridge.
     *
     * <p>事件游标语义（由 TaskRuntimeServiceImpl.events 的 seq &gt;= since 定义）：query 参数
     * {@code since} 是下一条起始 seq；{@code Last-Event-ID} 是浏览器最后已收 seq，因此
     * 后端 cursor=lastEventId+1。两者同时存在取较大者，断线重连不重不漏。空闲时每约
     * 10s 写注释心跳并立即 flush；终态写出 done 帧后终止。连接寿命有界（默认 60s），
     * 到期由客户端带游标重连，避免断开客户端永久占用 servlet 线程。</p>
     */
    @GetMapping(value = "/{taskId}/events/stream", produces = MediaType.TEXT_EVENT_STREAM_VALUE)
    public ResponseEntity<StreamingResponseBody> stream(@PathVariable String taskId,
                                                        @RequestParam(defaultValue = "0") long since,
                                                        @RequestHeader(value = "Last-Event-ID", required = false) String lastEventId) {
        Long userId = uid();
        // Fail fast if the task is not owned by this user.
        taskRuntimeService.get(userId, taskId);
        final long initialCursor = resolveStreamCursor(since, lastEventId);

        StreamingResponseBody body = output -> {
            long cursor = initialCursor;
            long now = System.currentTimeMillis();
            long deadline = now + Math.max(1L, streamMaxMillis);
            long heartbeatMillis = Math.max(1L, streamHeartbeatMillis);
            long pollMillis = Math.max(1L, streamPollMillis);
            long nextHeartbeatAt = now + heartbeatMillis;
            // 立即写一条注释并 flush：让代理/浏览器尽快建立流，也验证连接可写。
            output.write(SSE_HEARTBEAT);
            output.flush();
            while (true) {
                long loopStartedAt = System.currentTimeMillis();
                if (loopStartedAt >= deadline) {
                    return;
                }
                TaskEventPage page = taskRuntimeService.events(userId, taskId, cursor);
                for (var event : page.getEvents()) {
                    writeEvent(output, event);
                }
                cursor = page.getNextSince();
                if (TaskState.from(page.getState()).terminal()) {
                    java.util.Map<String, Object> done = new java.util.LinkedHashMap<>();
                    done.put("type", "done");
                    done.put("state", page.getState());
                    output.write(("data: " + JSON.writeValueAsString(done) + "\n\n")
                            .getBytes(StandardCharsets.UTF_8));
                    output.flush();
                    return;
                }
                now = System.currentTimeMillis();
                if (!page.getEvents().isEmpty()) {
                    nextHeartbeatAt = now + heartbeatMillis;
                } else if (now >= nextHeartbeatAt) {
                    output.write(SSE_HEARTBEAT);
                    output.flush();
                    nextHeartbeatAt = now + heartbeatMillis;
                }
                long sleepMillis = Math.min(pollMillis,
                        Math.max(1L, Math.min(deadline - now, nextHeartbeatAt - now)));
                try {
                    Thread.sleep(sleepMillis);
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    return;
                }
            }
        };

        return ResponseEntity.ok()
                .contentType(SSE_UTF8)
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
        TaskResumeRequest effective = request == null ? new TaskResumeRequest() : request;
        Long userId = uid();
        TaskView view = taskRuntimeService.resume(userId, taskId, effective);
        if (taskMessageService != null) {
            String payload = effective.getPayload() == null ? "" : String.valueOf(effective.getPayload());
            String text = "继续任务（" + (effective.getType() == null ? "user" : effective.getType())
                    + "）" + (payload.isBlank() ? "" : "：" + payload);
            taskMessageService.postUser(userId, taskId, text);
        }
        return Result.success(view);
    }

    private void writeEvent(OutputStream output, com.sentinel.sentinel_x.dto.TaskEventView event)
            throws java.io.IOException {
        java.util.Map<String, Object> wire = new java.util.LinkedHashMap<>();
        wire.put("seq", event.getSeq());
        wire.put("type", event.getType());
        // payload 保持持久化的 JSON 字符串；Jackson 在 JSON 字符串内部转义换行/CR/引号，
        // 因此单行 data 始终是一帧，多行 payload 不会破坏 SSE 边界。
        wire.put("payload", event.getPayload());
        wire.put("createdAt", event.getCreatedAt() == null ? null : event.getCreatedAt().toString());
        String json = JSON.writeValueAsString(wire);
        String eventType = event.getType() == null ? "message"
                : event.getType().replace('\r', ' ').replace('\n', ' ');
        String frame = "id: " + event.getSeq()
                + "\nevent: " + eventType
                + "\ndata: " + json + "\n\n";
        output.write(frame.getBytes(StandardCharsets.UTF_8));
        output.flush();
    }

    /**
     * since=下一条起始 seq（inclusive lower bound）；Last-Event-ID=最后已收 seq，
     * 因此换算为 lastEventId+1。两者都给出时取两者中更靠后的游标，避免轮询已推进
     * 而 SSE 重连头较旧时重复回放。非法/负值头被忽略，不使整条流失败。
     */
    static long resolveStreamCursor(long since, String lastEventId) {
        long cursor = Math.max(0L, since);
        if (lastEventId != null && !lastEventId.isBlank()) {
            try {
                long last = Long.parseLong(lastEventId.trim());
                if (last >= 0L && last < Long.MAX_VALUE) {
                    cursor = Math.max(cursor, last + 1L);
                }
            } catch (NumberFormatException ignored) {
                // 容忍非数字头（代理/客户端异常），退回 since。
            }
        }
        return cursor;
    }

    private Long uid() {
        String username = SecurityContextHolder.getContext().getAuthentication().getName();
        return userAccountService.getUserIdByUsername(username);
    }
}
