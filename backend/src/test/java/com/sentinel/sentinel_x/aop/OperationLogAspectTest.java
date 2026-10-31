package com.sentinel.sentinel_x.aop;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;

/** P1 审计 task_id 解析：header > URI > query > 参数 JSON。 */
class OperationLogAspectTest {

    private final ObjectMapper mapper = new ObjectMapper();

    @Test
    void headerWins() throws Exception {
        JsonNode args = mapper.readTree("[{\"taskId\": 2}]");
        assertEquals(7L, OperationLogAspect.resolveTaskId(
                "/api/tasks/3", "7", "5", args));
    }

    @Test
    void extractsFromUriQueryAndArgs() throws Exception {
        assertEquals(3L, OperationLogAspect.resolveTaskId("/api/tasks/3", null, null, null));
        assertEquals(4L, OperationLogAspect.resolveTaskId("/api/scan-tasks/4", null, null, null));
        assertEquals(5L, OperationLogAspect.resolveTaskId("/api/anything", null, "5", null));
        assertEquals(6L, OperationLogAspect.resolveTaskId(
                "/api/anything", null, null, mapper.readTree("[{\"task_id\": 6}]")));
    }

    @Test
    void ignoresInvalidValues() throws Exception {
        assertNull(OperationLogAspect.resolveTaskId("/api/anything", "x", "-1", null));
        assertNull(OperationLogAspect.resolveTaskId("/api/anything", null, null,
                mapper.readTree("[{\"taskId\": \"abc\"}]")));
    }
}
