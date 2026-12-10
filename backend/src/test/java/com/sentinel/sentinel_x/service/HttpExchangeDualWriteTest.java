package com.sentinel.sentinel_x.service;

import com.sentinel.sentinel_x.dto.HttpExchangeDTO;
import com.sentinel.sentinel_x.entity.HttpExchange;
import com.sentinel.sentinel_x.mapper.HttpExchangeMapper;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.test.util.ReflectionTestUtils;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/**
 * Phase 5.4（B5）：http_exchange 的写目标与读切开关。
 *
 * <p>写目标三态：v1（默认，产品行为不变）/ both（迁移窗口双写）/ v2（切读之后旧表已只读）。
 * 读开关：HTTP_EXCHANGE_READ_V2=1 时读 v2，miss 回落 v1。</p>
 *
 * <p>五条断言：默认只写 v1；双写两表都写且同 id；只写 v2 时不再碰 v1 且主键能回填；
 * 读切优先 v2 且 miss 回落；双写旁路失败不拖垮主写。</p>
 */
class HttpExchangeDualWriteTest {

    private HttpExchangeServiceImpl service(HttpExchangeMapper mapper, String writeTarget,
                                            String dualWrite, String readV2) {
        HttpExchangeServiceImpl impl = new HttpExchangeServiceImpl(mapper);
        ReflectionTestUtils.setField(impl, "writeTarget", writeTarget);
        ReflectionTestUtils.setField(impl, "dualWriteFlag", dualWrite);
        ReflectionTestUtils.setField(impl, "readV2Flag", readV2);
        return impl;
    }

    private HttpExchangeDTO dto() {
        HttpExchangeDTO dto = new HttpExchangeDTO();
        dto.setTaskId(7L);
        dto.setUrl("https://app.example/api/users/1");
        dto.setMethod("GET");
        dto.setResponseStatus(403);
        dto.setResponseBody("{\"error\":\"forbidden\"}");
        return dto;
    }

    private void stubAutoId(HttpExchangeMapper mapper) {
        when(mapper.insert(any(HttpExchange.class))).thenAnswer(inv -> {
            HttpExchange e = inv.getArgument(0);
            e.setId(42L);          // 模拟自增主键回填
            return 1;
        });
    }

    @Test
    @DisplayName("默认（write target=v1）：只写 v1，产品行为不变")
    void defaultWritesOnlyV1() {
        HttpExchangeMapper mapper = mock(HttpExchangeMapper.class);
        stubAutoId(mapper);
        Long id = service(mapper, "v1", "0", "0").save(dto());

        assertEquals(42L, id);
        verify(mapper, times(1)).insert(any(HttpExchange.class));
        verify(mapper, never()).insertV2(any(HttpExchange.class));
        verify(mapper, never()).insertV2WithId(any(HttpExchange.class));
    }

    @Test
    @DisplayName("双写（write target=both）：v1 与 v2 都写，且 v2 沿用同一个主键")
    void bothWritesTwoTablesWithSameId() {
        HttpExchangeMapper mapper = mock(HttpExchangeMapper.class);
        stubAutoId(mapper);
        when(mapper.insertV2WithId(any(HttpExchange.class))).thenReturn(1);

        service(mapper, "both", "0", "0").save(dto());

        ArgumentCaptor<HttpExchange> v1 = ArgumentCaptor.forClass(HttpExchange.class);
        ArgumentCaptor<HttpExchange> v2 = ArgumentCaptor.forClass(HttpExchange.class);
        verify(mapper).insert(v1.capture());
        verify(mapper).insertV2WithId(v2.capture());
        assertEquals(v1.getValue().getId(), v2.getValue().getId(), "v2 必须沿用 v1 的主键");
        assertEquals("https://app.example/api/users/1", v2.getValue().getUrl());
    }

    @Test
    @DisplayName("只写 v2（write target=v2）：不碰 v1，主键由 v2 自增回填")
    void v2OnlySkipsLegacyTable() {
        HttpExchangeMapper mapper = mock(HttpExchangeMapper.class);
        when(mapper.insertV2(any(HttpExchange.class))).thenAnswer(inv -> {
            HttpExchange e = inv.getArgument(0);
            e.setId(88L);
            return 1;
        });

        Long id = service(mapper, "v2", "0", "1").save(dto());

        assertEquals(88L, id, "只写 v2 时必须把 v2 生成的主键回填出来，否则接口返回空 exchangeId");
        verify(mapper, never()).insert(any(HttpExchange.class));
        verify(mapper, never()).insertV2WithId(any(HttpExchange.class));
        verify(mapper).insertV2(any(HttpExchange.class));
    }

    @Test
    @DisplayName("读切 v2：命中 v2 就不查 v1；v2 缺失时回落 v1")
    void readSwitchPrefersV2AndFallsBack() {
        HttpExchangeMapper mapper = mock(HttpExchangeMapper.class);
        HttpExchange v2row = new HttpExchange();
        v2row.setId(5L);
        v2row.setUrl("https://app.example/v2");
        when(mapper.selectV2ById(5L)).thenReturn(v2row);

        HttpExchange hit = service(mapper, "v1", "0", "1").getById(5L);
        assertSame(v2row, hit);
        verify(mapper, never()).selectById(anyLong());

        when(mapper.selectV2ById(6L)).thenReturn(null);
        HttpExchange v1row = new HttpExchange();
        v1row.setId(6L);
        when(mapper.selectById(6L)).thenReturn(v1row);
        assertSame(v1row, service(mapper, "v1", "0", "1").getById(6L),
                "v2 查不到必须回落 v1，不能返回空当成没有证据");
        verify(mapper).selectById(6L);
    }

    @Test
    @DisplayName("双写旁路失败不拖垮主写：v2 抛异常时 v1 结果照常返回")
    void v2FailureDoesNotBreakV1Write() {
        HttpExchangeMapper mapper = mock(HttpExchangeMapper.class);
        stubAutoId(mapper);
        when(mapper.insertV2WithId(any(HttpExchange.class)))
                .thenThrow(new org.springframework.dao.DuplicateKeyException("dup id"));

        Long id = service(mapper, "both", "0", "0").save(dto());

        assertNotNull(id);
        assertEquals(42L, id);
        verify(mapper, times(1)).insert(any(HttpExchange.class));
    }
}
