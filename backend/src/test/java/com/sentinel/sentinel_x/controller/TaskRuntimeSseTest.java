package com.sentinel.sentinel_x.controller;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.sentinel.sentinel_x.dto.TaskEventPage;
import com.sentinel.sentinel_x.dto.TaskEventView;
import com.sentinel.sentinel_x.dto.TaskView;
import com.sentinel.sentinel_x.service.UserAccountService;
import com.sentinel.sentinel_x.task.TaskRuntimeService;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.web.servlet.mvc.method.annotation.StreamingResponseBody;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.time.LocalDateTime;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.*;

/**
 * Real streaming-body protocol tests for the task SSE endpoint: UTF-8 headers,
 * Last-Event-ID/since cursor, comment heartbeat + flush, multiline JSON escaping,
 * and terminal done frame.
 */
class TaskRuntimeSseTest {

    private static final ObjectMapper JSON = new ObjectMapper().findAndRegisterModules();

    private TaskRuntimeService runtimeService;
    private TaskRuntimeController controller;

    @BeforeEach
    void setUp() {
        runtimeService = mock(TaskRuntimeService.class);
        UserAccountService userAccountService = mock(UserAccountService.class);
        when(userAccountService.getUserIdByUsername("admin")).thenReturn(1L);
        when(runtimeService.get(1L, "task-1")).thenReturn(new TaskView());
        when(runtimeService.get(1L, "task-2")).thenReturn(new TaskView());
        controller = new TaskRuntimeController(runtimeService, userAccountService);
        SecurityContextHolder.getContext()
                .setAuthentication(new UsernamePasswordAuthenticationToken("admin", "N/A"));
    }

    @AfterEach
    void tearDown() {
        SecurityContextHolder.clearContext();
    }

    private static TaskEventPage page(String state, List<TaskEventView> events, long nextSince) {
        TaskEventPage page = new TaskEventPage();
        page.setEvents(events);
        page.setNextSince(nextSince);
        page.setState(state);
        return page;
    }

    private static TaskEventView event(long seq, String type, String payload) {
        TaskEventView event = new TaskEventView();
        event.setSeq(seq);
        event.setType(type);
        event.setPayload(payload);
        event.setCreatedAt(LocalDateTime.of(2026, 12, 15, 20, 0, (int) (seq % 60)));
        return event;
    }

    private static final class TrackingOutputStream extends ByteArrayOutputStream {
        private int flushCount;

        @Override
        public void flush() throws IOException {
            flushCount++;
            super.flush();
        }

        String text() {
            return new String(toByteArray(), java.nio.charset.StandardCharsets.UTF_8);
        }
    }

    @Test
    void streamHeadersAreUtf8NoBufferAndTerminalTaskEndsWithFlushedDoneFrame() throws Exception {
        when(runtimeService.events(1L, "task-1", 0L))
                .thenReturn(page("stopped", List.of(), 0L));

        ResponseEntity<StreamingResponseBody> response = controller.stream("task-1", 0L, null);

        MediaType contentType = response.getHeaders().getContentType();
        assertNotNull(contentType);
        assertEquals("text/event-stream", contentType.getType() + "/" + contentType.getSubtype());
        assertEquals(java.nio.charset.StandardCharsets.UTF_8, contentType.getCharset());
        assertEquals("no-cache, no-transform", response.getHeaders().getFirst("Cache-Control"));
        assertEquals("no", response.getHeaders().getFirst("X-Accel-Buffering"));

        TrackingOutputStream out = new TrackingOutputStream();
        response.getBody().writeTo(out);
        String body = out.text();
        assertTrue(out.flushCount >= 2, "heartbeat, event and done writes must flush immediately");
        assertTrue(body.startsWith(": heartbeat\n\n"), "initial comment heartbeat should flush at stream start");
        assertTrue(body.contains("data: {\"type\":\"done\",\"state\":\"stopped\"}\n\n"), body);
        assertTrue(body.endsWith("\n\n"), "each SSE frame ends with a blank line");
        verify(runtimeService, times(1)).events(1L, "task-1", 0L);
    }

