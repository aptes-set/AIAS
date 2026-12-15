package com.sentinel.sentinel_x.controller;

import com.sentinel.sentinel_x.common.ContractException;
import com.sentinel.sentinel_x.mapper.TaskRecordMapper;
import com.sentinel.sentinel_x.mapper.TaskScopeRecordMapper;
import com.sentinel.sentinel_x.service.AssetGraphService;
import com.sentinel.sentinel_x.service.EngagementGate;
import com.sentinel.sentinel_x.task.TaskEventAppender;
import org.junit.jupiter.api.Test;

import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verifyNoInteractions;

/** W4: legacy backend asset_graph write endpoint is retired/read-only compatibility. */
class InternalAssetGraphDeprecatedTest {

    @Test
    void legacyPostIsGoneWith410AndNeverTouchesAssetGraphService() {
        AssetGraphService graphService = mock(AssetGraphService.class);
        TaskRecordMapper taskMapper = mock(TaskRecordMapper.class);
        TaskScopeRecordMapper scopeMapper = mock(TaskScopeRecordMapper.class);
        EngagementGate gate = mock(EngagementGate.class);
        TaskEventAppender eventAppender = mock(TaskEventAppender.class);
        InternalPivotController controller = new InternalPivotController(
                taskMapper, scopeMapper, graphService, gate, eventAppender);

        ContractException ex = assertThrows(ContractException.class,
                () -> controller.upsert("task-legacy", Map.of("host", "legacy.internal")));
        assertEquals(410, ex.getStatus());
        assertEquals("ASSET_GRAPH_WRITE_RETIRED", ex.getCode());
        verifyNoInteractions(graphService);
    }
}
