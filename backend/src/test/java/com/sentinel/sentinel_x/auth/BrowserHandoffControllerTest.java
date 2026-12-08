package com.sentinel.sentinel_x.auth;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.sentinel.sentinel_x.common.ErrorCode;
import com.sentinel.sentinel_x.common.GlobalExceptionHandler;
import com.sentinel.sentinel_x.controller.BrowserHandoffController;
import com.sentinel.sentinel_x.dto.TaskView;
import com.sentinel.sentinel_x.service.AuthLabSessionStore;
import com.sentinel.sentinel_x.service.BrowserHelperClient;
import com.sentinel.sentinel_x.service.UserAccountService;
import com.sentinel.sentinel_x.task.TaskRuntimeService;
import com.sentinel.sentinel_x.task.TaskTreeService;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * P2-07 浏览器交接：session_id 绑定任务、跨任务 403、A 窗口 / B noVNC 两种模式、
 * cookie_count &gt; 0 时补写 session 证据（每个会话只写一次，payload 无凭据）。
 *
 * BrowserHelperClient 用 Mockito 桩，不依赖宿主机 Playwright。
 */
class BrowserHandoffControllerTest {

    private static final String TASK_A = "task-a";
    private static final String TASK_B = "task-b";
    private static final String SESSION_ID = "s-1";
    private static final ObjectMapper MAPPER = new ObjectMapper();

    private final List<Map<String, Object>> evidenceCalls = new ArrayList<>();
    private final List<String> eventTypes = new ArrayList<>();
    private final List<Map<String, Object>> eventPayloads = new ArrayList<>();
    private AuthLabSessionStore sessionStore;
    private TaskRuntimeService runtimeService;
    private TaskTreeService treeService;
    private UserAccountService userService;
    private BrowserHelperClient helper;

    @BeforeEach
    void setUp() {
        SecurityContextHolder.getContext().setAuthentication(
                new UsernamePasswordAuthenticationToken("alice", "n/a", List.of()));
        evidenceCalls.clear();
        eventTypes.clear();
        eventPayloads.clear();
        sessionStore = new AuthLabSessionStore();

        runtimeService = mock(TaskRuntimeService.class);
        when(runtimeService.get(eq(1L), anyString()))
                .thenAnswer(invocation -> taskView(invocation.getArgument(1)));
        when(runtimeService.appendExternalEvent(anyString(), anyString(), any()))
                .thenAnswer(invocation -> {
                    eventTypes.add(invocation.getArgument(1));
                    eventPayloads.add(asMap(invocation.getArgument(2)));
                    return null;
                });

        TaskTreeService treeService = mock(TaskTreeService.class);
        when(treeService.addEvidence(anyString(), anyString(), anyString(), anyString(), any()))
                .thenAnswer(invocation -> {
                    Map<String, Object> call = new LinkedHashMap<>();
                    call.put("type", invocation.getArgument(1));
                    call.put("source", invocation.getArgument(2));
                    call.put("summary", invocation.getArgument(3));
                    call.put("payload", invocation.getArgument(4));
                    evidenceCalls.add(call);
                    return Map.of("id", "ev-1");
                });

        UserAccountService userService = mock(UserAccountService.class);
        when(userService.getUserIdByUsername("alice")).thenReturn(1L);

        helper = mock(BrowserHelperClient.class);
        ObjectNode opened = MAPPER.createObjectNode();
        opened.put("session_id", SESSION_ID);
        opened.put("mode", "window");
        when(helper.open(anyString(), anyString())).thenReturn(opened);

        ObjectNode statusNode = MAPPER.createObjectNode();
        statusNode.put("session_id", SESSION_ID);
        statusNode.put("cookie_count", 2);
        when(helper.status(anyString(), anyString())).thenReturn(statusNode);

        ObjectNode closed = MAPPER.createObjectNode();
        closed.put("session_id", SESSION_ID);
        closed.put("closed", true);
        when(helper.close(anyString(), anyString())).thenReturn(closed);

        this.treeService = treeService;
        this.userService = userService;
    }

    @AfterEach
    void tearDown() {
        SecurityContextHolder.clearContext();
    }