    @Test
    void multilinePayloadAndSpecialCharactersStayInsideOneJsonDataLine() throws Exception {
        String payload = "第一行\n第二行\r\n\"quoted\" \\ path\temoji 😀 结束";
        when(runtimeService.events(1L, "task-1", 0L))
                .thenReturn(page("stopped", List.of(event(5L, "action", payload)), 6L));

        TrackingOutputStream out = new TrackingOutputStream();
        controller.stream("task-1", 0L, null).getBody().writeTo(out);
        String body = out.text();

        String eventFrame = null;
        for (String frame : body.split("\n\n")) {
            if (frame.startsWith("id: 5\n")) {
                eventFrame = frame;
            }
        }
        assertNotNull(eventFrame, "real event frame missing from: " + body);
        String[] lines = eventFrame.split("\n", -1);
        assertEquals("id: 5", lines[0]);
        assertEquals("event: action", lines[1]);
        assertEquals(3, lines.length, "payload newlines must be JSON-escaped, not raw SSE line breaks");
        assertTrue(lines[2].startsWith("data: "), lines[2]);
        @SuppressWarnings("unchecked")
        Map<String, Object> wire = JSON.readValue(lines[2].substring("data: ".length()), Map.class);
        assertEquals(payload, wire.get("payload"), "payload stays a JSON string and round-trips exactly");
        assertEquals("action", wire.get("type"));
        assertEquals(5, ((Number) wire.get("seq")).intValue());
        assertTrue(String.valueOf(wire.get("createdAt")).startsWith("2026-12-15T20:00:05"));
        assertTrue(body.contains("第一行") && body.contains("emoji 😀"),
                "UTF-8 Chinese/emoji must be written as valid UTF-8, not mojibake");
        assertTrue(body.contains("data: {\"type\":\"done\",\"state\":\"stopped\"}\n\n"));
    }

    @Test
    void lastEventIdIsLastReceivedSeqAndSinceIsNextStartCursor() throws Exception {
        assertEquals(0L, TaskRuntimeController.resolveStreamCursor(0L, null));
        assertEquals(4L, TaskRuntimeController.resolveStreamCursor(4L, null));
        assertEquals(6L, TaskRuntimeController.resolveStreamCursor(0L, "5"));
        assertEquals(6L, TaskRuntimeController.resolveStreamCursor(5L, " 5 "));
        assertEquals(10L, TaskRuntimeController.resolveStreamCursor(10L, "5"),
                "stale reconnect header must not replay events already passed by since");
        assertEquals(0L, TaskRuntimeController.resolveStreamCursor(0L, "not-a-number"));
        assertEquals(0L, TaskRuntimeController.resolveStreamCursor(0L, "-1"));
        assertEquals(0L, TaskRuntimeController.resolveStreamCursor(-8L, null));

        when(runtimeService.events(1L, "task-1", 6L))
                .thenReturn(page("stopped", List.of(event(6L, "message", "{\"content\":\"x\"}")), 7L));
        TrackingOutputStream withHeader = new TrackingOutputStream();
        controller.stream("task-1", 0L, "5").getBody().writeTo(withHeader);
        verify(runtimeService).events(1L, "task-1", 6L);
        assertTrue(withHeader.text().contains("id: 6\n"));

        when(runtimeService.events(1L, "task-2", 4L))
                .thenReturn(page("stopped", List.of(), 4L));
        TrackingOutputStream withoutHeader = new TrackingOutputStream();
        controller.stream("task-2", 4L, null).getBody().writeTo(withoutHeader);
        verify(runtimeService).events(1L, "task-2", 4L);
        assertTrue(withoutHeader.text().contains("\"type\":\"done\""));
    }

    @Test
    void idleNonTerminalStreamEmitsPeriodicCommentHeartbeatsAndFlushesUntilBoundedExit() throws Exception {
        ReflectionTestUtils.setField(controller, "streamHeartbeatMillis", 25L);
        ReflectionTestUtils.setField(controller, "streamPollMillis", 5L);
        ReflectionTestUtils.setField(controller, "streamMaxMillis", 95L);
        when(runtimeService.events(eq(1L), eq("task-1"), anyLong())).thenAnswer(invocation -> {
            long cursor = invocation.getArgument(2);
            return page("running", List.of(), cursor);
        });

        TrackingOutputStream out = new TrackingOutputStream();
        long started = System.currentTimeMillis();
        controller.stream("task-1", 0L, null).getBody().writeTo(out);
        long elapsed = System.currentTimeMillis() - started;
        String body = out.text();

        int heartbeats = body.split(": heartbeat\n\n", -1).length - 1;
        assertTrue(heartbeats >= 2, "expected initial + periodic idle heartbeats, got " + heartbeats + " in: " + body);
        assertTrue(out.flushCount >= heartbeats, "every heartbeat must be flushed immediately");
        assertTrue(elapsed >= 60 && elapsed < 3000, "bounded stream lifetime should elapse, took " + elapsed + "ms");
        assertFalse(body.contains("\"type\":\"done\""), "non-terminal stream must not emit a fake done frame");
        verify(runtimeService, atLeast(2)).events(1L, "task-1", 0L);
    }
}
