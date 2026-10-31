package com.sentinel.sentinel_x.config;

import org.springframework.boot.jackson.autoconfigure.JsonMapperBuilderCustomizer;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.converter.json.Jackson2ObjectMapperBuilder;
import tools.jackson.databind.module.SimpleModule;
import tools.jackson.databind.ser.std.ToStringSerializer;

/**
 * Jackson 全局序列化配置：Long / long 统一输出为 JSON 字符串。
 *
 * 背景：实体主键使用雪花算法等大整数（如 2089988274390159365），超过 JavaScript
 * Number.MAX_SAFE_INTEGER（2^53-1），前端 JSON.parse 会静默丢失末尾精度，
 * 导致"按 id 重置/删除时用户不存在、假删除成功"一类错位问题。
 * 统一序列化为字符串后：前端原样携带、后端 Jackson 再反序列化为 Long，精确无损。
 * 统计类数值字段（count 等）若为 Long 也会变为字符串，前端展示/图表可正常处理。
 */
@Configuration
public class JacksonConfig {

    /** Boot 4 Web 层使用 Jackson 3；业务服务仍显式依赖 Jackson 2 ObjectMapper。 */
    @Bean
    public com.fasterxml.jackson.databind.ObjectMapper jackson2ObjectMapper() {
        return Jackson2ObjectMapperBuilder.json().build();
    }

    @Bean
    public JsonMapperBuilderCustomizer longToStringCustomizer() {
        return builder -> {
            SimpleModule module = new SimpleModule();
            module.addSerializer(Long.class, ToStringSerializer.instance);
            module.addSerializer(Long.TYPE, ToStringSerializer.instance);
            builder.addModule(module);
        };
    }
}
