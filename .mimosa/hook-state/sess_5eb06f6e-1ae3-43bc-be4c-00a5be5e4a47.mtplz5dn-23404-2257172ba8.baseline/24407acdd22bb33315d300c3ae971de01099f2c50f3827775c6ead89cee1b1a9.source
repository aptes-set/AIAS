package com.sentinel.sentinel_x.config;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.springframework.http.converter.json.Jackson2ObjectMapperBuilder;

import static org.junit.jupiter.api.Assertions.assertEquals;

/**
 * Jackson Long->String 全局序列化行为测试：
 * 大于 Number.MAX_SAFE_INTEGER 的雪花 id 必须以字符串输出，
 * 前端回传的字符串 id 能无损反序列化回 Long。
 */
class JacksonConfigTest {

    @Test
    void longShouldSerializeAsStringAndRoundTrip() throws Exception {
        Jackson2ObjectMapperBuilder builder = Jackson2ObjectMapperBuilder.json();
        new JacksonConfig().longToStringCustomizer().customize(builder);
        ObjectMapper mapper = builder.build();

        long snowflakeId = 2089988274390159365L; // > 2^53-1，JS Number 会丢精度

        assertEquals("\"2089988274390159365\"", mapper.writeValueAsString(snowflakeId));

        Long back = mapper.readValue("\"2089988274390159365\"", Long.class);
        assertEquals(snowflakeId, back);
    }

    @Test
    void primitiveLongShouldAlsoSerializeAsString() throws Exception {
        Jackson2ObjectMapperBuilder builder = Jackson2ObjectMapperBuilder.json();
        new JacksonConfig().longToStringCustomizer().customize(builder);
        ObjectMapper mapper = builder.build();

        record Sample(long id, String name) {}

        String json = mapper.writeValueAsString(new Sample(2089988274390159365L, "visualcheck"));
        assertEquals("{\"id\":\"2089988274390159365\",\"name\":\"visualcheck\"}", json);
    }
}
