package com.sentinel.sentinel_x.config;

import org.junit.jupiter.api.Test;
import tools.jackson.databind.json.JsonMapper;

import static org.junit.jupiter.api.Assertions.assertEquals;

/**
 * Jackson 3 Long->String 全局序列化行为测试：
 * 大于 Number.MAX_SAFE_INTEGER 的雪花 id 必须以字符串输出，
 * 前端回传的字符串 id 能无损反序列化回 Long。
 */
class JacksonConfigTest {

    private JsonMapper mapper() {
        JsonMapper.Builder builder = JsonMapper.builder();
        new JacksonConfig().longToStringCustomizer().customize(builder);
        return builder.build();
    }

    @Test
    void longShouldSerializeAsStringAndRoundTrip() {
        long snowflakeId = 2089988274390159365L; // > 2^53-1，JS Number 会丢精度
        JsonMapper mapper = mapper();

        assertEquals("\"2089988274390159365\"", mapper.writeValueAsString(snowflakeId));
        Long back = mapper.readValue("\"2089988274390159365\"", Long.class);
        assertEquals(snowflakeId, back);
    }

    @Test
    void primitiveLongShouldAlsoSerializeAsString() {
        record Sample(long id, String name) {}
        JsonMapper mapper = mapper();

        String json = mapper.writeValueAsString(new Sample(2089988274390159365L, "visualcheck"));
        assertEquals("{\"id\":\"2089988274390159365\",\"name\":\"visualcheck\"}", json);
    }
}