    @Test
    void openInWindowModeBindsSessionToTask() throws Exception {
        mvc("").perform(post("/api/v1/tasks/" + TASK_A + "/browser/open")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"url\":\"http://sx-lab-web:8080\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.mode").value("window"))
                .andExpect(jsonPath("$.data.session_id").value(SESSION_ID));
        assertTrue(sessionStore.browserSessionBelongsTo(SESSION_ID, TASK_A));
    }

    @Test
    void statusFromAnotherTaskIsForbidden() throws Exception {
        sessionStore.bindBrowserSession(TASK_A, SESSION_ID, "browser", "window");

        mvc("").perform(post("/api/v1/tasks/" + TASK_B + "/browser/status")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"session_id\":\"" + SESSION_ID + "\"}"))
                .andExpect(status().isForbidden())
                .andExpect(jsonPath("$.code").value(ErrorCode.NO_PERMISSION));
        verify(helper, never()).status(anyString(), anyString());
    }

    @Test
    void closeFromAnotherTaskIsForbidden() throws Exception {
        sessionStore.bindBrowserSession(TASK_A, SESSION_ID, "browser", "window");

        mvc("").perform(post("/api/v1/tasks/" + TASK_B + "/browser/close")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"session_id\":\"" + SESSION_ID + "\"}"))
                .andExpect(status().isForbidden())
                .andExpect(jsonPath("$.code").value(ErrorCode.NO_PERMISSION));
        verify(helper, never()).close(anyString(), anyString());
        assertTrue(sessionStore.browserSessionBelongsTo(SESSION_ID, TASK_A), "跨任务拒绝不能动别人的会话");
    }

    @Test
    void statusWritesSessionEvidenceExactlyOnce() throws Exception {
        sessionStore.bindBrowserSession(TASK_A, SESSION_ID, "lab-login", "window");
        String body = "{\"session_id\":\"" + SESSION_ID + "\"}";

        mvc("").perform(post("/api/v1/tasks/" + TASK_A + "/browser/status")
                        .contentType(MediaType.APPLICATION_JSON).content(body))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.cookie_count").value(2));
        mvc("").perform(post("/api/v1/tasks/" + TASK_A + "/browser/status")
                        .contentType(MediaType.APPLICATION_JSON).content(body))
                .andExpect(status().isOk());

        assertEquals(1, evidenceCalls.size(), "同一个浏览器会话只写一条证据");
        Map<String, Object> evidence = evidenceCalls.get(0);
        assertEquals("session", evidence.get("type"));
        assertEquals("browser:lab-login", evidence.get("source"));
        assertFalse(String.valueOf(evidence.get("summary")).toLowerCase().contains("password"));
        Map<String, Object> payload = asMap(evidence.get("payload"));
        assertEquals(2L, payload.get("cookie_count"));
        assertEquals("window", payload.get("mode"));

        assertEquals(1, eventTypes.stream().filter("browser_session"::equals).count());
    }

    @Test
    void noEvidenceWhenNoCookieYet() throws Exception {
        sessionStore.bindBrowserSession(TASK_A, SESSION_ID, "lab-login", "window");
        ObjectNode empty = MAPPER.createObjectNode();
        empty.put("session_id", SESSION_ID);
        empty.put("cookie_count", 0);
        when(helper.status(SESSION_ID, TASK_A)).thenReturn(empty);

        mvc("").perform(post("/api/v1/tasks/" + TASK_A + "/browser/status")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"session_id\":\"" + SESSION_ID + "\"}"))
                .andExpect(status().isOk());

        assertTrue(evidenceCalls.isEmpty());
        assertTrue(eventTypes.isEmpty());
    }

    @Test
    void novncModeReturnsUrlWithoutHelper() throws Exception {
        mvc("http://novnc.local:6080/vnc.html?autoconnect=1")
                .perform(post("/api/v1/tasks/" + TASK_A + "/browser/open")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"url\":\"http://sx-lab-web:8080\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.mode").value("novnc"))
                .andExpect(jsonPath("$.data.url").value("http://novnc.local:6080/vnc.html?autoconnect=1"))
                .andExpect(jsonPath("$.data.session_id").isNotEmpty());

        verify(helper, never()).open(anyString(), anyString());
    }

    @Test
    void helperCallsAlwaysCarryTaskId() throws Exception {
        sessionStore.bindBrowserSession(TASK_A, SESSION_ID, "lab-login", "window");
        String body = "{\"session_id\":\"" + SESSION_ID + "\"}";

        mvc("").perform(post("/api/v1/tasks/" + TASK_A + "/browser/status")
                        .contentType(MediaType.APPLICATION_JSON).content(body))
                .andExpect(status().isOk());
        mvc("").perform(post("/api/v1/tasks/" + TASK_A + "/browser/close")
                        .contentType(MediaType.APPLICATION_JSON).content(body))
                .andExpect(status().isOk());
        mvc("").perform(post("/api/v1/tasks/" + TASK_A + "/browser/open")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"url\":\"http://sx-lab-web:8080\"}"))
                .andExpect(status().isOk());

        // helper 契约：status/close/open 都必须带 task_id 做归属校验
        verify(helper).status(SESSION_ID, TASK_A);
        verify(helper).close(SESSION_ID, TASK_A);
        verify(helper).open("http://sx-lab-web:8080", TASK_A);
    }

    @Test
    void closeReleasesBinding() throws Exception {
        sessionStore.bindBrowserSession(TASK_A, SESSION_ID, "lab-login", "window");
        String body = "{\"session_id\":\"" + SESSION_ID + "\"}";

        mvc("").perform(post("/api/v1/tasks/" + TASK_A + "/browser/close")
                        .contentType(MediaType.APPLICATION_JSON).content(body))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.closed").value(true));
        verify(helper, times(1)).close(SESSION_ID, TASK_A);

        mvc("").perform(post("/api/v1/tasks/" + TASK_A + "/browser/status")
                        .contentType(MediaType.APPLICATION_JSON).content(body))
                .andExpect(status().isForbidden());
    }

    // ------------------------------------------------------------------

    private MockMvc mvc(String novncUrl) {
        BrowserHandoffController controller = new BrowserHandoffController(
                runtimeService, treeService, userService, helper, sessionStore);
        ReflectionTestUtils.setField(controller, "novncUrl", novncUrl);
        return MockMvcBuilders.standaloneSetup(controller)
                .setControllerAdvice(new GlobalExceptionHandler())
                .build();
    }

    private TaskView taskView(String taskId) {
        TaskView view = new TaskView();
        view.setTaskId(taskId);
        view.setState("waiting_login");
        return view;
    }

    private Map<String, Object> asMap(Object raw) {
        Map<String, Object> result = new LinkedHashMap<>();
        if (raw instanceof Map<?, ?> map) {
            map.forEach((key, value) -> result.put(String.valueOf(key), value));
        }
        return result;
    }
}
